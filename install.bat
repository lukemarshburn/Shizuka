@echo off
rem SPDX-License-Identifier: GPL-2.0-only
rem Plug in the phone (USB debugging on), then double-click this file.
setlocal
cd /d "%~dp0"
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (where python >nul 2>nul && set "PY=python")
if not defined PY (
  echo Python 3.10+ is required. Install it with:  winget install -e --id Python.Python.3.12
  echo then open a new window and run install.bat again.
  pause
  exit /b 1
)
%PY% tools\install_to_phone.py %*
set "RC=%ERRORLEVEL%"
echo.
pause
exit /b %RC%
