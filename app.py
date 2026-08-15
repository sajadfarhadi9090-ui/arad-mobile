import os
import sys
import sqlite3
import mimetypes
import threading
import urllib.request
import subprocess
from datetime import datetime
from functools import wraps

from flask import (
    Flask, request, redirect, url_for, session, Response,
    send_from_directory, abort
)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

# Optional Jalali date support
try:
    import jdatetime
    def get_persian_date():
        return jdatetime.datetime.now().strftime("%Y/%m/%d %H:%M")
except ImportError:
    def get_persian_date():
        return datetime.now().strftime("%Y/%m/%d %H:%M")

DB_PATH = "dahom.db"
UPLOAD_FOLDER = "uploads"
VIDEOS_FOLDER = os.path.join(UPLOAD_FOLDER, "videos")
DOCS_FOLDER = os.path.join(UPLOAD_FOLDER, "docs")

os.makedirs(VIDEOS_FOLDER, exist_ok=True)
os.makedirs(DOCS_FOLDER, exist_ok=True)

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dahom_secret_key_2025_default_key_change_in_prod")
app.config["MAX_CONTENT_LENGTH"] = 500 * 1024 * 1024  # 500MB upload limit

ADMIN_PANEL_PATH = os.environ.get("ADMIN_PANEL_PATH", "/panel").rstrip('/')
if not ADMIN_PANEL_PATH.startswith('/'):
    ADMIN_PANEL_PATH = '/' + ADMIN_PANEL_PATH

# ==================== DATABASE INITIALIZATION ====================

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    c = conn.cursor()

    # Tables creation
    c.execute('''
    CREATE TABLE IF NOT EXISTS fields (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        icon TEXT NOT NULL,
        color TEXT NOT NULL,
        sort_order INTEGER DEFAULT 0
    )
    ''')

    c.execute('''
    CREATE TABLE IF NOT EXISTS subjects (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        sort_order INTEGER DEFAULT 0
    )
    ''')

    c.execute('''
    CREATE TABLE IF NOT EXISTS subject_fields (
        subject_id INTEGER NOT NULL,
        field_id INTEGER NOT NULL,
        is_common INTEGER DEFAULT 0,
        PRIMARY KEY (subject_id, field_id),
        FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE CASCADE,
        FOREIGN KEY (field_id) REFERENCES fields(id) ON DELETE CASCADE
    )
    ''')

    c.execute('''
    CREATE TABLE IF NOT EXISTS contents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        subject_id INTEGER NOT NULL,
        content_type TEXT NOT NULL, -- video, note, step, sample, book
        title TEXT NOT NULL,
        description TEXT,
        file_path TEXT,
        file_orig_name TEXT,
        mime TEXT,
        url TEXT,
        source TEXT DEFAULT 'local', -- local, url
        added_at TEXT NOT NULL,
        FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE CASCADE
    )
    ''')

    c.execute('''
    CREATE TABLE IF NOT EXISTS download_jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        content_id INTEGER NOT NULL,
        status TEXT DEFAULT 'pending', -- pending, processing, completed, failed
        progress INTEGER DEFAULT 0,
        error TEXT,
        FOREIGN KEY (content_id) REFERENCES contents(id) ON DELETE CASCADE
    )
    ''')

    c.execute('''
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    ''')

    c.execute('''
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        full_name TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    ''')

    # Default Settings
    c.execute("SELECT value FROM settings WHERE key='admin_password_hash'")
    if not c.fetchone():
        default_admin_hash = generate_password_hash("dahom123")
        c.execute("INSERT INTO settings (key, value) VALUES ('admin_password_hash', ?)", (default_admin_hash,))

    # Seed Fields
    c.execute("SELECT COUNT(*) as count FROM fields")
    if c.fetchone()["count"] == 0:
        c.executemany('''
        INSERT INTO fields (id, name, icon, color, sort_order) VALUES (?, ?, ?, ?, ?)
        ''', [
            (1, "ریاضی و فیزیک", "📐", "#2563eb", 1),
            (2, "علوم تجربی", "🔬", "#059669", 2),
            (3, "علوم انسانی", "🏛️", "#d97706", 3)
        ])

    # Seed Subjects (21 Grade 10 Subjects)
    c.execute("SELECT COUNT(*) as count FROM subjects")
    if c.fetchone()["count"] == 0:
        subjects_data = [
            # Common to all 3 fields (is_common=1)
            ("فارسی (۱)", [1, 2, 3], True),
            ("نگارش (۱)", [1, 2, 3], True),
            ("دین و زندگی (۱)", [1, 2, 3], True),
            ("عربی، زبان قرآن (۱)", [1, 2, 3], True),
            ("زبان انگلیسی (۱)", [1, 2, 3], True),
            ("کتاب کار انگلیسی (۱)", [1, 2, 3], True),
            ("جغرافیا عمومی", [1, 2, 3], True),
            ("آمادگی دفاعی", [1, 2, 3], True),
            ("تربیت بدنی (۱)", [1, 2, 3], True),
            ("تفکر و سواد رسانه‌ای", [1, 2, 3], True),
            ("کارگاه آفرینش هنر", [1, 2, 3], True),

            # Math & Science common
            ("شیمی (۱)", [1, 2], False),
            ("فیزیک (۱)", [1, 2], False),

            # Math specific
            ("ریاضی (۱)", [1], False),
            ("هندسه (۱)", [1], False),

            # Science specific
            ("زیست‌شناسی (۱)", [2], False),
            (" آزمایشگاه علوم تجربی (۱)", [2], False),

            # Humanities specific
            ("ریاضی و آمار (۱)", [3], False),
            ("تاریخ (۱)", [3], False),
            ("جامعه‌شناسی (۱)", [3], False),
            ("منطق", [3], False)
        ]

        for idx, (s_name, f_ids, is_comm) in enumerate(subjects_data, start=1):
            c.execute("INSERT INTO subjects (id, name, sort_order) VALUES (?, ?, ?)", (idx, s_name, idx))
            for fid in f_ids:
                c.execute("INSERT INTO subject_fields (subject_id, field_id, is_common) VALUES (?, ?, ?)",
                          (idx, fid, 1 if is_comm else 0))

    conn.commit()
    conn.close()

init_db()

# ==================== CONSTANTS & BADGE DICT ====================

TYPE_BADGES = {
    'video': {'label': 'ویدیو 🎬', 'color': '#e11d48', 'class': 'badge-video'},
    'note': {'label': 'جزوه 📄', 'color': '#2563eb', 'class': 'badge-note'},
    'step': {'label': 'گام به گام 📘', 'color': '#7c3aed', 'class': 'badge-step'},
    'sample': {'label': 'نمونه سوال 📝', 'color': '#059669', 'class': 'badge-sample'},
    'book': {'label': 'سوالات کتاب 📗', 'color': '#d97706', 'class': 'badge-book'}
}

# ==================== HTML TEMPLATES (f-strings) ====================

