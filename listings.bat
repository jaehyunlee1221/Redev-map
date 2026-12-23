@echo off
rem Redev-map: put my Naver listing records (C:\naver-watcher) on my own map.
rem   listings.bat          -> upload now (encrypted) and repeat every day at 09:30, 14:30, 21:30
rem   listings.bat remove   -> stop repeating
rem The map repo is public, so the file is encrypted. The key stays in .env on this PC.
setlocal
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
if /i "%~1"=="remove" (
  powershell -NoProfile -ExecutionPolicy Bypass -File setup\install_listings.ps1 -Remove
  goto :end
)
if not exist logs mkdir logs
(
  git pull --rebase --autostash -q 2>nul
)
if not exist .venv\Scripts\python.exe (
  py -3 -m venv .venv 2>nul || python -m venv .venv
)
.venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto :end
if /i "%~1"=="auto" (
  .venv\Scripts\python.exe -m pipeline.listings >> logs\listings.log 2>&1
  exit /b
)
.venv\Scripts\python.exe -m pipeline.listings
if errorlevel 1 goto :end
powershell -NoProfile -ExecutionPolicy Bypass -File setup\install_listings.ps1
if exist my_map_link.txt start "" notepad my_map_link.txt
:end
if /i not "%~1"=="auto" pause
