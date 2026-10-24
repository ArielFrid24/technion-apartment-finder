@echo off
rem Update the listings and everything built on them, as the Dagster job daily_update.
rem Double-click to run it now. Started with "daily" (at login), it does nothing if today's
rem update is already done. The source is LISTING_SOURCE in .env.

cd /d "%~dp0"

set MODE=--force
if /i "%~1"=="daily" set MODE=

docker info >nul 2>&1
if errorlevel 1 (
    echo Starting Docker Desktop...
    start "" "%LOCALAPPDATA%\Programs\DockerDesktop\Docker Desktop.exe"
)
echo Waiting for Docker...
:wait_for_docker
docker info >nul 2>&1
if errorlevel 1 (
    timeout /t 3 /nobreak >nul
    goto wait_for_docker
)

echo Starting the database and the routing engine...
docker compose up -d --wait
if errorlevel 1 goto failed

cd pipeline
uv run python -m apartments.migrate
if errorlevel 1 goto failed

echo.
uv run python -m apartments.orchestration.daily %MODE%
if errorlevel 1 goto failed

rem At login the window closes by itself when all went well
if "%MODE%"=="" exit /b 0
echo.
echo See every run in Dagster: pipeline_ui.bat
pause
exit /b 0

:failed
echo.
echo Something failed; see the messages above, or the run in pipeline_ui.bat.
pause
exit /b 1