def render_page(title, content_html, active_nav=''):
    user_logged_in = 'user_id' in session
    admin_logged_in = session.get('is_admin', False)

    nav_user_html = ''
    if admin_logged_in:
        nav_user_html = f'''
        <span class="nav-link" style="color:var(--primary-color);font-weight:bold;">👑 مدیر سیستم</span>
        <a href="{ADMIN_PANEL_PATH}" class="nav-btn-secondary">پنل مدیریت</a>
        <a href="{ADMIN_PANEL_PATH}/logout" class="nav-link">خروج مدیر</a>
        '''
    elif user_logged_in:
        full_name = session.get('user_full_name', 'کاربر')
        nav_user_html = f'''
        <span class="nav-link">سلام، {full_name} 👋</span>
        <a href="/logout" class="nav-btn-secondary">خروج</a>
        '''
    else:
        nav_user_html = '''
        <a href="/login" class="nav-link">ورود</a>
        <a href="/register" class="nav-btn">ثبت‌نام</a>
        '''

    admin_footer_link = ''
    if admin_logged_in:
        admin_footer_link = f'<li><a href="{ADMIN_PANEL_PATH}">داشبورد مدیریت</a></li>'

    return f'''<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{title} | کلاس دهم</title>
    <link rel="stylesheet" href="/static/css/style.css">
</head>
<body>
    <!-- Header -->
    <header class="site-header">
        <div class="container header-inner">
            <a href="/" class="site-logo">
                <span>🎓</span>
                <span>کلاس دهم</span>
            </a>
            <nav class="site-nav">
                <a href="/" class="nav-link {'active' if active_nav == 'home' else ''}">خانه</a>
                <a href="/contents" class="nav-link {'active' if active_nav == 'contents' else ''}">بانک مطالب</a>
                {nav_user_html}
            </nav>
        </div>
    </header>

    <!-- Main Content -->
    <main style="flex:1;">
        {content_html}
    </main>

    <!-- Footer -->
    <footer class="site-footer">
        <div class="container">
            <div class="footer-grid">
                <div>
                    <div class="footer-col-title">🎓 درباره کلاس دهم</div>
                    <p style="font-size:0.9rem; line-height:1.7;">
                        پایگاه جامع آموزشی پایه دهم دوره دوم متوسطه. ارائه‌دهنده ویدیوهای آموزشی، جزوات، گام‌به‌گام و نمونه سوالات امتحانی تمامی رشته‌ها.
                    </p>
                </div>
                <div>
                    <div class="footer-col-title">دسترسی سریع</div>
                    <ul class="footer-links">
                        <li><a href="/">صفحه اصلی</a></li>
                        <li><a href="/contents">بانک جامع مطالب</a></li>
                        <li><a href="/login">ورود دانش‌آموزان</a></li>
                        <li><a href="/register">ثبت‌نام جدید</a></li>
                        {admin_footer_link}
                    </ul>
                </div>
                <div>
                    <div class="footer-col-title">رشته‌های تحصیلی</div>
                    <ul class="footer-links">
                        <li><a href="/field/1">ریاضی و فیزیک 📐</a></li>
                        <li><a href="/field/2">علوم تجربی 🔬</a></li>
                        <li><a href="/field/3">علوم انسانی 🏛️</a></li>
                    </ul>
                </div>
            </div>
            <div class="footer-bottom">
                <p>تمامی حقوق مادی و معنوی متعلق به سامانه «کلاس دهم» می‌باشد. ۱۴۰۳ - ۱۴۰۴ ©</p>
            </div>
        </div>
    </footer>

    <script src="/static/js/main.js"></script>
</body>
</html>'''

# ==================== HELPERS ====================

def get_stats():
    conn = get_db()
    c = conn.cursor()
    fields_cnt = c.execute("SELECT COUNT(*) FROM fields").fetchone()[0]
    subjects_cnt = c.execute("SELECT COUNT(*) FROM subjects").fetchone()[0]
    contents_cnt = c.execute("SELECT COUNT(*) FROM contents").fetchone()[0]
    videos_cnt = c.execute("SELECT COUNT(*) FROM contents WHERE content_type='video'").fetchone()[0]
    conn.close()
    return fields_cnt, subjects_cnt, contents_cnt, videos_cnt

def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('is_admin'):
            return redirect(f"{ADMIN_PANEL_PATH}/login")
        return f(*args, **kwargs)
    return decorated_function

# Background Job for Link Downloading
def process_background_download(content_id, url, content_type):
    def run_job():
        conn = get_db()
        c = conn.cursor()
        c.execute("UPDATE download_jobs SET status='processing' WHERE content_id=?", (content_id,))
        conn.commit()

        try:
            if content_type == 'video':
                filename = f"video_{content_id}.mp4"
                save_path = os.path.join(VIDEOS_FOLDER, filename)
                cmd = ["yt-dlp", "-o", save_path, "-f", "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best", url]
                res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=300)
                if res.returncode == 0 or os.path.exists(save_path):
                    c.execute("UPDATE contents SET file_path=?, file_orig_name=?, mime='video/mp4' WHERE id=?",
                              (save_path, filename, content_id))
                    c.execute("UPDATE download_jobs SET status='completed', progress=100 WHERE content_id=?", (content_id,))
                else:
                    c.execute("UPDATE download_jobs SET status='failed', error=? WHERE content_id=?", (res.stderr[:200], content_id))
            else:
                filename = f"doc_{content_id}.pdf"
                save_path = os.path.join(DOCS_FOLDER, filename)
                req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
                with urllib.request.urlopen(req, timeout=60) as response, open(save_path, 'wb') as out_file:
                    out_file.write(response.read())

                mime = mimetypes.guess_type(save_path)[0] or 'application/pdf'
                c.execute("UPDATE contents SET file_path=?, file_orig_name=?, mime=? WHERE id=?",
                          (save_path, filename, mime, content_id))
                c.execute("UPDATE download_jobs SET status='completed', progress=100 WHERE content_id=?", (content_id,))

            conn.commit()
        except Exception as e:
            c.execute("UPDATE download_jobs SET status='failed', error=? WHERE content_id=?", (str(e)[:200], content_id))
            conn.commit()
        finally:
            conn.close()

    thread = threading.Thread(target=run_job)
    thread.daemon = True
    thread.start()

# ==================== PUBLIC ROUTES ====================

@app.route('/')
def home():
    f_cnt, s_cnt, c_cnt, v_cnt = get_stats()

    conn = get_db()
    fields = conn.execute("SELECT * FROM fields ORDER BY sort_order").fetchall()
    recent_contents = conn.execute('''
    SELECT c.*, s.name as subject_name
    FROM contents c
    JOIN subjects s ON c.subject_id = s.id
    ORDER BY c.id DESC LIMIT 8
    ''').fetchall()
    conn.close()

    # Hero & Search HTML
    hero_html = f'''
    <section class="hero-section">
        <div class="container">
            <h1 class="hero-title">کلاس دهم | جامع‌ترین مرجع آموزش متوسطه دوم</h1>
            <p class="hero-subtitle">دسترسی آسان به ویدیوهای آموزشی، جزوات تکمیلی، گام به گام و نمونه سوالات تمامی رشته‌های پایه دهم</p>
            <div class="search-box-wrap">
                <form action="/search" method="GET" class="search-form">
                    <input type="text" name="q" class="search-input" placeholder="جستجوی درس، عنوان مطلب، ویدیو..." required>
                    <button type="submit" class="search-btn">جستجو 🔍</button>
                </form>
            </div>
        </div>
    </section>
    '''

    # Stats HTML
    stats_html = f'''
    <div class="container">
        <div class="stats-container">
            <div class="stat-card">
                <div class="stat-number">{f_cnt}</div>
                <div class="stat-label">رشته تحصیلی</div>
            </div>
            <div class="stat-card">
                <div class="stat-number">{s_cnt}</div>
                <div class="stat-label">درس اختصاصی و عمومی</div>
            </div>
            <div class="stat-card">
                <div class="stat-number">{c_cnt}</div>
                <div class="stat-label">مطلب و فایل آموزشی</div>
            </div>
            <div class="stat-card">
                <div class="stat-number">{v_cnt}</div>
                <div class="stat-label">ویدیو آموزشی</div>
            </div>
        </div>
    </div>
    '''

    # Fields Cards HTML
    field_cards_html = ''
    for f in fields:
        field_cards_html += f'''
        <a href="/field/{f['id']}" class="field-card">
            <div class="field-card-header">
                <span class="field-icon">{f['icon']}</span>
                <span class="field-title">{f['name']}</span>
            </div>
            <p style="color:var(--text-muted); font-size:0.9rem;">مشاهده لیست کامل دروس اختصاصی و عمومی رشته {f['name']}</p>
            <div style="margin-top:15px; text-align:left; color:var(--primary-color); font-weight:bold;">ورود به دروس ←</div>
        </a>
        '''

    fields_section = f'''
    <div class="container" style="margin-bottom:50px;">
        <div class="section-header">
            <h2 class="section-title">انتخاب رشته تحصیلی</h2>
        </div>
        <div class="fields-grid">
            {field_cards_html}
        </div>
    </div>
    '''

    # Recent Contents HTML
    recent_cards_html = ''
    if recent_contents:
        for item in recent_contents:
            bg_info = TYPE_BADGES.get(item['content_type'], {'label': 'مطلب', 'class': 'badge-note'})
            recent_cards_html += f'''
            <div class="content-card">
                <div class="content-card-body">
                    <span class="badge {bg_info['class']}">{bg_info['label']}</span>
                    <h3 class="content-card-title">{item['title']}</h3>
                    <p style="font-size:0.85rem; color:var(--primary-color); font-weight:500; margin-bottom:8px;">درس: {item['subject_name']}</p>
                    <p class="content-card-desc">{item['description'] or ''}</p>
                    <div class="content-card-footer">
                        <a href="/content/{item['id']}" class="btn btn-outline btn-sm btn-block">مشاهده و یادگیری</a>
                    </div>
                </div>
            </div>
            '''
    else:
        recent_cards_html = '<div style="grid-column:1/-1; text-align:center; padding:40px; color:var(--text-muted);">هنوز مطلبی ثبت نشده است.</div>'

    contents_section = f'''
    <div class="container">
        <div class="section-header">
            <h2 class="section-title">جدیدترین مطالب آموزشی</h2>
            <a href="/contents" style="font-weight:bold;">مشاهده همه مطالب ←</a>
        </div>
        <div class="contents-grid">
            {recent_cards_html}
        </div>
    </div>
    '''

    return render_page("صفحه اصلی", hero_html + stats_html + fields_section + contents_section, active_nav='home')


