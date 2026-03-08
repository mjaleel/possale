@echo off
echo.
echo ========================================
echo    POS System - Starting...
echo ========================================
echo.
echo Installing requirements...
echo.

pip install fastapi "uvicorn[standard]" python-escpos pyserial

echo.
echo Starting server...
echo.
echo ========================================
echo  Open on PC     : http://localhost:8000
echo  Open on Mobile : see IP below
echo ========================================
echo.

python main.py
pause
