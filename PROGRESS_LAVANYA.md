# Progress Log — Lavanya (Platform & Ingestion)

**Branch:** `feature/lavanya-platform` (after `main` foundation commit)
**Owner:** Lavanya

## Phase 1 — Shared Project Initialization
- [x] Inspected workspace and verified local prerequisites (`git`, `python 3.12`, `pip`, `node`, `npm`).
- [x] Noted missing local CLI tools (`aws`, `sam`, `docker`, `gh`) — not required for Phase 1 local setup, required before Phase 2 SAM build/deployment.
- [x] Initialized local Git repository on `main` with `origin` pointing to `https://github.com/lavanyagupta28/FogMode.git`.
- [x] Created `.gitignore`, `pytest.ini`, `requirements-dev.txt`, `src/requirements.txt`, and local `.venv`.
- [x] Created `PROJECT_SPEC.md`, `TEAM_WORKFLOW.md`, `docs/contracts.md`, `src/common/config.py`, `src/common/contracts.py`, and unimplemented placeholders for all four Lambda handlers.
- [x] Created separate progress logs (`PROGRESS_LAVANYA.md`, `PROGRESS_GARIMA.md`).
- [x] **Reviewed:** Joint review of `docs/contracts.md` approved; committed foundation to `main` and branched `feature/lavanya-platform`.

## Phase 2 — Platform, Ingestion & Simulator (`feature/lavanya-platform`)
- [x] Create `template.yaml` and `samconfig.toml` for 4 Lambdas, 5 DynamoDB tables, API Gateway, EventBridge bus/rule, 1-min Scheduler, SNS topic, IAM, and CloudWatch logs.
- [x] Implement Trip Lambda (`src/trip/handler.py`) + unit tests (`tests/test_trip.py`).
- [x] Implement Ingest Lambda (`src/ingest/handler.py`) + unit tests (`tests/test_ingest.py`).
- [x] Implement fictional timetable seed (`simulator/timetable.py`, `scripts/seed_timetable.py`), simulator (`simulator/replay.py`), and integration tests (`tests/test_integration.py`).
- [x] Write `docs/architecture.md`, `docs/deployment.md`, and update `README.md`.
- [x] Updated `simulator/timetable.py`, `scripts/seed_timetable.py`, and `simulator/replay.py` with relative-to-now scheduling (`--relative`/`--live`), `--run-id` isolation, and `--clear` table reset per Garima's live demo requirements.
- [x] Reviewed `origin/feature/garima-intelligence` (`pendingAlert` outbox contract, Risk/Alert/Evaluation/Frontend integration) — compatible with Lavanya's SAM IAM & API shapes.
- [ ] **Pending:** Merge `feature/garima-intelligence` and updated `feature/lavanya-platform` into `main`, run full combined `pytest` + `sam build`, and run approved `sam deploy`.

## Decisions & Assumptions
- SAM packaging uses `CodeUri: src/` so `common/` is packaged with every Lambda without custom layers; handler paths are `<pkg>.handler.lambda_handler`.
- Added `evaluationRevision` and `lastEventTime` to `Trips` for Risk freshness/concurrency guards.
- Proposed `TRIP_CREATED` as an optional Risk Lambda trigger on `POST /trips` (falling back safely to `pMiss: null`).
- Proposed `4.0` min baseline arrival SD when the first train has no `TrainState` updates yet.

## Integration Requirements (from / for Garima)
- Confirm `docs/contracts.md` sections 3–8 (especially `TRIP_CREATED`, `evaluationRevision`, `lastEventTime`, and `4.0` min missing-first-train baseline SD) before Phase 2 branching.