@app.route('/field/<int:field_id>')
def view_field(field_id):
    conn = get_db()
    field = conn.execute("SELECT * FROM fields WHERE id=?", (field_id,)).fetchone()
    if not field:
        conn.close()
        return abort(404)

    subjects = conn.execute('''
    SELECT s.*, sf.is_common
    FROM subjects s
    JOIN subject_fields sf ON s.id = sf.subject_id
    WHERE sf.field_id = ?
    ORDER BY sf.is_common ASC, s.sort_order ASC
    ''', (field_id,)).fetchall()
    conn.close()

    subjects_html = ''
    for s in subjects:
        common_tag = '<span style="background:#e0e7ff; color:#3730a3; padding:2px 8px; border-radius:12px; font-size:0.8rem; font-weight:bold;">مشترک تمامی رشته‌ها</span>' if s['is_common'] else '<span style="background:#fef3c7; color:#92400e; padding:2px 8px; border-radius:12px; font-size:0.8rem; font-weight:bold;">اختصاصی رشته</span>'
        subjects_html += f'''
        <div class="field-card">
            <div>
                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
                    <h3 style="font-size:1.2rem; font-weight:700;">{s['name']}</h3>
                    {common_tag}
                </div>
                <p style="color:var(--text-muted); font-size:0.9rem;">دسترسی به تمام جزوات، ویدیوها و نمونه سوالات {s['name']}</p>
            </div>
            <div style="margin-top:20px;">
                <a href="/subject/{s['id']}" class="btn btn-primary btn-block">مشاهده مطالب درس</a>
            </div>
        </div>
        '''

    page_html = f'''
    <div class="container" style="padding-top:40px; padding-bottom:50px;">
        <div style="background:var(--card-bg); padding:30px; border-radius:var(--card-radius); border:1px solid var(--border-color); margin-bottom:30px; display:flex; align-items:center; gap:20px;">
            <span style="font-size:3rem;">{field['icon']}</span>
            <div>
                <h1 style="font-size:2rem; font-weight:700; color:var(--primary-color);">دروس رشته {field['name']}</h1>
                <p style="color:var(--text-muted);">لیست تمامی دروس اختصاصی و عمومی پایه دهم رشته {field['name']}</p>
            </div>
        </div>
        <div class="fields-grid">
            {subjects_html}
        </div>
    </div>
    '''
    return render_page(f"دروس رشته {field['name']}", page_html)


@app.route('/subject/<int:subject_id>')
def view_subject(subject_id):
    conn = get_db()
    subject = conn.execute("SELECT * FROM subjects WHERE id=?", (subject_id,)).fetchone()
    if not subject:
        conn.close()
        return abort(404)

    contents = conn.execute("SELECT * FROM contents WHERE subject_id=? ORDER BY id DESC", (subject_id,)).fetchall()
    conn.close()

    tabs_html = '''
    <div class="tabs-nav">
        <div class="tab-item active" data-tab="all">همه مطالب</div>
        <div class="tab-item" data-tab="video">ویدیوها 🎬</div>
        <div class="tab-item" data-tab="note">جزوات 📄</div>
        <div class="tab-item" data-tab="step">گام به گام 📘</div>
        <div class="tab-item" data-tab="sample">نمونه سوالات 📝</div>
        <div class="tab-item" data-tab="book">سوالات کتاب 📗</div>
    </div>
    '''

    cards_html = ''
    if contents:
        for item in contents:
            bg_info = TYPE_BADGES.get(item['content_type'], {'label': 'مطلب', 'class': 'badge-note'})
            cards_html += f'''
            <div class="content-card" data-type="{item['content_type']}">
                <div class="content-card-body">
                    <span class="badge {bg_info['class']}">{bg_info['label']}</span>
                    <h3 class="content-card-title">{item['title']}</h3>
                    <p class="content-card-desc">{item['description'] or ''}</p>
                    <div class="content-card-footer">
                        <a href="/content/{item['id']}" class="btn btn-outline btn-sm btn-block">مشاهده و مطالعه</a>
                    </div>
                </div>
            </div>
            '''
    else:
        cards_html = '<div style="grid-column:1/-1; text-align:center; padding:50px; background:white; border-radius:18px; color:var(--text-muted);">هنوز مطلبی برای این درس ثبت نشده است.</div>'

    page_html = f'''
    <div class="container" style="padding-top:40px; padding-bottom:50px;">
        <div style="background:var(--card-bg); padding:25px 30px; border-radius:var(--card-radius); border:1px solid var(--border-color); margin-bottom:30px;">
            <h1 style="font-size:1.8rem; font-weight:700; color:var(--primary-color);">مطالب درس {subject['name']}</h1>
            <p style="color:var(--text-muted);">آرشیو کامل محتوای آموزشی درس {subject['name']}</p>
        </div>
        {tabs_html}
        <div class="contents-grid">
            {cards_html}
        </div>
    </div>
    '''
    return render_page(f"مطالب {subject['name']}", page_html)


@app.route('/content/<int:content_id>')
def view_content(content_id):
    conn = get_db()
    content = conn.execute('''
    SELECT c.*, s.name as subject_name
    FROM contents c
    JOIN subjects s ON c.subject_id = s.id
    WHERE c.id=?
    ''', (content_id,)).fetchone()

    job = conn.execute("SELECT * FROM download_jobs WHERE content_id=?", (content_id,)).fetchone()
    conn.close()

    if not content:
        return abort(404)

    is_logged_in = ('user_id' in session) or session.get('is_admin', False)
    bg_info = TYPE_BADGES.get(content['content_type'], {'label': 'مطلب', 'class': 'badge-note'})

    viewer_html = ''
    download_section_html = ''

    if content['source'] == 'url' and job and job['status'] in ['pending', 'processing']:
        viewer_html = '''
        <div style="background:#fffbe2; border:1px solid #fef08a; padding:30px; border-radius:18px; text-align:center; margin-bottom:25px;">
            <p style="font-size:1.2rem; font-weight:bold; color:#92400e;">⏳ محتوا در حال دریافت از لینک اصلی است...</p>
            <p style="color:#a16207; margin-top:8px;">لطفاً چند لحظه بعد صفحه را رفرش فرمایید.</p>
        </div>
        '''
    elif content['source'] == 'url' and job and job['status'] == 'failed':
        viewer_html = f'''
        <div style="background:#fef2f2; border:1px solid #fecaca; padding:25px; border-radius:18px; text-align:center; margin-bottom:25px;">
            <p style="font-size:1.1rem; font-weight:bold; color:#991b1b;">⚠️ خطای دانلود فایل از لینک منبع</p>
            <p style="color:#b91c1c; font-size:0.9rem; margin-top:5px;">خطا: {job['error'] or 'نامشخص'}</p>
        </div>
        '''
    elif content['content_type'] == 'video':
        viewer_html = f'''
        <div class="media-container">
            <video controls controlsList="nodownload" oncontextmenu="return false;">
                <source src="/media/{content['id']}" type="{content['mime'] or 'video/mp4'}">
                مرورگر شما از پخش مستقیم ویدیو پشتیبانی نمی‌کند.
            </video>
        </div>
        '''
    else: # Document / PDF
        viewer_html = f'''
        <div style="margin-bottom:25px;">
            <iframe src="/media/{content['id']}" class="doc-viewer-frame"></iframe>
        </div>
        '''

    # Download Button logic
    if is_logged_in:
        download_section_html = f'''
        <div style="background:#f0fdf4; border:1px solid #bbf7d0; padding:20px; border-radius:18px; display:flex; justify-content:space-between; align-items:center;">
            <div>
                <p style="font-weight:700; color:#166534;">✅ امکان دانلود فایل کامل برای شما فعال است</p>
                <p style="font-size:0.85rem; color:#15803d;">شما با حساب کاربری وارد شده‌اید.</p>
            </div>
            <a href="/media/{content['id']}?download=1" class="btn btn-secondary">دانلود مستقیم فایل 📥</a>
        </div>
        '''
    else:
        download_section_html = f'''
        <div style="background:#fffbe2; border:1px solid #fef08a; padding:20px; border-radius:18px; display:flex; justify-content:space-between; align-items:center;">
            <div>
                <p style="font-weight:700; color:#92400e;">🔒 دانلود فایل مخصوص کاربران ثبت‌نام‌شده است</p>
                <p style="font-size:0.85rem; color:#a16207;">برای دریافت و دانلود فایل‌های آموزشی ابتدا وارد حساب کاربری خود شوید.</p>
            </div>
            <a href="/login" class="btn btn-primary">ورود به حساب برای دانلود 🔑</a>
        </div>
        '''

    page_html = f'''
    <div class="container" style="padding-top:40px; padding-bottom:50px;">
        <div style="background:var(--card-bg); padding:30px; border-radius:var(--card-radius); border:1px solid var(--border-color); margin-bottom:25px;">
            <div style="display:flex; gap:10px; align-items:center; margin-bottom:12px;">
                <span class="badge {bg_info['class']}">{bg_info['label']}</span>
                <span style="font-weight:bold; color:var(--primary-color);">درس: {content['subject_name']}</span>
            </div>
            <h1 style="font-size:1.8rem; font-weight:700; color:var(--text-main); margin-bottom:15px;">{content['title']}</h1>
            <p style="color:var(--text-muted); line-height:1.8;">{content['description'] or 'توضیحات بیشتری برای این مطلب ثبت نشده است.'}</p>
        </div>

        {viewer_html}
        {download_section_html}
    </div>
    '''
    return render_page(content['title'], page_html)


