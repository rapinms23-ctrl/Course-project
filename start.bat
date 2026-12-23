@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 3D Pipeline Manager

if not exist .env copy .env.example .env >nul

echo [1/3] Запускаю базу данных и бэкенд в Docker...
docker compose up -d --build db backend
if errorlevel 1 (echo Не удалось запустить Docker. Откройте Docker Desktop, дождитесь Engine running и повторите. & pause & exit /b 1)

echo [2/3] Жду, пока бэкенд ответит...
set /a n=0
:wait
curl -s -f http://localhost:8000/api/health >nul 2>&1 && goto ready
set /a n+=1
if %n% geq 90 (echo Бэкенд не отвечает. Посмотрите логи: docker compose logs backend & pause & exit /b 1)
timeout /t 1 >nul
goto wait
:ready

echo [3/3] Запускаю фронтенд...
cd frontend
if not exist node_modules (echo Устанавливаю зависимости фронтенда, это нужно один раз... & call npm install)
start "" cmd /c "timeout /t 5 >nul & start http://localhost:5173"
echo.
echo Приложение: http://localhost:5173   Документация API: http://localhost:8000/docs
echo Чтобы остановить фронтенд, закройте это окно. Базу и бэкенд останавливает stop.bat
echo.
call npm run dev
