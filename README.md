# Fog Mode

Event-driven two-train connection risk monitoring and passenger alert MVP (4-day, 2-developer hackathon project).

> **Note:** Uses fictional timetable data and simulated train feeds (`simulator/replay.py`). Not a live railway tracking system or validated real-world forecast.

## Key Documents
- [PROJECT_SPEC.md](PROJECT_SPEC.md) — Product requirements, architecture, risk math, and acceptance criteria
- [TEAM_WORKFLOW.md](TEAM_WORKFLOW.md) — Team division of responsibilities, branch strategy, and file ownership
- [docs/contracts.md](docs/contracts.md) — Frozen schemas, payloads, environment variables, and handler paths
- [docs/architecture.md](docs/architecture.md) — Platform architecture, reliability notes, and MVP limits
- [docs/deployment.md](docs/deployment.md) — SAM validate/build/deploy, seeding, SNS trip-filter setup, and cleanup
- [PROGRESS_LAVANYA.md](PROGRESS_LAVANYA.md) — Lavanya's milestone log
- [PROGRESS_GARIMA.md](PROGRESS_GARIMA.md) — Garima's milestone log

## Local Setup & Tests (Python 3.12)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
pytest
```
