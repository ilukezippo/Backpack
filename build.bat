@echo off
rem Builds dist\PC_Savegame_Manager.exe (the same way the GitHub workflow does)
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3 -m venv .venv || python -m venv .venv
)
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install pyinstaller || (pause & exit /b 1)
".venv\Scripts\pyinstaller.exe" --noconfirm --onefile --windowed --name PC_Savegame_Manager ^
  --icon logo.ico --add-data "logo.png;." --add-data "logo.ico;." ^
  PC_Savegame_Manager.py || (pause & exit /b 1)
echo.
echo Built: dist\PC_Savegame_Manager.exe
pause
