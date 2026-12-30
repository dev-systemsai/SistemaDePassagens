@echo off
setlocal
cd /d "%~dp0"
set "ATAC_HOST=127.0.0.1"
set "ATAC_PORT=8000"
echo Sistema de Passagens - http://127.0.0.1:8000
echo Mantenha esta janela aberta durante o uso do sistema.
".venv\Scripts\python.exe" app.py
if errorlevel 1 pause
