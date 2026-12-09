@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ========================================================
echo   KHOI CHAY HE THONG DATN: THINGSBOARD + CLOUD MQTT + NGROK
echo ========================================================

set "TB_PORT=9090"
if exist ".env" (
    for /f "usebackq tokens=1,* delims==" %%A in (".env") do (
        if /i "%%A"=="TB_PORT" set "TB_PORT=%%B"
    )
)

docker info >nul 2>&1
if not errorlevel 1 goto :docker_ready

set "DOCKER_DESKTOP_EXE="
if exist "%LOCALAPPDATA%\Programs\DockerDesktop\Docker Desktop.exe" set "DOCKER_DESKTOP_EXE=%LOCALAPPDATA%\Programs\DockerDesktop\Docker Desktop.exe"
if not defined DOCKER_DESKTOP_EXE if exist "C:\Program Files\Docker\Docker\Docker Desktop.exe" set "DOCKER_DESKTOP_EXE=C:\Program Files\Docker\Docker\Docker Desktop.exe"

if not defined DOCKER_DESKTOP_EXE (
    echo [LOI] Docker chua chay. Hay mo Docker Desktop truoc khi chay start.bat.
    pause
    exit /b 1
)

echo [0/2] Docker chua chay. Dang mo Docker Desktop...
start "" "%DOCKER_DESKTOP_EXE%"
set /a WAIT_COUNT=0

:wait_docker
timeout /t 3 /nobreak >nul
docker info >nul 2>&1
if not errorlevel 1 goto :docker_ready
set /a WAIT_COUNT+=1
if !WAIT_COUNT! lss 30 goto :wait_docker
echo [LOI] Docker Desktop khoi dong qua lau. Hay kiem tra Docker Desktop roi thu lai.
pause
exit /b 1

:docker_ready
echo [1/2] Dang khoi chay ThingsBoard va Cloud MQTT Bridge...
docker compose -f docker-compose.yml -f compose.signup.yml up -d --build
if errorlevel 1 (
    echo [LOI] Khong khoi chay duoc Docker Compose.
    pause
    exit /b 1
)

set "NGROK_EXE=ngrok"
where ngrok >nul 2>&1
if errorlevel 1 (
    if exist "%LOCALAPPDATA%\Microsoft\WindowsApps\ngrok.exe" (
        set "NGROK_EXE=%LOCALAPPDATA%\Microsoft\WindowsApps\ngrok.exe"
    ) else (
        echo [LOI] Khong tim thay ngrok. Hay cai dat ngrok bang: winget install --id Ngrok.Ngrok --source winget
        pause
        exit /b 1
    )
)

if not exist "%LOCALAPPDATA%\ngrok\ngrok.yml" (
    echo [LOI] Chua cau hinh ngrok authtoken. Hay chay 1 lan:
    echo   "%NGROK_EXE%" config add-authtoken ^<NGROK_AUTHTOKEN^>
    pause
    exit /b 1
)

taskkill /IM ngrok.exe /F >nul 2>&1

echo.
echo [2/2] Dang mo ngrok public cho ThingsBoard va dang ky (cong 9091)...
echo   - Web UI Local : http://localhost:%TB_PORT%
echo   - Cloud Bridge : xem log bang lenh "docker compose logs -f mqtt-bridge"
echo   - Lay link https://... ben duoi de dan vao App Android.
echo   - Nhan Ctrl+C de tat ngrok (chay stop.bat de tat ca Docker).
echo ========================================================
"%NGROK_EXE%" http http://127.0.0.1:9091 --url=https://emission-entertain-deprive.ngrok-free.dev --inspect=false
pause
