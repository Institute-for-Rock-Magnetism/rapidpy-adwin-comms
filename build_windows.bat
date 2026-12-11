@echo off
setlocal
set "APP_DIR=%~dp0"
set "REPO_ROOT=%~dp0..\.."
cd /d "%APP_DIR%"
set "VENV_PY=%REPO_ROOT%\.venv\Scripts\python.exe"
if defined RAPIDPY_BUILD_PYTHON (
    set "PYTHON_EXE=%RAPIDPY_BUILD_PYTHON%"
) else if exist "%VENV_PY%" (
	set "PYTHON_EXE=%VENV_PY%"
) else (
	set "PYTHON_EXE=python"
)
"%PYTHON_EXE%" "%APP_DIR%tools\generate_icon.py"
pushd "%REPO_ROOT%"
"%PYTHON_EXE%" -m PyInstaller --noconfirm --clean installer\rapid_adwin_comms.spec
if %errorlevel% neq 0 exit /b %errorlevel%
popd
echo Build complete: %REPO_ROOT%\dist\RapidPyADWin.exe
if "%RAPIDPY_SKIP_INSTALL%"=="1" exit /b 0
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%REPO_ROOT%\tools\install_windows_apps.ps1" -App adwin_comms
exit /b %errorlevel%
