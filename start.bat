@echo off
REM NFT Metadata Tool - Startup Script
REM Starts the Flask backend server

echo ============================================
echo NFT Metadata Tool
echo ============================================
echo Starting server...
echo.
echo Once started, open: http://localhost:5000
echo Press Ctrl+C to stop the server
echo ============================================
echo.

python run.py

REM Keep window open if there's an error
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo Error starting the application. Press any key to exit.
    pause >nul
)
