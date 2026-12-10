# Runtime image for public operation at adam.entreater.com
#
# The dataset is baked in at build time and verified via SHA-256
# (scripts/fetch_data.py). The image is therefore immutable and needs no network
# at runtime. Data license: CC BY 4.0, see DATA.md.

# Pinned overview frontend toolchain (spec 004). Node.js 24.22.3 with its
# bundled npm 11.19.1 builds the local Svelte/ECharts bundle; `npm ci` installs
# exactly the committed package-lock.json. This stage is discarded, so the
# shipped image carries no Node runtime or dev server.
FROM node:24.22.3-bookworm-slim@sha256:e0e989b967dacc279681ed81774b2ce9eeebbb0efb8e0c427573235bebf1eda1 AS overview-build

WORKDIR /build
COPY frontend/overview/package.json frontend/overview/package-lock.json frontend/overview/.nvmrc ./
RUN test "$(node --version)" = "v24.22.3" \
    && test "$(npm --version)" = "11.19.1" \
    && test "$(cat .nvmrc)" = "24.22.3"
RUN npm ci
COPY frontend/overview/tsconfig.json frontend/overview/svelte.config.js frontend/overview/vite.config.ts frontend/overview/vite.therapeutics.config.ts ./
COPY frontend/overview/src ./src
COPY frontend/overview/scripts ./scripts
RUN npm run build

# Distinct enhanced entry for the server-rendered therapeutic detail page
# (spec 005 revision 2, AC9). It reuses the same pinned toolchain and
# node_modules but emits its own manifest under `dist-therapeutics/`; no E asset
# is part of the overview build and no overview asset is part of this one. The
# build-output gate verifies the five required ECharts installers, then the
# metrics gate measures the exact decoded and level-6 build-gzip bytes.
RUN ./node_modules/.bin/vite build --config vite.therapeutics.config.ts \
    && node src/therapeutics/build-metrics.mjs dist-therapeutics

# Behavioral regression suite for the E build-output gate: required and
# unapproved ECharts installers (including a same-directory variant), the
# runtime probe that proves all five registrations are active on the real
# emitted entry, missing registration controls, distinct-URL inventory, exact
# per-file level-6 gzip lengths, and each byte cap failing independently.
RUN node --test src/therapeutics/gate.test.mjs

# Behavioral regression suite for the production gates: the real Node
# measurement (distinct-URL inventory, per-file level-6 gzip, each cap failing
# independently), the build-output registration gate and the lazy-CSS preload
# base. It runs against the freshly built `dist/`.
RUN npm run test:gate

# Production Python dependencies are installed from the committed `uv.lock`, not
# resolved afresh inside the image. This discarded stage exports the locked
# requirements with the same uv pin as CI (0.13.9, installed from a hash-verified
# wheel). `--locked` fails if the lock is stale, `--no-dev` drops the test group
# and `--no-emit-project` leaves the app itself out; the export carries a SHA-256
# for every artifact. The shipped image therefore needs no uv at runtime.
FROM python:3.13-slim-bookworm AS python-requirements

ENV PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /build
COPY pyproject.toml uv.lock ./
RUN cat > /tmp/uv-requirements.txt <<'EOF'
uv==0.13.9 \
    --hash=sha256:d7f459fe4fd247d830351c75686d3996ace3c6f3f728eb0e85a30b7ada0cef19
EOF
RUN pip install --no-cache-dir --require-hashes -r /tmp/uv-requirements.txt \
    && uv export --locked --no-dev --no-emit-project \
        --format requirements.txt --output-file requirements.txt \
    && test -s requirements.txt

FROM python:3.13-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    IDA_DATA_DIR=/app/data/idc

WORKDIR /app

# Dependencies first, so the Docker layer is kept on code changes. They are
# installed from the locked, hash-pinned export; `--require-hashes` makes any
# lock, export or artifact mismatch fail the build closed.
COPY pyproject.toml README.md ./
COPY --from=python-requirements /build/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt \
    && python - <<'PY'
import re
from importlib import metadata
from pathlib import Path

pins = {}
for line in Path("/tmp/requirements.txt").read_text(encoding="utf-8").splitlines():
    match = re.match(r"^([A-Za-z0-9_.-]+)==([^\s;]+)", line)
    if match:
        pins[match.group(1).lower()] = match.group(2)

for name in ("fastapi", "opentelemetry-api"):
    pinned = pins.get(name)
    if pinned is None:
        raise SystemExit(f"{name} is missing from the locked export")
    installed = metadata.version(name)
    if installed != pinned:
        raise SystemExit(f"{name} installed as {installed}, uv.lock pins {pinned}")
    print(f"{name} {installed} installed from uv.lock")

