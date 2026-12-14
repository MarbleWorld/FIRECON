@echo off
cd /d "%~dp0server"
if not defined FIRECON_DIR set "FIRECON_DIR=C:\Users\magst\OneDrive\Pictures\Desktop\FIRECON"
if not defined FIRECON_CACHE set "FIRECON_CACHE=%LOCALAPPDATA%\Firecon\WestwideCache"
if not defined FIRECON_DISPLAY_MAX_DIM set "FIRECON_DISPLAY_MAX_DIM=16384"
if not defined FIRECON_TILE_CACHE_MB set "FIRECON_TILE_CACHE_MB=1024"
if not defined FIRECON_DEFAULT_MIN set "FIRECON_DEFAULT_MIN=0"
if not defined FIRECON_DEFAULT_MAX set "FIRECON_DEFAULT_MAX=100"
if not defined FIRECON_PREWARM_ZOOM set "FIRECON_PREWARM_ZOOM=7"
if not defined FIRECON_ORIGINS set "FIRECON_ORIGINS=https://shaynegeo.github.io,http://localhost:8000,http://127.0.0.1:8000"
if not exist ".venv\Scripts\python.exe" (
  py -3 -m venv .venv
  if errorlevel 1 goto fail
  .venv\Scripts\python.exe -m pip install -r requirements.txt
  if errorlevel 1 goto fail
)
echo Local viewer: http://127.0.0.1:8000
echo Persistent shared cache: %FIRECON_CACHE%
echo V6 publisher prepares all dated rasters, newest first. Keep this window open.
.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
:fail
pause
