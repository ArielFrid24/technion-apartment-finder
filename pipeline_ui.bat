@echo off
rem Open Dagster's web page: the graph of the pipeline, every run, its logs and its checks.
rem Close this window to stop it.

cd /d "%~dp0pipeline"
set DAGSTER_HOME=%~dp0data\dagster
uv run python -c "from apartments.orchestration.daily import prepare_dagster_home as p; p()"
start "" cmd /c "timeout /t 12 /nobreak >nul && start http://127.0.0.1:3000"
uv run dagster dev -m apartments.orchestration
