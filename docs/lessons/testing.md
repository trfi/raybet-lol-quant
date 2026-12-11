# Testing gotchas

## Backend tests fail with 401 when .env sets DASHBOARD_PASSWORD

pydantic-settings loads `.env`, so a local `DASHBOARD_PASSWORD` turns on the auth guard for the FastAPI test client and API tests fail with `401 Unauthorized` (14 tests on 2026-12-10). The failures are environmental, not regressions.

Run the suite with the variable overridden to whitespace on Windows PowerShell (setting `''` deletes the env var on Windows so pydantic-settings falls back to `.env`, whereas `' '` overrides `.env` and `auth_guard.py` strips whitespace to `""`):

- PowerShell: `$env:DASHBOARD_PASSWORD=' '; .venv\Scripts\python.exe -m pytest`
- Bash: `DASHBOARD_PASSWORD= .venv/Scripts/python.exe -m pytest`
