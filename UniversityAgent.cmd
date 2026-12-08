@echo off
rem Launches University Agent (no terminal needed afterwards). Builds the interface the first time.
setlocal
set "ROOT=%~dp0"
set "PATH=%ROOT%runtime\node;%PATH%"
cd /d "%ROOT%app\desktop"
if not exist "dist\index.html" call npm run build
if not exist "node_modules\electron\dist\electron.exe" (
  echo Electron is not installed. Run: npm install   in app\desktop
  pause
  exit /b 1
)
start "" "node_modules\electron\dist\electron.exe" .
endlocal
