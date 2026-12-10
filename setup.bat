@echo off
rem ============================================================
rem  setup.bat - one-time setup: creates the virtual environment,
rem  installs the pinned requirements and applies the migrations.
rem  Re-run it safely whenever requirements.txt changes.
rem ============================================================
cd /d "%~dp0"
set "PY=superbaevenv\Scripts\python.exe"
if not exist "%PY%" set "PY=venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Creating the virtual environment superbaevenv...
  python -m venv superbaevenv || exit /b 1
  set "PY=superbaevenv\Scripts\python.exe"
)
echo Installing requirements...
"%PY%" -m pip install --disable-pip-version-check -r requirements.txt || exit /b 1
echo Applying migrations...
"%PY%" manage.py migrate || exit /b 1
echo.
echo Done. Start the server with:  runserver.bat