@app.route('/contents')
def list_contents():
    q = request.args.get('q', '').strip()
    selected_type = request.args.get('type', '').strip()
    selected_subject = request.args.get('subject_id', '').strip()

    conn = get_db()
    subjects = conn.execute("SELECT * FROM subjects ORDER BY sort_order").fetchall()

    query = "SELECT c.*, s.name as subject_name FROM contents c JOIN subjects s ON c.subject_id = s.id WHERE 1=1"
    params = []

    if q:
        query += " AND (c.title LIKE ? OR c.description LIKE ?)"
        params.extend([f"%{q}%", f"%{q}%"])

    if selected_type in TYPE_BADGES:
        query += " AND c.content_type = ?"
        params.append(selected_type)

    if selected_subject.isdigit():
        query += " AND c.subject_id = ?"
        params.append(int(selected_subject))

    query += " ORDER BY c.id DESC"
    results = conn.execute(query, params).fetchall()
    conn.close()

    # Filter Form HTML
    subject_options = '<option value="">همه درس‌ها</option>'
    for s in subjects:
        sel = 'selected' if selected_subject == str(s['id']) else ''
        subject_options += f'<option value="{s["id"]}" {sel}>{s["name"]}</option>'

    type_options = '<option value="">همه انواع مطالب</option>'
    for k, v in TYPE_BADGES.items():
        sel = 'selected' if selected_type == k else ''
        type_options += f'<option value="{k}" {sel}>{v["label"]}</option>'

    filter_form_html = f'''
    <div style="background:var(--card-bg); padding:25px; border-radius:var(--card-radius); border:1px solid var(--border-color); margin-bottom:30px;">
        <form action="/contents" method="GET" style="display:grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap:15px; align-items:end;">
            <div>
                <label class="form-label">جستجو در عنوان / متن</label>
                <input type="text" name="q" value="{q}" class="form-control" placeholder="کلمه کلیدی...">
            </div>
            <div>
                <label class="form-label">درس</label>
                <select name="subject_id" class="form-control">
                    {subject_options}
                </select>
            </div>
            <div>
                <label class="form-label">نوع مطلب</label>
                <select name="type" class="form-control">
                    {type_options}
                </select>
            </div>
            <div>
                <button type="submit" class="btn btn-primary btn-block">اعمال فیلتر 🔍</button>
            </div>
        </form>
    </div>
    '''

    cards_html = ''
    if results:
        for item in results:
            bg_info = TYPE_BADGES.get(item['content_type'], {'label': 'مطلب', 'class': 'badge-note'})
            cards_html += f'''
            <div class="content-card">
                <div class="content-card-body">
                    <span class="badge {bg_info['class']}">{bg_info['label']}</span>
                    <h3 class="content-card-title">{item['title']}</h3>
                    <p style="font-size:0.85rem; color:var(--primary-color); font-weight:500; margin-bottom:8px;">درس: {item['subject_name']}</p>
                    <p class="content-card-desc">{item['description'] or ''}</p>
                    <div class="content-card-footer">
                        <a href="/content/{item['id']}" class="btn btn-outline btn-sm btn-block">مشاهده و مطالعه</a>
                    </div>
                </div>
            </div>
            '''
    else:
        cards_html = '<div style="grid-column:1/-1; text-align:center; padding:50px; background:white; border-radius:18px; color:var(--text-muted);">هیچ مطلبی مطابق با فیلتر شما یافت نشد.</div>'

    page_html = f'''
    <div class="container" style="padding-top:40px; padding-bottom:50px;">
        <div class="section-header">
            <h1 class="section-title">بانک جامع مطالب آموزشی</h1>
        </div>
        {filter_form_html}
        <div class="contents-grid">
            {cards_html}
        </div>
    </div>
    '''
    return render_page("بانک مطالب آموزشی", page_html, active_nav='contents')


@app.route('/search')
def search():
    q = request.args.get('q', '').strip()
    return redirect(url_for('list_contents', q=q))


# ==================== MEDIA STREAMING & DOWNLOAD ====================

@app.route('/media/<int:content_id>')
def media_handler(content_id):
    conn = get_db()
    content = conn.execute("SELECT * FROM contents WHERE id=?", (content_id,)).fetchone()
    conn.close()

    if not content:
        return abort(404)

    is_download = request.args.get('download') == '1'
    is_logged_in = ('user_id' in session) or session.get('is_admin', False)

    # Guest download restriction -> 403 Forbidden
    if is_download and not is_logged_in:
        return abort(403)

    if not content['file_path'] or not os.path.exists(content['file_path']):
        return abort(404)

    file_path = content['file_path']
    file_size = os.path.getsize(file_path)
    filename = content['file_orig_name'] or os.path.basename(file_path)

    if is_download:
        return send_from_directory(
            os.path.dirname(file_path),
            os.path.basename(file_path),
            as_attachment=True,
            download_name=filename
        )

    # Inline Viewing / Video Range Requests
    range_header = request.headers.get('Range', None)
    mime_type = content['mime'] or mimetypes.guess_type(file_path)[0] or 'application/octet-stream'

    if range_header and content['content_type'] == 'video':
        # Parse range header
        byte_str = range_header.replace('bytes=', '')
        parts = byte_str.split('-')
        start = int(parts[0]) if parts[0] else 0
        end = int(parts[1]) if len(parts) > 1 and parts[1] else file_size - 1

        if start >= file_size or end >= file_size:
            return Response(status=416)

        length = end - start + 1
        with open(file_path, 'rb') as f:
            f.seek(start)
            data = f.read(length)

        resp = Response(data, 206, mimetype=mime_type, direct_passthrough=True)
        resp.headers.add('Content-Range', f'bytes {start}-{end}/{file_size}')
        resp.headers.add('Accept-Ranges', 'bytes')
        resp.headers.add('Content-Length', str(length))
        return resp

    return send_from_directory(
        os.path.dirname(file_path),
        os.path.basename(file_path),
        as_attachment=False,
        mimetype=mime_type
    )


# ==================== AUTHENTICATION ROUTES ====================

