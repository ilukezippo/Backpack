@echo off
rem Starts PC Savegame Manager from source. It only needs the Python standard library.
cd /d "%~dp0"
where pyw >nul 2>&1 && (start "" pyw -3 "%~dp0PC_Savegame_Manager.py" %* & exit /b)
start "" pythonw "%~dp0PC_Savegame_Manager.py" %*
