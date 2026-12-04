# Starts local Postgres (pgserver, 127.0.0.1 only) + migrations + API on http://127.0.0.1:8000.
# Ctrl+C stops both. Data lives in backend\pgdata (gitignored).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$env:UV_PROJECT_ENVIRONMENT = ".venv"
uv run python -m sidekick.dev
