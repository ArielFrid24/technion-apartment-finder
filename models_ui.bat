@echo off
rem Open MLflow's page: every weekly review of the price model, its scores and drift, and the
rem registered versions with the live one marked "champion". Close this window to stop it.

cd /d "%~dp0pipeline"
set ROOT=%~dp0
set MLFLOW_DISABLE_TELEMETRY=true
set DO_NOT_TRACK=true
start "" cmd /c "timeout /t 10 /nobreak >nul && start http://127.0.0.1:5000"
uv run mlflow ui --backend-store-uri "sqlite:///%ROOT:\=/%data/mlflow/mlflow.db" --port 5000
