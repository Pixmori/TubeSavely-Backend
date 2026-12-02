@echo off
setlocal enabledelayedexpansion

REM Set title
title TubeSavely Backend Server

REM Set color
color 0A

REM Create logs directory
if not exist "logs" mkdir logs

REM Get timestamp for log filename
set "timestamp=%date:~0,4%%date:~5,2%%date:~8,2%_%time:~0,2%%time:~3,2%%time:~6,2%"
set "timestamp=!timestamp: =0!"
set "log_file=logs\startup_!timestamp!.log"

echo [%date% %time%] Starting TubeSavely Backend Server... >> "!log_file!"

REM Check if Python is installed
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Python is not installed or not in PATH >> "!log_file!"
    echo [ERROR] Please install Python and add it to PATH
    pause
    exit /b 1
)

REM Check and create virtual environment
if not exist "venv" (
    echo [%date% %time%] Creating virtual environment... >> "!log_file!"
    python -m venv venv
    if !errorlevel! neq 0 (
        echo [ERROR] Failed to create virtual environment >> "!log_file!"
        echo [ERROR] Failed to create virtual environment
        pause
        exit /b 1
    )
)

REM Activate virtual environment
call venv\Scripts\activate
if %errorlevel% neq 0 (
    echo [ERROR] Failed to activate virtual environment >> "!log_file!"
    echo [ERROR] Failed to activate virtual environment
    pause
    exit /b 1
)

REM Check dependencies
pip freeze | findstr /C:"fastapi" >nul
if %errorlevel% neq 0 (
    echo [%date% %time%] Installing dependencies... >> "!log_file!"
    pip install -r requirements.txt
    if !errorlevel! neq 0 (
        echo [ERROR] Failed to install dependencies >> "!log_file!"
        echo [ERROR] Failed to install dependencies
        pause
        exit /b 1
    )
)

REM Run database migrations
echo [%date% %time%] Running database migrations... >> "!log_file!"
alembic upgrade head
if %errorlevel% neq 0 (
    echo [ERROR] Database migration failed >> "!log_file!"
    echo [ERROR] Database migration failed
    pause
    exit /b 1
)

REM Check if Redis is installed
redis-cli ping >nul 2>&1
if %errorlevel% neq 0 (
    echo [WARNING] Redis might not be installed or running >> "!log_file!"
    echo [WARNING] Redis might not be installed or running
    choice /C YN /M "Do you want to continue without Redis"
    if !errorlevel! equ 2 (
        echo User chose to exit >> "!log_file!"
        exit /b 1
    )
) else (
    echo [%date% %time%] Redis is running >> "!log_file!"
)

REM Set environment variables
set PYTHONPATH=%cd%
set ENVIRONMENT=development
set PORT=8000

REM Start FastAPI server
echo [%date% %time%] Starting FastAPI server on port %PORT%... >> "!log_file!"
echo =====================================
echo  TubeSavely Backend Server
echo  Port: %PORT%
echo  Environment: %ENVIRONMENT%
echo  Logs: %log_file%
echo =====================================

cd app
python -m uvicorn main:app --reload --host 0.0.0.0 --port %PORT%
if %errorlevel% neq 0 (
    echo [ERROR] Failed to start FastAPI server >> "..\!log_file!"
    echo [ERROR] Failed to start FastAPI server
    pause
    exit /b 1
)

REM Keep window open if server stops
pause
