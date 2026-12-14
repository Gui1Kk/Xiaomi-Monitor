@echo off
setlocal
cd /d "%~dp0"
set "PYTHON_EXE=.venv312\Scripts\python.exe"
if not exist "%PYTHON_EXE%" set "PYTHON_EXE=.venv\Scripts\python.exe"
if not exist "%PYTHON_EXE%" (
  python -m venv .venv || exit /b 1
  set "PYTHON_EXE=.venv\Scripts\python.exe"
)
"%PYTHON_EXE%" --version
"%PYTHON_EXE%" -m ensurepip --upgrade >nul 2>&1
"%PYTHON_EXE%" -m pip install -r requirements-dev.txt || exit /b 1
"%PYTHON_EXE%" -m pytest || exit /b 1
rem Prevent unrelated native toolchains on PATH from contaminating bundled DLL resolution.
set "PATH=%SystemRoot%\System32;%SystemRoot%;%SystemRoot%\System32\Wbem;%CD%\.venv312\Scripts;%CD%\.venv\Scripts"
if exist dist\XiaomiMeshMonitorDir rmdir /s /q dist\XiaomiMeshMonitorDir
"%PYTHON_EXE%" -m PyInstaller --noconfirm --clean XiaomiMeshMonitor.spec || exit /b 1
echo.
echo Build complete: %CD%\dist\XiaomiMeshMonitor.exe
