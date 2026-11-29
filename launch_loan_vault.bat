@echo off
title KJR LoanVault Pro Server (KEEP OPEN / MINIMIZE ONLY)
echo ======================================================================
echo   KJR LOANVAULT PRO - Multi-User Customer ^& Business Loan Data Store
echo   IMPORTANT: Keep this window open (minimize it) while using the app!
echo ======================================================================
echo.
echo Starting LoanVault Pro on http://localhost:8090 ...
echo.

where python >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Python was not found in PATH. Please install Python 3.10+ and retry.
    pause
    exit /b 1
)

python "%~dp0server.py"
pause
