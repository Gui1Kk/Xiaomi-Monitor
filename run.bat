@echo off
setlocal
cd /d "%~dp0"
set "PYTHON_EXE=.venv312\Scripts\python.exe"
if not exist "%PYTHON_EXE%" set "PYTHON_EXE=.venv\Scripts\python.exe"
if not exist "%PYTHON_EXE%" (
  echo Virtual environment not found. Run build.bat to create the supported environment.
  exit /b 1
)
"%PYTHON_EXE%" -m xiaomi_mesh_monitor
