@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Dang dung ngrok...
taskkill /IM ngrok.exe /F >nul 2>&1
echo Dang dung ThingsBoard va Cloud MQTT Bridge...
docker compose -f docker-compose.yml -f compose.signup.yml down
echo Da dung toan bo he thong.
pause