@app.route('/register', methods=['GET', 'POST'])
def register():
    if 'user_id' in session or session.get('is_admin'):
        return redirect('/')

    error = None
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()
        full_name = request.form.get('full_name', '').strip()

        if not username or not password or not full_name:
            error = "لطفاً تمامی فیلدها را پر کنید."
        else:
            conn = get_db()
            c = conn.cursor()
            c.execute("SELECT id FROM users WHERE username=?", (username,))
            if c.fetchone():
                error = "این نام کاربری قبلاً ثبت شده است."
                conn.close()
            else:
                pass_hash = generate_password_hash(password)
                now_str = get_persian_date()
                c.execute("INSERT INTO users (username, password_hash, full_name, created_at) VALUES (?, ?, ?, ?)",
                          (username, pass_hash, full_name, now_str))
                conn.commit()
                new_id = c.lastrowid
                conn.close()

                session['user_id'] = new_id
                session['username'] = username
                session['user_full_name'] = full_name
                return redirect('/')

    page_html = f'''
    <div class="container">
        <div class="auth-card">
            <h1 class="auth-title">ثبت‌نام دانش‌آموز</h1>
            {'<div class="alert alert-danger">'+error+'</div>' if error else ''}
            <form action="/register" method="POST">
                <div class="form-group">
                    <label class="form-label">نام و نام خانوادگی</label>
                    <input type="text" name="full_name" class="form-control" placeholder="مثال: علی محمدی" required>
                </div>
                <div class="form-group">
                    <label class="form-label">نام کاربری (کد ملی یا انگلیسی)</label>
                    <input type="text" name="username" class="form-control" placeholder="username" required>
                </div>
                <div class="form-group">
                    <label class="form-label">رمز عبور</label>
                    <input type="password" name="password" class="form-control" placeholder="••••••••" required>
                </div>
                <button type="submit" class="btn btn-primary btn-block">ثبت‌نام و ورود</button>
            </form>
            <div style="text-align:center; margin-top:20px; font-size:0.9rem;">
                قبلاً ثبت‌نام کرده‌اید؟ <a href="/login">ورود به حساب</a>
            </div>
        </div>
    </div>
    '''
    return render_page("ثبت‌نام دانش‌آموز", page_html)


@app.route('/login', methods=['GET', 'POST'])
def login():
    if 'user_id' in session or session.get('is_admin'):
        return redirect('/')

    error = None
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()

        conn = get_db()
        user = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        conn.close()

        if user and check_password_hash(user['password_hash'], password):
            session['user_id'] = user['id']
            session['username'] = user['username']
            session['user_full_name'] = user['full_name']
            return redirect('/')
        else:
            error = "نام کاربری یا رمز عبور اشتباه است."

    page_html = f'''
    <div class="container">
        <div class="auth-card">
            <h1 class="auth-title">ورود دانش‌آموزان</h1>
            {'<div class="alert alert-danger">'+error+'</div>' if error else ''}
            <form action="/login" method="POST">
                <div class="form-group">
                    <label class="form-label">نام کاربری</label>
                    <input type="text" name="username" class="form-control" placeholder="نام کاربری..." required>
                </div>
                <div class="form-group">
                    <label class="form-label">رمز عبور</label>
                    <input type="password" name="password" class="form-control" placeholder="••••••••" required>
                </div>
                <button type="submit" class="btn btn-primary btn-block">ورود به حساب</button>
            </form>
            <div style="text-align:center; margin-top:20px; font-size:0.9rem;">
                حساب کاربری ندارید؟ <a href="/register">ثبت‌نام کنید</a>
            </div>
        </div>
    </div>
    '''
    return render_page("ورود دانش‌آموزان", page_html)


@app.route('/logout')
def logout():
    session.clear()
    return redirect('/')


# ==================== ADMIN PANEL ROUTES ====================

@app.route(f"{ADMIN_PANEL_PATH}/login", methods=['GET', 'POST'])
def admin_login():
    if session.get('is_admin'):
        return redirect(ADMIN_PANEL_PATH)

    error = None
    if request.method == 'POST':
        password = request.form.get('password', '')

        conn = get_db()
        admin_hash = conn.execute("SELECT value FROM settings WHERE key='admin_password_hash'").fetchone()['value']
        conn.close()

        if check_password_hash(admin_hash, password):
            session['is_admin'] = True
            return redirect(ADMIN_PANEL_PATH)
        else:
            error = "رمز عبور مدیریت اشتباه است."

    page_html = f'''
    <div class="container">
        <div class="auth-card">
            <h1 class="auth-title">👑 ورود به پنل مدیریت</h1>
            {'<div class="alert alert-danger">'+error+'</div>' if error else ''}
            <form action="{ADMIN_PANEL_PATH}/login" method="POST">
                <div class="form-group">
                    <label class="form-label">رمز عبور مدیر</label>
                    <input type="password" name="password" class="form-control" placeholder="••••••••" required autofocus>
                </div>
                <button type="submit" class="btn btn-primary btn-block">ورود به پنل مدیریت</button>
            </form>
        </div>
    </div>
    '''
    return render_page("ورود مدیریت", page_html)


@app.route(ADMIN_PANEL_PATH)
@admin_required
def admin_dashboard():
    f_cnt, s_cnt, c_cnt, v_cnt = get_stats()

    conn = get_db()
    users_cnt = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    recent_contents = conn.execute('''
    SELECT c.*, s.name as subject_name
    FROM contents c
    JOIN subjects s ON c.subject_id = s.id
    ORDER BY c.id DESC LIMIT 5
    ''').fetchall()
    conn.close()

    admin_nav_html = f'''
    <div style="background:var(--card-bg); padding:20px 25px; border-radius:var(--card-radius); border:1px solid var(--border-color); margin-bottom:30px; display:flex; flex-wrap:wrap; gap:12px;">
        <a href="{ADMIN_PANEL_PATH}" class="btn btn-primary">داشبورد</a>
        <a href="{ADMIN_PANEL_PATH}/content/new" class="btn btn-secondary">➕ افزودن مطلب جدید</a>
        <a href="{ADMIN_PANEL_PATH}/content" class="btn btn-outline">مدیریت مطالب</a>
        <a href="{ADMIN_PANEL_PATH}/fields" class="btn btn-outline">مدیریت رشته‌ها</a>
        <a href="{ADMIN_PANEL_PATH}/subjects" class="btn btn-outline">مدیریت درس‌ها</a>
        <a href="{ADMIN_PANEL_PATH}/settings" class="btn btn-outline">تغییر رمز ادمین</a>
    </div>
    '''

    stats_html = f'''
    <div class="stats-container" style="margin-top:0;">
        <div class="stat-card">
            <div class="stat-number">{c_cnt}</div>
            <div class="stat-label">کل مطالب</div>
        </div>
        <div class="stat-card">
            <div class="stat-number">{users_cnt}</div>
            <div class="stat-label">دانش‌آموزان ثبت‌نامی</div>
        </div>
        <div class="stat-card">
            <div class="stat-number">{s_cnt}</div>
            <div class="stat-label">دروس تعریف‌شده</div>
        </div>
        <div class="stat-card">
            <div class="stat-number">{f_cnt}</div>
            <div class="stat-label">رشته‌ها</div>
        </div>
    </div>
    '''

    recent_table_rows = ''
    for item in recent_contents:
        bg_info = TYPE_BADGES.get(item['content_type'], {'label': 'مطلب', 'class': 'badge-note'})
        recent_table_rows += f'''
        <tr>
            <td>{item['id']}</td>
            <td><strong>{item['title']}</strong></td>
            <td>{item['subject_name']}</td>
            <td><span class="badge {bg_info['class']}">{bg_info['label']}</span></td>
            <td>{item['added_at']}</td>
            <td>
                <a href="/content/{item['id']}" target="_blank" class="btn btn-outline btn-sm">مشاهده</a>
                <a href="{ADMIN_PANEL_PATH}/content/delete/{item['id']}" class="btn btn-danger btn-sm btn-delete-confirm">حذف</a>
            </td>
        </tr>
        '''

    table_html = f'''
    <div class="admin-table-wrap">
        <div style="padding:20px; border-bottom:1px solid var(--border-color); font-weight:700; font-size:1.1rem;">
            آخرین مطالب منتشر شده
        </div>
        <table class="admin-table">
            <thead>
                <tr>
                    <th>ID</th>
                    <th>عنوان مطلب</th>
                    <th>درس</th>
                    <th>نوع</th>
                    <th>تاریخ ثبت</th>
                    <th>عملیات</th>
                </tr>
            </thead>
            <tbody>
                {recent_table_rows if recent_table_rows else '<tr><td colspan="6" style="text-align:center;">مطلبی موجود نیست.</td></tr>'}
            </tbody>
        </table>
    </div>
    '''

    page_html = f'''
    <div class="container" style="padding-top:40px; padding-bottom:50px;">
        <h1 style="font-size:1.8rem; font-weight:700; margin-bottom:20px;">داشبورد مدیریت کلاس دهم</h1>
        {admin_nav_html}
        {stats_html}
        {table_html}
    </div>
    '''
    return render_page("داشبورد مدیریت", page_html)


