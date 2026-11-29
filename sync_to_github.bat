@echo off
title Sync LoanVault Pro to GitHub
echo ======================================================================
echo   Syncing LoanVault Pro to GitHub (zipbodo-wq/loan-vault-pro)
echo ======================================================================
echo.
echo   IMPORTANT PRIVACY CHECK:
echo   Upload: app, static, tests, server.py, README.md, Procfile,
echo           requirements.txt, render.yaml, launch_loan_vault.bat,
echo           launch_background.vbs, stop_server.bat, .gitignore,
echo           INTERNATIONAL_MASTER_PROMPT.md
echo   DO NOT upload the "data" or "__pycache__" folders!
echo.

:: Open GitHub repository upload page directly in browser
start https://github.com/zipbodo-wq/loan-vault-pro/upload/main

:: Open local folder in Explorer
explorer.exe "%~dp0"

echo [OK] Browser and folder opened. Drag project files (except data) into GitHub.
pause
