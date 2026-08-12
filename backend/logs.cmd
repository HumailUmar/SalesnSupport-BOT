@echo off
REM ============================================================================
REM View Docker Logs for Sales & Support Bot Backend
REM ============================================================================

echo.
echo ========================================
echo   Viewing Docker Logs...
echo   Press Ctrl+C to exit
echo ========================================
echo.

docker-compose logs -f --tail=100