@app.route(f"{ADMIN_PANEL_PATH}/content/new", methods=['GET', 'POST'])
@admin_required
def admin_new_content():
    error = None
    if request.method == 'POST':
        subject_id = request.form.get('subject_id')
        content_type = request.form.get('content_type')
        title = request.form.get('title', '').strip()
        description = request.form.get('description', '').strip()
        source_type = request.form.get('source_type', 'file')

        if not subject_id or not content_type or not title:
            error = "لطفاً تمامی فیلدهای الزامی را پر کنید."
        else:
            now_str = get_persian_date()
            conn = get_db()
            c = conn.cursor()

            if source_type == 'file':
                file = request.files.get('file')
                if not file or not file.filename:
                    error = "لطفاً یک فایل انتخاب کنید."
                else:
                    filename = secure_filename(file.filename)
                    if not filename:
                        filename = f"upload_{datetime.now().timestamp()}"

                    save_dir = VIDEOS_FOLDER if content_type == 'video' else DOCS_FOLDER
                    file_path = os.path.join(save_dir, filename)
                    file.save(file_path)

                    mime = file.content_type or mimetypes.guess_type(file_path)[0] or 'application/octet-stream'

                    c.execute('''
                    INSERT INTO contents (subject_id, content_type, title, description, file_path, file_orig_name, mime, source, added_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'local', ?)
                    ''', (subject_id, content_type, title, description, file_path, file.filename, mime, now_str))
                    conn.commit()
                    conn.close()
                    return redirect(f"{ADMIN_PANEL_PATH}/content")

            elif source_type == 'url':
                url = request.form.get('url', '').strip()
                if not url:
                    error = "لطفاً لینک URL را وارد کنید."
                else:
                    c.execute('''
                    INSERT INTO contents (subject_id, content_type, title, description, url, source, added_at)
                    VALUES (?, ?, ?, ?, ?, 'url', ?)
                    ''', (subject_id, content_type, title, description, url, now_str))
                    content_id = c.lastrowid

                    c.execute("INSERT INTO download_jobs (content_id, status) VALUES (?, 'pending')", (content_id,))
                    conn.commit()
                    conn.close()

                    # Trigger async download
                    process_background_download(content_id, url, content_type)
                    return redirect(f"{ADMIN_PANEL_PATH}/content")

    conn = get_db()
    subjects = conn.execute("SELECT * FROM subjects ORDER BY sort_order").fetchall()
    conn.close()

    subject_options = ''
    for s in subjects:
        subject_options += f'<option value="{s["id"]}">{s["name"]}</option>'

    type_options = ''
    for k, v in TYPE_BADGES.items():
        type_options += f'<option value="{k}">{v["label"]}</option>'

    admin_nav_html = f'''
    <div style="background:var(--card-bg); padding:20px 25px; border-radius:var(--card-radius); border:1px solid var(--border-color); margin-bottom:30px; display:flex; flex-wrap:wrap; gap:12px;">
        <a href="{ADMIN_PANEL_PATH}" class="btn btn-outline">داشبورد</a>
        <a href="{ADMIN_PANEL_PATH}/content/new" class="btn btn-primary">➕ افزودن مطلب جدید</a>
        <a href="{ADMIN_PANEL_PATH}/content" class="btn btn-outline">مدیریت مطالب</a>
        <a href="{ADMIN_PANEL_PATH}/fields" class="btn btn-outline">مدیریت رشته‌ها</a>
        <a href="{ADMIN_PANEL_PATH}/subjects" class="btn btn-outline">مدیریت درس‌ها</a>
        <a href="{ADMIN_PANEL_PATH}/settings" class="btn btn-outline">تغییر رمز ادمین</a>
    </div>
    '''

    form_html = f'''
    <div style="background:var(--card-bg); padding:30px; border-radius:var(--card-radius); border:1px solid var(--border-color); max-width:800px; margin:0 auto;">
        <h2 style="font-size:1.4rem; font-weight:700; margin-bottom:20px; color:var(--primary-color);">افزودن محتوای آموزشی جدید</h2>
        {'<div class="alert alert-danger">'+error+'</div>' if error else ''}
        <form action="{ADMIN_PANEL_PATH}/content/new" method="POST" enctype="multipart/form-data">
            <div class="form-group">
                <label class="form-label">انتخاب درس *</label>
                <select name="subject_id" class="form-control" required>
                    {subject_options}
                </select>
            </div>
            <div class="form-group">
                <label class="form-label">نوع مطلب *</label>
                <select name="content_type" class="form-control" required>
                    {type_options}
                </select>
            </div>
            <div class="form-group">
                <label class="form-label">عنوان مطلب *</label>
                <input type="text" name="title" class="form-control" placeholder="مثال: ویدیو آموزشی فصل ۱ ریاضی دهم" required>
            </div>
            <div class="form-group">
                <label class="form-label">توضیحات تکمیلی</label>
                <textarea name="description" class="form-control" rows="3" placeholder="توضیحات خلاصه درباره محتوا..."></textarea>
            </div>
            <div class="form-group">
                <label class="form-label">روش منبع محتوا</label>
                <select name="source_type" id="source_type" class="form-control">
                    <option value="file">آپلود مستقیم فایل</option>
                    <option value="url">لینک URL (دانلود اتوماتیک در پس‌زمینه)</option>
                </select>
            </div>
            <div class="form-group" id="group_file_upload">
                <label class="form-label">انتخاب فایل (ویدیو، PDF و...)</label>
                <input type="file" name="file" class="form-control">
            </div>
            <div class="form-group" id="group_url_input" style="display:none;">
                <label class="form-label">لینک مستقیم فایل / ویدیو (YouTube/Aparat/Direct)</label>
                <input type="url" name="url" class="form-control" placeholder="https://...">
            </div>
            <button type="submit" class="btn btn-primary btn-block">انتشار مطلب</button>
        </form>
    </div>
    '''

    page_html = f'''
    <div class="container" style="padding-top:40px; padding-bottom:50px;">
        {admin_nav_html}
        {form_html}
    </div>
    '''
    return render_page("افزودن مطلب جدید", page_html)


