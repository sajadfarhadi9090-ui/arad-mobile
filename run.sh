#!/usr/bin/env bash
echo "========================================================"
echo "       راه‌اندازی سامانه کلاس دهم - پایگاه جامع آموزشی"
echo "========================================================"
echo ""

if [ ! -d "venv" ]; then
    echo "در حال ساخت محیط مجازی Python (venv)..."
    python3 -m venv venv
fi

echo "در حال فعال‌سازی محیط مجازی..."
source venv/bin/activate

echo "در حال نصب پیش‌نیازها..."
pip install -r requirements.txt

echo ""
echo "در حال اجرای سامانه روی http://0.0.0.0:${PORT:-5000}..."
python3 app.py
