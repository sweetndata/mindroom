@echo off
rem mindroom - real mode (Muse 2 + Higgsfield + DNP printer).
rem If the server exits for any reason it is restarted after 3 seconds. Close this window to stop.
rem Extra arguments are passed through, e.g.  run_real.bat --video sim   (rehearsal without API cost)
setlocal
cd /d "%~dp0.."
set "PYTHONIOENCODING=utf-8"
set "PYTHONPATH=%CD%\src;%PYTHONPATH%"
set "PY=%USERPROFILE%\.venvs\luvfume\Scripts\python.exe"
if not exist "%PY%" (
  echo [mindroom] Python venv not found: %PY%
  echo [mindroom] See docs\11_mindroom.md section 2 to install.
  pause
  exit /b 1
)
:loop
echo [mindroom] %date% %time% starting server (real mode)
"%PY%" -m mindroom.cli run --mode real %*
echo [mindroom] %date% %time% server exited with code %errorlevel% - restarting in 3 seconds (Ctrl+C to stop)
timeout /t 3 /nobreak >nul
goto loop
