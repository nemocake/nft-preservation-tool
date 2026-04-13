@echo off
REM NFT Preservation Tool — Windows launcher.
REM Activates ./venv if present, then starts the Flask backend on :5000.

echo ============================================
echo NFT Preservation Tool
echo ============================================
echo Starting server...
echo.
echo Once started, open: http://localhost:5000
echo Press Ctrl+C to stop the server
echo ============================================
echo.

REM Activate local venv if it exists.
if exist "%~dp0venv\Scripts\activate.bat" (
    call "%~dp0venv\Scripts\activate.bat"
)

python "%~dp0run.py"

REM Keep window open if there's an error.
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo Error starting the application. Press any key to exit.
    pause >nul
)
