@echo off
rem Open the three mindroom screens in Chrome:
rem   operator   - normal window (tablet can also open http://<server-ip>:8600/operator/)
rem   visualizer - kiosk (full screen), autoplay allowed
rem   led        - kiosk (full screen), autoplay allowed
rem Optional environment variables:
rem   MINDROOM_URL      server address (default http://localhost:8600)
rem   MINDROOM_KEY      access key; appended as ?key=... when set
rem   MINDROOM_VIS_POS  window position for the visualizer, e.g. 1920,0 (puts kiosk on that monitor)
rem   MINDROOM_LED_POS  window position for the LED screen, e.g. 3840,0
rem MINDROOM_KEY may contain only letters A-Z a-z, digits 0-9, "-" and "_" (it goes into a URL unencoded).
rem   Any other character: this script prints a message and stops. Choose a key without such characters.
setlocal EnableDelayedExpansion
set "BASE=%MINDROOM_URL%"
if "%BASE%"=="" set "BASE=http://localhost:8600"
set "KEYQ="
if defined MINDROOM_KEY (
  set "KEYCHECK=%TEMP%\mindroom_keycheck_%RANDOM%.txt"
  > "!KEYCHECK!" echo(!MINDROOM_KEY!
  findstr /r /x /c:"[0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_-]*" "!KEYCHECK!" >nul
  set "KEYBAD=!errorlevel!"
  del "!KEYCHECK!" >nul 2>&1
  if not "!KEYBAD!"=="0" (
    echo [mindroom] MINDROOM_KEY contains characters other than letters, digits, - and _.
    echo [mindroom] Set a key made only of those characters ^(also in config mindroom.server.access_key^) and try again.
    pause
    exit /b 1
  )
  set "KEYQ=?key=!MINDROOM_KEY!"
)

set "CHROME=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" set "CHROME=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" set "CHROME=%LocalAppData%\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" (
  echo [mindroom] Chrome not found. Install Google Chrome or edit this file.
  pause
  exit /b 1
)

set "PROFILES=%LocalAppData%\mindroom\chrome"
set "VISPOS="
if not "%MINDROOM_VIS_POS%"=="" set "VISPOS=--window-position=%MINDROOM_VIS_POS%"
set "LEDPOS="
if not "%MINDROOM_LED_POS%"=="" set "LEDPOS=--window-position=%MINDROOM_LED_POS%"
rem --hide-crash-restore-bubble: no "Restore pages?" bubble after a power cut (current Chrome ignores
rem   the older --disable-session-crashed-bubble, kept for old versions). --noerrdialogs: no error popups.
set "KIOSK=--kiosk --autoplay-policy=no-user-gesture-required --no-first-run --hide-crash-restore-bubble --noerrdialogs --disable-features=Translate --disable-session-crashed-bubble --disable-infobars"

start "" "%CHROME%" --new-window --no-first-run --user-data-dir="%PROFILES%\operator" "%BASE%/operator/%KEYQ%"
start "" "%CHROME%" %KIOSK% %VISPOS% --user-data-dir="%PROFILES%\visualizer" "%BASE%/visualizer/%KEYQ%"
start "" "%CHROME%" %KIOSK% %LEDPOS% --user-data-dir="%PROFILES%\led" "%BASE%/led/%KEYQ%"
endlocal
