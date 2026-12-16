# Fog Mode — Team workflow

Two developers, four days, separate Antigravity agents, one GitHub repo. PROJECT_SPEC.md defines product requirements. This file defines ownership. The initial docs/contracts.md will freeze exact interfaces after joint review. If inconsistent, stop affected changes and ask for agreement; do not invent incompatible interfaces.

## Responsibilities
| Lavanya | Garima |
|---|---|
| SAM, API Gateway, DynamoDB, EventBridge, Scheduler, SNS infrastructure, IAM, deployment | Risk model, state machine, Risk Lambda, concurrency/freshness |
| Trip Lambda, ingestion, transactional mappings, lifecycle | Alert Lambda, deduplication, alternatives |
| Simulator, timetable, seed script | Evaluation, optional frontend |
| Integration tests, deployment docs | Risk/alert tests, demo and model docs |

## Exclusive file ownership (after common initialization)
Lavanya: template.yaml, samconfig.toml, README.md, .gitignore, requirements-dev.txt, src/trip/**, src/ingest/**, src/common/config.py, simulator/**, scripts/**, tests/test_trip.py, tests/test_ingest.py, tests/test_integration.py, docs/architecture.md, docs/deployment.md, PROGRESS_LAVANYA.md.
Garima: src/risk/**, src/alert/**, frontend/**, evaluation/**, tests/test_risk_model.py, tests/test_state_machine.py, tests/test_concurrency.py, tests/test_alert.py, tests/test_alternatives.py, docs/risk-engine.md, docs/demo.md, PROGRESS_GARIMA.md.
Shared frozen files: PROJECT_SPEC.md, TEAM_WORKFLOW.md, docs/contracts.md, src/common/contracts.py (if needed). Changes require agreement and one designated editor. New component-specific files go in owned directories; agree new shared files before editing. Lavanya owns shared dependencies and infra; Garima requests changes in PROGRESS_GARIMA.md under Integration Requirements. Each owns component-specific dependency files if explicitly agreed. Only Lavanya deploys shared stack. No shared AWS credentials.

## Workflow
1. Lavanya runs the initialization phase from LAVANYA_PROMPT.md in the common repo. Create folders, placeholders, contracts and progress logs; no business logic yet. Agree schemas, timestamp precision, API response shapes, handler paths and packaging, environment names, initial risk invocation, SNS filtering, lifecycle semantics, test fixture conventions and data field ownership. Commit reviewed foundation to main.
2. Both branch from that same commit. Lavanya: feature/lavanya-platform. Garima: feature/garima-intelligence. No edits to main during independent development.
3. Work locally with mocks and fixtures: Lavanya mocks Risk Lambda; Garima mocks AWS dependencies and frontend API responses. Do not wait for other team's code. Stage owned files explicitly, inspect git diff, commit small milestones and push only with authorization.
4. Open PRs early; review ownership and contract compliance. Integrate completed changes daily where feasible. With clean working tree, fetch and merge origin/main into feature branch. Never force-push or automatically resolve conflicts in other owner's files. Coordinate any conflict. Separate progress logs avoid shared-file edits.
5. Lavanya integrates approved PRs, runs whole test suite, validates/builds SAM and deploys only with permission. Garima tests frontend and notifications against shared environment. No separate competing stacks unless agreed.

## Shared data ownership
Lavanya writes TrainState, Timetable, TripsByTrain, and creates Trips. Trip registration initializes risk fields; later Trip Lambda updates lifecycle and registration-owned fields only. Garima updates risk fields (state, stateVersion, pMiss, connectionMargin, suggestedAlternative, rerouted, evaluation freshness) using targeted UpdateItem, and writes AlertLog. Risk writes must check active/unexpired lifecycle to avoid updates after monitoring stops. Define exact ownership for additional fields in contracts. Both read relevant tables as necessary.

## Daily checkpoints
Day 1: shared foundation reviewed, APIs/data and math tests. Day 2: ingest -> risk integration. Day 3: full backend and email demo. Day 4: evaluation, docs and final testing. Frontend optional. Exclusive ownership minimizes conflicts but cannot guarantee zero integration conflicts.
