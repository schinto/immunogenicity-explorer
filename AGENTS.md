# AGENTS.md

Table of contents for agents. Keep it short. Details are in the linked files.

## What this project is
A web explorer for clinical immunogenicity data (anti-drug antibody rates) based on the
public IDC dataset. Purpose: make visible that a molecule shows very different ADA rates
depending on the clinical context.

- Data source, license and citation requirement: [DATA.md](DATA.md)
- Domain background and scope: [README.md](README.md)
- Specs (binding, frozen): `specs/<nnn>-<name>/spec.md`

## Stack
- Python >= 3.11, dependencies via `uv`
- FastAPI + Jinja2 own the server-rendered cohort table and HTTP contract in spec 001.
- Workstream B ([Spec 003](specs/003-frontend-foundation/spec.md)) keeps
  FastAPI/Jinja, plain CSS, local fonts and CSS-only system themes. No JavaScript,
  Svelte, Vite, Node build or npm in B. Spec 002 integrates its `app.py` work
  after B's single `/assets` mount merges.
- **Scoped frontend exception:** only the `/overview` dashboard governed by
  [Spec 004](specs/004-overview-dashboard/spec.md) and the Workstream E
  enhancement on therapeutic detail pages under `/therapeutics` may use the
  Spec 004 pinned Svelte, Apache ECharts, Vite and TypeScript toolchain with
  Node.js and bundled npm at build time. E's directory stays server-rendered.
  Serve built assets locally under `/assets/`; no Node runtime or CDN. Python
  owns data aggregation; dashboards follow the system theme without a switch.
- **JS-first dashboard rule:** when the governing frozen spec authorizes
  JS-first delivery, render the dashboard and its accessible tables in Svelte;
  use Jinja for the shared shell and a short no-JS notice with links to the
  cohort table and the pinned data download. Do not build a duplicate
  Jinja dashboard or require parity tests against one. This rule applies to
  `/overview` only after Spec 004 revision 3 is frozen. Spec 005 needs its own
  frozen revision before build; this rule neither revises it nor authorizes work.
  Before the authorized Spec 006 migration, do not change `/` or load either
  dashboard's assets there; the no-JS cohort link still targets `/`. No E assets
  on `/overview` before or after the migration. Existing freeze and upstream
  build prerequisites still apply.
- **Scoped Spec 006 route exception:** only in separately authorized Slice 1
  under [frozen Spec 006](specs/006-home-and-methods/spec.md), R2 permits `/`
  to serve Home without a query and to redirect legacy nonempty queries to
  `/cohorts` with the raw query preserved. The Overview no-JS notice links to
  the cohort table at `/cohorts` and the pinned data download; the unavailable-
  summary cohort link also targets `/cohorts` directly. Do not load either
  dashboard's assets on Home or Cohorts. This exception changes neither API
  routes nor the allowed frontend toolchain.
  See the [workstream roadmap](README.md#roadmap).
- pandas for loading the CSV files
- pytest for tests, ruff for format and lint

## Commands
```bash
uv sync                  # install dependencies
./check.sh               # the gate: format, lint, tests. Must be green.
uv run python scripts/fetch_data.py   # load the dataset into data/idc/ (network required)
uv run uvicorn ida.app:app --reload   # start locally
```

## Rules for agents
1. **The spec is the contract.** Never change a file under `specs/`. If the spec is
   unclear or contradictory: block the card and ask, do not guess.
2. **`./check.sh` must be green** before you request a review. The last line of the
   output belongs in the handover as evidence.
3. **`git status --porcelain` must be empty** before you request a review. Commit
   everything that belongs to the card.
4. **Never weaken tests.** Do not delete tests, no `skip`, no `xfail`, do not remove an
   assertion to get green. If a test fails for a good reason, the code is wrong, not
   the test.
5. **Test first, then code.** Every acceptance criterion gets at least one test.
6. **No ad hoc background processes or fixed sleeps.** Python HTTP tests use
   TestClient. Browser tests authorized by a frozen UI spec use a runner-managed
   test application with readiness and teardown; loopback access is allowed for
   those browser tests, external network access is not.
   After focus, scroll or click, browser tests wait with a timeout for the expected state before measuring. Tests that check an interim state on purpose are exempt.
7. **At most 3 attempts** for the same command. Then change approach or block.
8. **No external network access in tests.** Python tests use `tests/fixtures/`;
   browser tests use test-controlled fixtures and the local application only.
9. **No new dependencies** unless named in the spec or after asking.
10. **Only implement what is in the spec.** No extra features, no restructuring
    outside the scope.

## Data rules
- The raw data under `data/idc/` is **not** in the repo and is never committed.
- The ADA frequency is given in the dataset as a **percentage** (0 to 100), not as a fraction.
- Rows without `Number of Patients analyzed for ADA` are not a cohort with a measured value
  and are not counted as such.
- Never set missing values to 0. Missing is missing.
- ADA rates of different therapeutics are not directly comparable. The interface must not
  suggest a ranking that omits the clinical context.

## Public operation
This application will be publicly reachable at `adam.entreater.com`. This implies for
every change:
- No secrets in code, in templates or in log output.
- No writes to the file system at runtime. The container runs with
  `read_only: true`.
- Source attribution, license and context notice remain visible on every page.
- No personal data, not even in log lines.
The full requirements are in [deploy/README.md](deploy/README.md).

## Directories
```
src/ida/        application code (package "ida")
tests/          pytest; tests/fixtures/ contains small CSV excerpts
scripts/        helper scripts (data retrieval)
specs/          specs, frozen. specs/TEMPLATE.md is the template.
docs/research/  background research notes. Not binding; a spec is never derived from them.
data/idc/       raw data, not in the repo
```