@app.route(f"{ADMIN_PANEL_PATH}/content")
@admin_required
def admin_manage_contents():
    conn = get_db()
    contents = conn.execute('''
    SELECT c.*, s.name as subject_name, dj.status as job_status
    FROM contents c
    JOIN subjects s ON c.subject_id = s.id
    LEFT JOIN download_jobs dj ON c.id = dj.content_id
    ORDER BY c.id DESC
    ''').fetchall()
    conn.close()

    admin_nav_html = f'''
    <div style="background:var(--card-bg); padding:20px 25px; border-radius:var(--card-radius); border:1px solid var(--border-color); margin-bottom:30px; display:flex; flex-wrap:wrap; gap:12px;">
        <a href="{ADMIN_PANEL_PATH}" class="btn btn-outline">داشبورد</a>
        <a href="{ADMIN_PANEL_PATH}/content/new" class="btn btn-secondary">➕ افزودن مطلب جدید</a>
        <a href="{ADMIN_PANEL_PATH}/content" class="btn btn-primary">مدیریت مطالب</a>
        <a href="{ADMIN_PANEL_PATH}/fields" class="btn btn-outline">مدیریت رشته‌ها</a>
        <a href="{ADMIN_PANEL_PATH}/subjects" class="btn btn-outline">مدیریت درس‌ها</a>
        <a href="{ADMIN_PANEL_PATH}/settings" class="btn btn-outline">تغییر رمز ادمین</a>
    </div>
    '''

    rows_html = ''
    for item in contents:
        bg_info = TYPE_BADGES.get(item['content_type'], {'label': 'مطلب', 'class': 'badge-note'})
        source_badge = '<span style="color:#059669; font-weight:bold;">آپلود مستقیم</span>' if item['source'] == 'local' else f'<span style="color:#2563eb; font-weight:bold;">لینک ({item["job_status"] or "پایان"})</span>'
        rows_html += f'''
        <tr>
            <td>{item['id']}</td>
            <td><strong>{item['title']}</strong></td>
            <td>{item['subject_name']}</td>
            <td><span class="badge {bg_info['class']}">{bg_info['label']}</span></td>
            <td>{source_badge}</td>
            <td>
                <a href="/content/{item['id']}" target="_blank" class="btn btn-outline btn-sm">مشاهده</a>
                <a href="{ADMIN_PANEL_PATH}/content/delete/{item['id']}" class="btn btn-danger btn-sm btn-delete-confirm">حذف</a>
            </td>
        </tr>
        '''

    table_html = f'''
    <div class="admin-table-wrap">
        <table class="admin-table">
            <thead>
                <tr>
                    <th>ID</th>
                    <th>عنوان مطلب</th>
                    <th>درس</th>
                    <th>نوع</th>
                    <th>منبع</th>
                    <th>عملیات</th>
                </tr>
            </thead>
            <tbody>
                {rows_html if rows_html else '<tr><td colspan="6" style="text-align:center;">مطلبی یافت نشد.</td></tr>'}
            </tbody>
        </table>
    </div>
    '''

    page_html = f'''
    <div class="container" style="padding-top:40px; padding-bottom:50px;">
        <h1 style="font-size:1.8rem; font-weight:700; margin-bottom:20px;">مدیریت تمامی مطالب</h1>
        {admin_nav_html}
        {table_html}
    </div>
    '''
    return render_page("مدیریت مطالب", page_html)


@app.route(f"{ADMIN_PANEL_PATH}/content/delete/<int:content_id>")
@admin_required
def admin_delete_content(content_id):
    conn = get_db()
    c = conn.cursor()
    content = c.execute("SELECT * FROM contents WHERE id=?", (content_id,)).fetchone()
    if content:
        if content['file_path'] and os.path.exists(content['file_path']):
            try:
                os.remove(content['file_path'])
            except Exception:
                pass
        c.execute("DELETE FROM contents WHERE id=?", (content_id,))
        conn.commit()
    conn.close()
    return redirect(f"{ADMIN_PANEL_PATH}/content")


@app.route(f"{ADMIN_PANEL_PATH}/fields", methods=['GET', 'POST'])
@admin_required
def admin_fields():
    conn = get_db()
    c = conn.cursor()

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        icon = request.form.get('icon', '🎓').strip()
        color = request.form.get('color', '#4338ca').strip()
        if name:
            c.execute("INSERT INTO fields (name, icon, color) VALUES (?, ?, ?)", (name, icon, color))
            conn.commit()

    fields = c.execute("SELECT * FROM fields ORDER BY sort_order").fetchall()
    conn.close()

    admin_nav_html = f'''
    <div style="background:var(--card-bg); padding:20px 25px; border-radius:var(--card-radius); border:1px solid var(--border-color); margin-bottom:30px; display:flex; flex-wrap:wrap; gap:12px;">
        <a href="{ADMIN_PANEL_PATH}" class="btn btn-outline">داشبورد</a>
        <a href="{ADMIN_PANEL_PATH}/content/new" class="btn btn-secondary">➕ افزودن مطلب جدید</a>
        <a href="{ADMIN_PANEL_PATH}/content" class="btn btn-outline">مدیریت مطالب</a>
        <a href="{ADMIN_PANEL_PATH}/fields" class="btn btn-primary">مدیریت رشته‌ها</a>
        <a href="{ADMIN_PANEL_PATH}/subjects" class="btn btn-outline">مدیریت درس‌ها</a>
        <a href="{ADMIN_PANEL_PATH}/settings" class="btn btn-outline">تغییر رمز ادمین</a>
    </div>
    '''

    rows_html = ''
    for f in fields:
        rows_html += f'''
        <tr>
            <td>{f['id']}</td>
            <td>{f['icon']}</td>
            <td><strong>{f['name']}</strong></td>
            <td><span style="display:inline-block; width:20px; height:20px; border-radius:50%; background:{f['color']}; vertical-align:middle;"></span> {f['color']}</td>
            <td>
                <a href="{ADMIN_PANEL_PATH}/fields/delete/{f['id']}" class="btn btn-danger btn-sm btn-delete-confirm">حذف</a>
            </td>
        </tr>
        '''

    page_html = f'''
    <div class="container" style="padding-top:40px; padding-bottom:50px;">
        <h1 style="font-size:1.8rem; font-weight:700; margin-bottom:20px;">مدیریت رشته‌های تحصیلی</h1>
        {admin_nav_html}

        <div style="display:grid; grid-template-columns:1fr 2fr; gap:25px;">
            <div style="background:var(--card-bg); padding:25px; border-radius:var(--card-radius); border:1px solid var(--border-color); height:fit-content;">
                <h3 style="font-size:1.1rem; font-weight:700; margin-bottom:15px;">افزودن رشته جدید</h3>
                <form action="{ADMIN_PANEL_PATH}/fields" method="POST">
                    <div class="form-group">
                        <label class="form-label">نام رشته</label>
                        <input type="text" name="name" class="form-control" placeholder="عنوان رشته" required>
                    </div>
                    <div class="form-group">
                        <label class="form-label">ایموجی / آیکون</label>
                        <input type="text" name="icon" class="form-control" value="📚">
                    </div>
                    <div class="form-group">
                        <label class="form-label">رنگ کد شاخص</label>
                        <input type="color" name="color" class="form-control" value="#4338ca" style="height:45px;">
                    </div>
                    <button type="submit" class="btn btn-primary btn-block">ثبت رشته</button>
                </form>
            </div>

            <div class="admin-table-wrap">
                <table class="admin-table">
                    <thead>
                        <tr>
                            <th>ID</th>
                            <th>آیکون</th>
                            <th>نام رشته</th>
                            <th>رنگ</th>
                            <th>عملیات</th>
                        </tr>
                    </thead>
                    <tbody>
                        {rows_html}
                    </tbody>
                </table>
            </div>
        </div>
    </div>
    '''
    return render_page("مدیریت رشته‌ها", page_html)


@app.route(f"{ADMIN_PANEL_PATH}/fields/delete/<int:field_id>")
@admin_required
def admin_delete_field(field_id):
    conn = get_db()
    c = conn.cursor()
    c.execute("DELETE FROM fields WHERE id=?", (field_id,))
    conn.commit()
    conn.close()
    return redirect(f"{ADMIN_PANEL_PATH}/fields")


