@echo off
REM ============================================================================
REM Docker Stop Script for Sales & Support Bot Backend
REM ============================================================================

echo.
echo ========================================
echo   Stopping Docker Containers...
echo ========================================
echo.

docker-compose down

echo.
echo [INFO] All containers stopped
echo.
pause
