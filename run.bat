@echo off
rem Starts Backpack from source. It only needs the Python standard library.
cd /d "%~dp0"
where pyw >nul 2>&1 && (start "" pyw -3 "%~dp0Backpack.py" %* & exit /b)
start "" pythonw "%~dp0Backpack.py" %*