@app.route(f"{ADMIN_PANEL_PATH}/subjects", methods=['GET', 'POST'])
@admin_required
def admin_subjects():
    conn = get_db()
    c = conn.cursor()

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        field_ids = request.form.getlist('field_ids')
        is_common = 1 if request.form.get('is_common') == '1' else 0

        if name and field_ids:
            c.execute("INSERT INTO subjects (name) VALUES (?)", (name,))
            subject_id = c.lastrowid
            for fid in field_ids:
                c.execute("INSERT INTO subject_fields (subject_id, field_id, is_common) VALUES (?, ?, ?)",
                          (subject_id, int(fid), is_common))
            conn.commit()

    subjects = c.execute("SELECT * FROM subjects ORDER BY sort_order").fetchall()
    fields = c.execute("SELECT * FROM fields ORDER BY sort_order").fetchall()

    rows_html = ''
    for s in subjects:
        # Get assigned fields
        f_list = c.execute('''
        SELECT f.name, sf.is_common
        FROM fields f
        JOIN subject_fields sf ON f.id = sf.field_id
        WHERE sf.subject_id = ?
        ''', (s['id'],)).fetchall()

        field_names = "، ".join([f['name'] for f in f_list])
        is_comm = f_list[0]['is_common'] if f_list else 0
        comm_badge = '<span style="color:#2563eb; font-weight:bold;">مشترک همه</span>' if is_comm else '<span style="color:#d97706;">اختصاصی</span>'

        rows_html += f'''
        <tr>
            <td>{s['id']}</td>
            <td><strong>{s['name']}</strong></td>
            <td>{field_names}</td>
            <td>{comm_badge}</td>
            <td>
                <a href="{ADMIN_PANEL_PATH}/subjects/delete/{s['id']}" class="btn btn-danger btn-sm btn-delete-confirm">حذف</a>
            </td>
        </tr>
        '''

    conn.close()

    admin_nav_html = f'''
    <div style="background:var(--card-bg); padding:20px 25px; border-radius:var(--card-radius); border:1px solid var(--border-color); margin-bottom:30px; display:flex; flex-wrap:wrap; gap:12px;">
        <a href="{ADMIN_PANEL_PATH}" class="btn btn-outline">داشبورد</a>
        <a href="{ADMIN_PANEL_PATH}/content/new" class="btn btn-secondary">➕ افزودن مطلب جدید</a>
        <a href="{ADMIN_PANEL_PATH}/content" class="btn btn-outline">مدیریت مطالب</a>
        <a href="{ADMIN_PANEL_PATH}/fields" class="btn btn-outline">مدیریت رشته‌ها</a>
        <a href="{ADMIN_PANEL_PATH}/subjects" class="btn btn-primary">مدیریت درس‌ها</a>
        <a href="{ADMIN_PANEL_PATH}/settings" class="btn btn-outline">تغییر رمز ادمین</a>
    </div>
    '''

    fields_checkboxes = ''
    for f in fields:
        fields_checkboxes += f'''
        <label style="display:block; margin-bottom:5px; font-size:0.9rem;">
            <input type="checkbox" name="field_ids" value="{f['id']}" checked> {f['name']}
        </label>
        '''

    page_html = f'''
    <div class="container" style="padding-top:40px; padding-bottom:50px;">
        <h1 style="font-size:1.8rem; font-weight:700; margin-bottom:20px;">مدیریت درس‌های پایه دهم</h1>
        {admin_nav_html}

        <div style="display:grid; grid-template-columns:1fr 2fr; gap:25px;">
            <div style="background:var(--card-bg); padding:25px; border-radius:var(--card-radius); border:1px solid var(--border-color); height:fit-content;">
                <h3 style="font-size:1.1rem; font-weight:700; margin-bottom:15px;">افزودن درس جدید</h3>
                <form action="{ADMIN_PANEL_PATH}/subjects" method="POST">
                    <div class="form-group">
                        <label class="form-label">نام درس</label>
                        <input type="text" name="name" class="form-control" placeholder="مثال: هندسه (۱)" required>
                    </div>
                    <div class="form-group">
                        <label class="form-label">رشته‌های مرتبط</label>
                        {fields_checkboxes}
                    </div>
                    <div class="form-group">
                        <label style="display:flex; align-items:center; gap:8px; cursor:pointer;">
                            <input type="checkbox" name="is_common" value="1">
                            <span>درس مشترک تمامی رشته‌ها باشد</span>
                        </label>
                    </div>
                    <button type="submit" class="btn btn-primary btn-block">ثبت درس جدید</button>
                </form>
            </div>

            <div class="admin-table-wrap">
                <table class="admin-table">
                    <thead>
                        <tr>
                            <th>ID</th>
                            <th>نام درس</th>
                            <th>رشته‌ها</th>
                            <th>وضعیت</th>
                            <th>عملیات</th>
                        </tr>
                    </thead>
                    <tbody>
                        {rows_html}
                    </tbody>
                </table>
            </div>
        </div>
    </div>
    '''
    return render_page("مدیریت درس‌ها", page_html)


@app.route(f"{ADMIN_PANEL_PATH}/subjects/delete/<int:subject_id>")
@admin_required
def admin_delete_subject(subject_id):
    conn = get_db()
    c = conn.cursor()
    c.execute("DELETE FROM subjects WHERE id=?", (subject_id,))
    conn.commit()
    conn.close()
    return redirect(f"{ADMIN_PANEL_PATH}/subjects")


@app.route(f"{ADMIN_PANEL_PATH}/settings", methods=['GET', 'POST'])
@admin_required
def admin_settings():
    msg = None
    if request.method == 'POST':
        new_pass = request.form.get('new_password', '').strip()
        if new_pass:
            new_hash = generate_password_hash(new_pass)
            conn = get_db()
            conn.execute("UPDATE settings SET value=? WHERE key='admin_password_hash'", (new_hash,))
            conn.commit()
            conn.close()
            msg = "رمز عبور مدیریت با موفقیت تغییر یافت."

    admin_nav_html = f'''
    <div style="background:var(--card-bg); padding:20px 25px; border-radius:var(--card-radius); border:1px solid var(--border-color); margin-bottom:30px; display:flex; flex-wrap:wrap; gap:12px;">
        <a href="{ADMIN_PANEL_PATH}" class="btn btn-outline">داشبورد</a>
        <a href="{ADMIN_PANEL_PATH}/content/new" class="btn btn-secondary">➕ افزودن مطلب جدید</a>
        <a href="{ADMIN_PANEL_PATH}/content" class="btn btn-outline">مدیریت مطالب</a>
        <a href="{ADMIN_PANEL_PATH}/fields" class="btn btn-outline">مدیریت رشته‌ها</a>
        <a href="{ADMIN_PANEL_PATH}/subjects" class="btn btn-outline">مدیریت درس‌ها</a>
        <a href="{ADMIN_PANEL_PATH}/settings" class="btn btn-primary">تغییر رمز ادمین</a>
    </div>
    '''

    page_html = f'''
    <div class="container" style="padding-top:40px; padding-bottom:50px;">
        <h1 style="font-size:1.8rem; font-weight:700; margin-bottom:20px;">تنظیمات مدیریت</h1>
        {admin_nav_html}

        <div style="background:var(--card-bg); padding:30px; border-radius:var(--card-radius); border:1px solid var(--border-color); max-width:500px; margin:0 auto;">
            <h3 style="font-size:1.2rem; font-weight:700; margin-bottom:20px;">تغییر رمز عبور ادمین</h3>
            {'<div class="alert alert-success">'+msg+'</div>' if msg else ''}
            <form action="{ADMIN_PANEL_PATH}/settings" method="POST">
                <div class="form-group">
                    <label class="form-label">رمز عبور جدید</label>
                    <input type="password" name="new_password" class="form-control" placeholder="••••••••" required>
                </div>
                <button type="submit" class="btn btn-primary btn-block">تغییر رمز عبور</button>
            </form>
        </div>
    </div>
    '''
    return render_page("تنظیمات مدیریت", page_html)


@app.route(f"{ADMIN_PANEL_PATH}/logout")
def admin_logout():
    session.pop('is_admin', None)
    return redirect('/')


# ==================== ERROR HANDLERS ====================

@app.errorhandler(404)
def page_not_found(e):
    error_html = '''
    <div class="container" style="padding:80px 20px; text-align:center;">
        <div style="font-size:5rem; line-weight:1; margin-bottom:20px;">🔍 404</div>
        <h1 style="font-size:2rem; font-weight:700; color:var(--primary-color); margin-bottom:15px;">صفحه مورد نظر پیدا نشد!</h1>
        <p style="color:var(--text-muted); max-width:500px; margin:0 auto 30px auto;">
            متأسفانه صفحه‌ای که به دنبال آن بودید وجود ندارد یا منتقل شده است.
        </p>
        <a href="/" class="btn btn-primary">بازگشت به صفحه اصلی</a>
    </div>
    '''
    return render_page("404 - صفحه پیدا نشد", error_html), 404


@app.errorhandler(403)
def forbidden_error(e):
    error_html = '''
    <div class="container" style="padding:80px 20px; text-align:center;">
        <div style="font-size:5rem; line-weight:1; margin-bottom:20px;">🔒 403</div>
        <h1 style="font-size:2rem; font-weight:700; color:#e11d48; margin-bottom:15px;">دسترسی غیرمجاز</h1>
        <p style="color:var(--text-muted); max-width:500px; margin:0 auto 30px auto;">
            برای دانلود این فایل ابتدا باید در سایت ثبت‌نام کرده و وارد حساب کاربری خود شوید.
        </p>
        <a href="/login" class="btn btn-primary">ورود به حساب کاربری</a>
    </div>
    '''
    return render_page("403 - دسترسی محدود", error_html), 403


# ==================== MAIN APPLICATION ENTRY ====================

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=False)
