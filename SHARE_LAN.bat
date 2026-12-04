@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUNBUFFERED=1
echo.
echo Папка lan_share — только локальная сеть, в git не входит.
echo.
python scripts\serve_lan_share.py
echo.
pause
