# Runtime image for public operation at adam.entreater.com
#
# The dataset is baked in at build time and verified via SHA-256
# (scripts/fetch_data.py). The image is therefore immutable and needs no network
# at runtime. Data license: CC BY 4.0, see DATA.md.
FROM python:3.13-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    IDA_DATA_DIR=/app/data/idc

WORKDIR /app

# Dependencies first, so the Docker layer is kept on code changes
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .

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
