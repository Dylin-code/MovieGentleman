@echo off
setlocal
cd /d "%~dp0"

if "%HOST%"=="" set HOST=127.0.0.1
if "%PORT%"=="" set PORT=9000

set "BOOTSTRAP_MODULE=backend.scripts.bootstrap"

call :run_python "%LocalAppData%\Programs\Python\Python313\python.exe"
if not errorlevel 9009 exit /b %errorlevel%

call :run_python "%UserProfile%\AppData\Local\Programs\Python\Python313\python.exe"
if not errorlevel 9009 exit /b %errorlevel%

call :run_python "%LocalAppData%\Programs\Python\Python312\python.exe"
if not errorlevel 9009 exit /b %errorlevel%

call :run_python "%UserProfile%\AppData\Local\Programs\Python\Python312\python.exe"
if not errorlevel 9009 exit /b %errorlevel%

where python >nul 2>nul
if %errorlevel%==0 (
    python -m pip --version >nul 2>nul
    if %errorlevel%==0 (
        python -m %BOOTSTRAP_MODULE%
        if errorlevel 1 pause
        exit /b %errorlevel%
    )
)

echo Python 3.12+ not found. Install Python first, then rerun start.cmd.
pause
exit /b 1

:run_python
if exist %1 (
    %1 -m %BOOTSTRAP_MODULE%
    if errorlevel 1 pause
    exit /b %errorlevel%
)
exit /b 9009
