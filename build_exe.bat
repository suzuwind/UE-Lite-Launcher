@echo off
set "APP_DIR=%~dp0."
cd /d "%APP_DIR%"
python -m PyInstaller --noconfirm --onefile --windowed ^
  --name "Lite Launcher" ^
  --optimize 2 ^
  --icon "%APP_DIR%\assets\app_icon.ico" ^
  --add-data "%APP_DIR%\assets\app_icon.ico;assets" ^
  --add-data "%APP_DIR%\assets\header_icon.png;assets" ^
  --paths "%APP_DIR%" ^
  --hidden-import ui_app ^
  --hidden-import fast_preview ^
  --hidden-import ue_optimizer ^
  --exclude-module unittest ^
  --exclude-module pydoc ^
  --exclude-module doctest ^
  --exclude-module pdb ^
  --exclude-module difflib ^
  --exclude-module http ^
  --exclude-module html ^
  --exclude-module email ^
  --exclude-module xml ^
  --exclude-module xmlrpc ^
  --exclude-module urllib ^
  --exclude-module sqlite3 ^
  --exclude-module decimal ^
  --exclude-module tarfile ^
  --exclude-module multiprocessing ^
  --exclude-module asyncio ^
  --exclude-module concurrent ^
  --exclude-module bz2 ^
  --exclude-module lzma ^
  --exclude-module ssl ^
  --exclude-module ftplib ^
  --exclude-module poplib ^
  --exclude-module imaplib ^
  --exclude-module smtplib ^
  --exclude-module telnetlib ^
  --exclude-module socketserver ^
  --exclude-module venv ^
  --exclude-module ensurepip ^
  --exclude-module tkinter.tix ^
  --exclude-module tkinter.scrolledtext ^
  --exclude-module turtle ^
  --exclude-module PIL ^
  --distpath "%APP_DIR%" ^
  --workpath "%APP_DIR%\_build" ^
  --specpath "%APP_DIR%\_build" ^
  "%APP_DIR%\main.py"
rmdir /s /q "%APP_DIR%\_build" 2>nul
echo Build complete: "%APP_DIR%\Lite Launcher.exe"
