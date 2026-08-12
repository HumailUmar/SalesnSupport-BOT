@echo off
REM ============================================================================
REM Docker Startup Script for Sales & Support Bot Backend
REM ============================================================================

echo.
echo ========================================
echo   Sales & Support Bot - Backend
echo   Starting Docker Environment...
echo ========================================
echo.

REM Check if Docker is running
docker info >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Docker is not running!
    echo Please start Docker Desktop and try again.
    pause
    exit /b 1
)

echo [INFO] Docker is running
echo.

REM Check if .env file exists
if not exist ".env" (
    echo [WARNING] .env file not found. Creating from .env.example...
    copy .env.example .env
    echo.
    echo [IMPORTANT] Please edit .env file and add your API keys!
    echo Press any key to open .env in notepad...
    pause >nul
    notepad .env
)

echo [INFO] Building and starting containers...
echo.

REM Stop existing containers
docker-compose down

REM Build and start containers
docker-compose up --build -d

echo.
echo [INFO] Waiting for services to be healthy...
timeout /t 10 /nobreak >nul

REM Check service health
echo.
echo [INFO] Checking service status...
docker-compose ps

echo.
echo ========================================
echo   Services Started Successfully!
echo ========================================
echo.
echo   PostgreSQL:   localhost:5432
echo   Redis:        localhost:6379
echo   FastAPI:      http://localhost:8000
echo   API Docs:     http://localhost:8000/api/v1/docs
echo   Health Check: http://localhost:8000/health
echo.
echo   View logs:    docker-compose logs -f
echo   Stop all:     docker-compose down
echo ========================================
echo.

REM Open browser to API docs
echo [INFO] Opening API documentation in browser...
timeout /t 5 /nobreak >nul
start http://localhost:8000/api/v1/docs

echo.
echo Press any key to view live logs (Ctrl+C to exit logs)...
pause >nul

docker-compose logs -f