Path("/tmp/requirements.txt").unlink()
PY
COPY src ./src
# The built overview bundle is installed as `ida/static/overview/` package data
# and served by the existing `/assets` mount. No HTML entry is emitted.
COPY --from=overview-build /build/dist ./src/ida/static/overview
# The distinct E enhancement entry is installed under the same existing
# `/assets` mount as `ida/static/therapeutics/`. Browser CI serves the committed
# checkout copy; this image rebuilds it from source with the pinned toolchain.
COPY --from=overview-build /build/dist-therapeutics ./src/ida/static/therapeutics
# Point the served shell at the manifest-selected entry. The committed template
# carries a token; this build-time step resolves the content-addressed entry
# from the Vite manifest so the page never hardcodes a chunk name.
RUN python - <<'PY'
import json
from pathlib import Path

manifest = json.loads(
    Path("src/ida/static/overview/manifest.json").read_text(encoding="utf-8")
)
entry = manifest["src/main.ts"]["file"]
template = Path("src/ida/templates/overview.html")
text = template.read_text(encoding="utf-8")
token = "__OVERVIEW_ENTRY_FILE__"
if token not in text:
    raise SystemExit("overview template carries no entry token")
template.write_text(text.replace(token, entry), encoding="utf-8")
print(f"overview entry resolved from manifest: {entry}")
PY
RUN pip install --no-cache-dir --no-deps .

# Package gate (spec 003): the installed wheel, not the source tree, must carry
# the served assets and both OFL notices. Fail the build if any is missing, not
# a regular file or empty, so a wheel that silently dropped `static/` never ships.
RUN python - <<'PY'
import sys
from importlib import metadata
from pathlib import Path

import ida

REQUIRED = (
    "explorer.css",
    "source-sans-3.woff2",
    "source-sans-3-italic.woff2",
    "jetbrains-mono-regular.woff2",
    "OFL-Source-Sans-3.txt",
    "OFL-JetBrains-Mono.txt",
)

package_dir = Path(ida.__file__).resolve().parent
if package_dir.is_relative_to(Path("/app/src")):
    sys.exit(f"resolved the source tree, not the installed package: {package_dir}")

recorded = {str(path) for path in metadata.files("immunogenicity-explorer") or ()}
static_dir = package_dir / "static"
problems = []
for name in REQUIRED:
    path = static_dir / name
    if f"ida/static/{name}" not in recorded:
        problems.append(f"{name}: not recorded in the installed distribution")
    if not path.is_file():
        problems.append(f"{name}: not a regular file at {path}")
    elif path.stat().st_size == 0:
        problems.append(f"{name}: empty at {path}")
if problems:
    sys.exit("installed package is missing static assets:\n" + "\n".join(problems))
print(f"installed package assets OK: {static_dir}")
PY

# Overview bundle gate (spec 004 revision 4, AC15): the installed package, not
# the source tree, must carry the Vite manifest, the manifest-selected entry and
# every reachable chunk, each a nonempty regular file. The shell must reference
# that entry rather than a hardcoded name. The build stage measured each
# installed JavaScript file with the pinned Node's node:zlib gzipSync level 6
# and shipped `bundle-metrics.json`; here the installed bytes are re-hashed and
# the two frozen early caps are enforced: 560 KiB decoded, 200 KiB build-gzip,
# 48 KiB decoded CSS.
RUN python - <<'PY'
import json
import sys
from pathlib import Path

import ida
from ida.overview import (
    OVERVIEW_CSS_BUDGET,
    OVERVIEW_JS_BUDGET,
    OVERVIEW_JS_GZIP_BUDGET,
    overview_build_metrics,
    overview_bundle,
)

bundle = overview_bundle()
metrics = overview_build_metrics()
shell = (Path(ida.__file__).parent / "templates" / "overview.html").read_text(encoding="utf-8")
if "__OVERVIEW_ENTRY_FILE__" in shell:
    raise SystemExit("overview shell still carries the unresolved entry token")
if f'src="{bundle["entry_url"]}"' not in shell:
    raise SystemExit("overview shell does not reference the manifest-selected entry")

problems = []
if metrics["decodedJsBytes"] > OVERVIEW_JS_BUDGET:
    problems.append(
        f"decoded JavaScript is {metrics['decodedJsBytes']} bytes, cap is {OVERVIEW_JS_BUDGET}"
    )
if metrics["gzipJsBytes"] > OVERVIEW_JS_GZIP_BUDGET:
    problems.append(
        f"gzip JavaScript is {metrics['gzipJsBytes']} bytes, cap is {OVERVIEW_JS_GZIP_BUDGET}"
    )
if metrics["decodedCssBytes"] > OVERVIEW_CSS_BUDGET:
    problems.append(
        f"decoded CSS is {metrics['decodedCssBytes']} bytes, cap is {OVERVIEW_CSS_BUDGET}"
    )
if problems:
    sys.exit("overview early bundle gate failed:\n" + "\n".join(problems))

