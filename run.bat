@echo off
rem Starts Backpack from source. Needs Python 3.9+; py7zr is installed once for 7z backups
rem (without it the app still works and saves backups as ZIP).
cd /d "%~dp0"
where py >nul 2>&1 && (
    py -3 -c "import py7zr" 2>nul || py -3 -m pip install --quiet --user py7zr
    start "" pyw -3 "%~dp0Backpack.py" %*
    exit /b
)
python -c "import py7zr" 2>nul || python -m pip install --quiet --user py7zr
start "" pythonw "%~dp0Backpack.py" %*
