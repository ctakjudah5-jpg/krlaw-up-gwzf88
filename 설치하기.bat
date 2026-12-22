@echo off
cd /d "%~dp0"
set "PYEXE="
py -c "import sys" >nul 2>nul
if not errorlevel 1 set "PYEXE=py"
if not defined PYEXE python -c "import sys" >nul 2>nul
if not defined PYEXE if not errorlevel 1 set "PYEXE=python"
if defined PYEXE %PYEXE% "%~dp0setup_key.py"
if defined PYEXE if exist "%~dp0law_oc.txt" %PYEXE% "%~dp007_register.py"
if defined PYEXE if not exist "%~dp0law_oc.txt" echo [!] Key was not saved - double-click this file again
if not defined PYEXE echo [!] Python not found - see step 0-A (alias OFF + reinstall)
pause
