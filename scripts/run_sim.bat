@echo off
rem mindroom - simulation mode (no headband, no API cost, printer saves PNG only).
rem Extra arguments are passed through, e.g.  run_sim.bat --open   or   run_sim.bat --config config/test_soak.yaml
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
"%PY%" -m mindroom.cli run --mode sim %*
endlocal