print(
    "installed overview bundle OK: "
    + json.dumps(
        {
            "entry": bundle["entry_url"],
            "node": metrics["node"],
            "zlib": metrics["zlib"],
            "decoded_js_bytes": metrics["decodedJsBytes"],
            "gzip_js_bytes": metrics["gzipJsBytes"],
            "decoded_css_bytes": metrics["decodedCssBytes"],
            "caps": metrics["caps"],
            "files": [
                {
                    "file": item["file"],
                    "bytes": item["bytes"],
                    "gzipBytes": item["gzipBytes"],
                    "lazy": item["lazy"],
                    "sha256": item["sha256"],
                }
                for item in metrics["files"]
            ],
            "modules": metrics["modules"],
        },
        sort_keys=True,
    )
)
PY

# Therapeutics enhanced-entry gate (spec 005 revision 2, AC9). The installed
# wheel must carry the E Vite manifest, the manifest-selected entry and every
# reachable chunk; the detail shell must reference that entry; the installed
# bytes must satisfy the owner-approved 640 KiB decoded JavaScript, 224 KiB
# build-gzip (pinned build Node, level 6) and 48 KiB page CSS (including the
# shared shell) budgets; all five required ECharts registrations must be
# recorded; and no other page may reference the E mount. It never raises a cap
# and never removes a required module.
RUN python - <<'PY'
import json
import sys
from pathlib import Path

import ida
from ida.therapeutics import (
    THERAPEUTICS_ASSET_MOUNT,
    THERAPEUTICS_CSS_CAP_BYTES,
    THERAPEUTICS_JS_CAP_BYTES,
    THERAPEUTICS_JS_GZIP_CAP_BYTES,
    THERAPEUTICS_REQUIRED_REGISTRATIONS,
    TherapeuticsBundleError,
    therapeutics_metrics,
    verify_therapeutics_bundle,
)

package_dir = Path(ida.__file__).resolve().parent
try:
    bundle = verify_therapeutics_bundle()
except TherapeuticsBundleError as invalid:
    sys.exit(f"therapeutics bundle gate failed: {invalid}")

shell = (package_dir / "templates" / "therapeutics_detail.html").read_text(encoding="utf-8")
if f'src="{bundle["entry_url"]}"' not in shell:
    sys.exit("detail shell does not reference the manifest-selected E entry")

# The shared shell is loaded on every page; the approved 48 KiB CSS cap covers
# it plus the E build's own CSS.
shell_css = (package_dir / "static" / "explorer.css").stat().st_size
page_css = shell_css + bundle["decoded_css_bytes"]
metrics = therapeutics_metrics()
problems = []
if page_css > THERAPEUTICS_CSS_CAP_BYTES:
    problems.append(f"page CSS is {page_css} bytes, cap is {THERAPEUTICS_CSS_CAP_BYTES}")

# E assets belong only to the therapeutic detail page.
for name in ("base.html", "index.html", "overview.html", "therapeutics_index.html", "methods.html"):
    template = package_dir / "templates" / name
    if template.is_file() and THERAPEUTICS_ASSET_MOUNT in template.read_text(encoding="utf-8"):
        problems.append(f"{name} references the E asset mount")
if problems:
    sys.exit("therapeutics enhanced-entry gate failed:\n" + "\n".join(problems))

print(
    "installed therapeutics bundle OK: "
    + json.dumps(
        {
            "entry": bundle["entry_url"],
            "node": metrics["node"],
            "zlib": metrics["zlib"],
            "registrations": metrics["requiredRegistrations"],
            "required_registrations": list(THERAPEUTICS_REQUIRED_REGISTRATIONS),
            "decoded_js_bytes": bundle["decoded_js_bytes"],
            "gzip_js_bytes": bundle["gzip_js_bytes"],
            "decoded_css_bytes": bundle["decoded_css_bytes"],
            "page_css_bytes": page_css,
            "caps": {
                "decodedJsBytes": THERAPEUTICS_JS_CAP_BYTES,
                "gzipJsBytes": THERAPEUTICS_JS_GZIP_CAP_BYTES,
                "decodedCssBytes": THERAPEUTICS_CSS_CAP_BYTES,
            },
            "headroom": {
                "decodedJsBytes": THERAPEUTICS_JS_CAP_BYTES - bundle["decoded_js_bytes"],
                "gzipJsBytes": THERAPEUTICS_JS_GZIP_CAP_BYTES - bundle["gzip_js_bytes"],
                "decodedCssBytes": THERAPEUTICS_CSS_CAP_BYTES - bundle["decoded_css_bytes"],
                "pageCssBytes": THERAPEUTICS_CSS_CAP_BYTES - page_css,
            },
            "files": [
                {
                    "url": item["url"],
                    "bytes": item["bytes"],
                    "gzipBytes": next(
                        record["gzipBytes"]
                        for record in metrics["files"]
                        if record["url"] == item["url"]
                    ),
                    "lazy": item["lazy"],
                }
                for item in bundle["js"]
            ],
        },
        sort_keys=True,
    )
)
PY

# Bake in the dataset (network only at build time, fixed checksums)
COPY scripts ./scripts
COPY DATA.md ./
RUN python scripts/fetch_data.py

# Run without root privileges
RUN useradd --system --create-home --uid 10001 ida && chown -R ida:ida /app
USER ida

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"]

CMD ["uvicorn", "ida.app:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
