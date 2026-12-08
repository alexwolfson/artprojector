@echo off
rem Double-click to run prep_painting.py on Windows. Installs Pillow the first time.
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  echo Python is not installed. Get it from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH" and "tcl/tk" during setup.
  pause
  exit /b 1
)
py -c "import PIL.ImageTk" 2>nul
if errorlevel 1 (
  echo Installing Pillow...
  py -m pip install --user --upgrade pillow
  if errorlevel 1 ( pause & exit /b 1 )
)
start "" pyw prep_painting.py
