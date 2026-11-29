# Crisis Support Feature Quickstart

## Local verification

The local suite uses simulated channels, an in-memory or temporary SQLite
database, and an English-only development safety classifier. It does not send
real messages or contact crisis services.

From the repository root in PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[api,database,privacy,agents,dev]"
python -m pytest -q
python -m compileall -q src tests alembic
python -m pip check
python -m alembic heads
```

Expected outcomes: the full test suite passes, compile and dependency checks
exit successfully, and Alembic reports `0003_debrief_drafts (head)`.

## Acceptance scenarios exercised by tests

1. `tests/integration/test_crisis_flow.py`: WhatsApp, SMS, and web channel
   events use the safety-first flow. Detected imminent risk bypasses coaching,
   returns only configured verified resources, and initiates the coordinator
   alert. Non-imminent messages with a plan return three steps.
2. `tests/integration/test_crisis_response_limits.py`: the deterministic
   local response path stays below the three-second target and 50-word limit.
3. `tests/integration/test_debrief_schedule.py`: resolution schedules durable
   work for two hours later; a caregiver-started debrief cancels the later
   prompt.
4. `tests/integration/test_debrief_api.py`: a caregiver can start, correct,
   skip, and confirm a debrief. Draft answers are encrypted; unauthorized
   caregivers cannot access them, and imminent-risk answers interrupt the
   debrief.
5. `tests/integration/test_clinician_summary.py`: summaries can be previewed
   and downloaded. Family sharing requires CSRF-protected caregiver
   confirmation, exact approved content, and a one-time approval.
6. `tests/security/test_privacy_boundaries.py`: checkpoint, log, and PII
   redaction boundaries reject or mask sensitive input.

## Database migrations

Migrations require an available PostgreSQL database and a `DATABASE_URL`.
Configure it in the process environment, then run:

```powershell
$env:APP_ENV = "development"
$env:DATABASE_URL = "postgresql+asyncpg://USER:PASSWORD@HOST:5432/DATABASE"
python -m alembic upgrade head
```

Use deployment-managed secrets rather than putting credentials in source
control or chat. Do not run this command against a production database without
reviewing the migration and taking the required backup.

## Safety and deployment limitations

- `development_rules` is an English-only test classifier, not a validated
  crisis detector. Production must use an approved classifier with tested
  fail-closed behavior.
- No local helpline directory, coordinator destination, caregiver identity
  provider, WhatsApp/SMS credentials, or production PostgreSQL instance is
  supplied. Unconfigured resources must never be treated as delivered.
- Regional-language translations have not been independently reviewed; the
  available crisis copy is English. Do not represent multilingual support as
  production-ready until approved translations and classifier coverage are
  supplied.
- The API routers and provider adapters are dependency-injected components;
  this repository does not yet include a production application entry point
  or deployment-specific wiring for live channel dispatch.
- The PII redaction helper is regex-based; Presidio is present as a dependency
  but is not integrated into a production LLM request pipeline. No external
  LLM coach is enabled by these local scenarios.
- PostgreSQL migrations, live provider delivery, real audio-model inference,
  coordinator alert delivery, and clinical safety validation require separate
  deployment-level verification.

Until these gaps are closed and reviewed, treat the feature as a local
development prototype, not a caregiver-facing crisis service.
