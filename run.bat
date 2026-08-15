@echo off
chcp 65001 > nul
echo.
echo ========================================================
echo        راه‌اندازی سامانه کلاس دهم - پایگاه جامع آموزشی
echo ========================================================
echo.

if not exist "venv" (
    echo در حال ساخت محیط مجازی Python (venv)...
    python -m venv venv
)

echo در حال فعال‌سازی محیط مجازی...
call venv\Scripts\activate.bat

echo در حال نصب پیش‌نیازها...
pip install -r requirements.txt

echo.
echo در حال اجرای برنامه و باز کردن مرورگر...
start http://localhost:5000
python app.py

pause
