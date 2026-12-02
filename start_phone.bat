@echo off
chcp 65001 >nul
title PC Agent (доступ с телефона) - не закрывай это окно
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0bootstrap.ps1" -Mode phone %*
set "EXITCODE=%ERRORLEVEL%"
if not "%EXITCODE%"=="0" echo Запуск не удался. Проверь сообщение об ошибке выше.
pause
exit /b %EXITCODE%
