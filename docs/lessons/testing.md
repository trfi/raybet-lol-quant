# Testing gotchas

## Backend tests fail with 401 when .env sets DASHBOARD_PASSWORD

pydantic-settings loads `.env`, so a local `DASHBOARD_PASSWORD` turns on the auth guard for the FastAPI test client and API tests fail with `401 Unauthorized` (14 tests on 2026-12-10). The failures are environmental, not regressions.

Run the suite with the variable overridden empty (an explicit environment variable wins over `.env`):

- PowerShell: `$env:DASHBOARD_PASSWORD=''; .venv\Scripts\python.exe -m pytest`
- Bash: `DASHBOARD_PASSWORD= .venv/Scripts/python.exe -m pytest`
