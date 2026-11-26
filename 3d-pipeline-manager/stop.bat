@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Останавливаю базу и бэкенд. Данные сохраняются.
docker compose down
pause
