@echo off
rem Start the whole site: Docker, the database, the routing engine, the backend and the page.
rem Double-click this file. Two windows open for the servers; closing them stops the site.

cd /d "%~dp0"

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
if errorlevel 1 (
    echo.
    echo The containers did not start. Is Docker Desktop running properly?
    pause
    exit /b 1
)

echo Bringing the database tables up to date...
pushd "%~dp0pipeline"
uv run python -m apartments.migrate
if errorlevel 1 (
    popd
    echo.
    echo The database could not be brought up to date. See the message above.
    pause
    exit /b 1
)
popd

echo Starting the backend and the page...
start "Apartments backend" cmd /k "cd /d "%~dp0backend" && uv run uvicorn apartments_api.main:app"
start "Apartments page" cmd /k "cd /d "%~dp0frontend" && npm run dev"

rem Give the servers a few seconds, then open the site
timeout /t 10 /nobreak >nul
start "" http://localhost:5173
