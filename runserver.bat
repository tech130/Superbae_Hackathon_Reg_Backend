@echo off
rem ============================================================
rem  runserver.bat - starts the dev server using this project's own
rem  virtual environment, so you never have to activate it or see
rem  "No module named 'django'".
rem
rem  Uses superbaevenv if present, otherwise venv.
rem  First time only:  setup.bat
rem
rem  Usage:  runserver.bat [any manage.py runserver args]
rem  e.g.:   runserver.bat
rem          runserver.bat 127.0.0.1:8001
rem ============================================================
cd /d "%~dp0"
set "PY=superbaevenv\Scripts\python.exe"
if not exist "%PY%" set "PY=venv\Scripts\python.exe"
if not exist "%PY%" (
  echo No virtual environment found. Run setup.bat first.
  exit /b 1
)
"%PY%" manage.py runserver %*
