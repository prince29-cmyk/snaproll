"""
server.py - the SnapRoll website.

Start it with:   python server.py
Then open:       http://localhost:8502

The pages themselves are in the web/ folder (HTML, CSS and JavaScript). They run
in the browser and ask this server for data through small JSON requests under
/api/... This file checks who is signed in and what they may do, then uses the
same modules as before: database.py (saving), auth.py (signing in),
face_engine.py (faces), emailer.py (alerts) and demo_data.py (demo mode).

Privacy: class photos are only kept in memory while a teacher reviews a scan.
Only face embeddings (numbers) are ever saved, never photos.
"""

import base64
import hashlib
import io
import json
import math
import os
import hmac
import secrets
import socket
import sys
import sqlite3
import tempfile
import threading
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

import cv2
import numpy as np
import pandas as pd
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

import auth
import database as db
import demo_data
import emailer

ROOT = Path(__file__).parent
WEB = ROOT / "web"
BACKUP_FOLDER = ROOT / "backups"

HOST = "127.0.0.1"                  # only this laptop can open it
# python server.py --lan : phones on the same Wi-Fi may open ONLY the QR
# check-in page. Every other page still works only on this laptop.
LAN = "--lan" in sys.argv or os.environ.get("SNAPROLL_LAN") == "1"
PORT = int(os.environ.get("SNAPROLL_PORT", 8502))
LOW_ATTENDANCE = 75                 # percent
MAX_PHOTOS = 3                      # class photos per scan
MAX_PHOTO_BYTES = 15 * 1024 * 1024  # 15 MB per photo
MAX_BACKUP_BYTES = 200 * 1024 * 1024
MATCH_DEFAULT = 0.40
SESSION_COOKIE = "snaproll"
SESSION_IDLE = 8 * 60 * 60          # signed out after 8 hours without a click
AUTO_BACKUP_KEEP = 7                # daily automatic backups kept (the newest ones)
EMAIL_ACTION = "Emailed attendance alert"
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

# Tests can point the server at other database files.
if os.environ.get("SNAPROLL_DB"):
    db.DB_PATH = Path(os.environ["SNAPROLL_DB"])
if os.environ.get("SNAPROLL_DEMO_DB"):
    demo_data.DEMO_PATH = Path(os.environ["SNAPROLL_DEMO_DB"])
if os.environ.get("SNAPROLL_BACKUPS"):
    BACKUP_FOLDER = Path(os.environ["SNAPROLL_BACKUPS"])


# ================================================================ Face engine
# Importing face_engine and loading its models takes 10+ seconds, so it starts
# in the background as soon as the server starts. Pages open straight away.

_engine = {"module": None, "ready": False, "error": None}
_engine_lock = threading.Lock()     # load once
FACE_LOCK = threading.Lock()        # one scan at a time keeps memory use low


def _load_engine():
    with _engine_lock:
        if _engine["module"] is None:
            import face_engine
            _engine["module"] = face_engine
    return _engine["module"]


def _warm_up():
    """Load every model once with a blank picture, so the first real scan is fast."""
    try:
        engine = _load_engine()
        blank = np.zeros((160, 160, 3), dtype=np.uint8)
        engine._retinaface()
        engine.DeepFace.represent(blank, model_name=engine.MODEL_NAME, detector_backend="skip")
        engine.modeling.build_model(task="spoofing", model_name="Fasnet")
    except Exception as error:      # the server still works; the first scan is slower
        _engine["error"] = str(error)
    _engine["ready"] = True


def get_engine():
    return _load_engine()


# ================================================================== Sessions
# A random token in an HttpOnly cookie points to the visit's data, which stays
# on the server (never in the browser). Who is signed in is also saved in
# sessions.db, so restarting the server does not sign everybody out. Only a
# hash of each token is saved, and only these keys (never scans or photos):
SAVED_KEYS = ("teacher", "student", "demo", "pin_for")

SESSIONS = {}
_sessions_lock = threading.Lock()


def _store():
    path = db.DB_PATH.with_name("sessions.db")
    conn = sqlite3.connect(path, timeout=10)
    conn.execute("CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, "
                 "data TEXT NOT NULL, seen REAL NOT NULL)")
    return conn


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _load_saved(token, now):
    """The saved sign-in for this token, or None."""
    try:
        conn = _store()
        try:
            with conn:
                conn.execute("DELETE FROM sessions WHERE seen < ?", (now - SESSION_IDLE,))
                row = conn.execute("SELECT data FROM sessions WHERE token_hash = ?",
                                   (_hash(token),)).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return None
    if not row:
        return None
    data = json.loads(row[0])
    return {k: v for k, v in data.items() if k in SAVED_KEYS}


def _save_session(token, session, forget=None):
    """Save who is signed in (at most every 5 minutes if nothing changed)."""
    data = json.dumps({k: session[k] for k in SAVED_KEYS if k in session}, sort_keys=True)
    now = time.time()
    if (forget is None and session.get("_saved") == data
            and now - session.get("_saved_at", 0) < 300):
        return
    try:
        conn = _store()
        try:
            with conn:
                if forget:
                    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash(forget),))
                if data == "{}":
                    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash(token),))
                else:
                    conn.execute("INSERT OR REPLACE INTO sessions VALUES (?, ?, ?)",
                                 (_hash(token), data, now))
        finally:
            conn.close()
        session["_saved"], session["_saved_at"] = data, now
    except sqlite3.Error:
        pass                         # the visit still works; it just is not saved


class SignedOut(Exception):
    """The visit is not signed in (any more). The page goes back to the front page."""


class NotAllowed(Exception):
    """Signed in, but not allowed to do this."""


def _find_session(request):
    token = request.cookies.get(SESSION_COOKIE)
    now = time.time()
    with _sessions_lock:
        for old in [t for t, s in SESSIONS.items() if now - s.get("_seen", 0) > SESSION_IDLE]:
            del SESSIONS[old]
        if token in SESSIONS:
            SESSIONS[token]["_seen"] = now
            return token, SESSIONS[token]
        saved = _load_saved(token, now) if token else None
        if saved:
            SESSIONS[token] = {**saved, "_seen": now}
            return token, SESSIONS[token]
        token = secrets.token_urlsafe(32)
        SESSIONS[token] = {"_seen": now, "_new": True}
        return token, SESSIONS[token]


def _start_fresh(session, **values):
    """
    Sign in: forget everything from before and use a NEW token, so a token that
    existed before signing in can never be used to act as the signed-in user.
    """
    session.clear()
    session.update(values, _seen=time.time(), _rotate=True)


class Visit:
    """What an API function gets: the visit's session and some helpers."""

    def __init__(self, session):
        self.session = session

    # ---- who
    @property
    def teacher(self):
        if "teacher" not in self.session:
            raise SignedOut("Please sign in as a teacher.")
        return self.session["teacher"]

    @property
    def student(self):
        if "student" not in self.session:
            raise SignedOut("Please sign in as a student.")
        return self.session["student"]

    @property
    def demo(self):
        return bool(self.session.get("demo"))

    # ---- teacher rights
    def pairs(self):
        return db.allowed_pairs(self.teacher)

    def sections(self):
        return sorted({section for section, _ in self.pairs()})

    def subjects(self, section):
        return [subject for s, subject in self.pairs() if s == section]

    def full(self):
        return db.has_full_access(self.teacher)

    def advisor_sections(self):
        return db.advisor_sections(self.teacher)

    def need_section(self, section):
        if section not in self.sections():
            raise NotAllowed("You do not have this section.")
        return section

    def need_class(self, section, subject):
        if (section, subject) not in set(self.pairs()):
            raise NotAllowed("You do not have this class.")
        return section, subject

    def need_advisor(self, section=None):
        sections = self.advisor_sections()
        if not sections or (section is not None and section not in sections):
            raise NotAllowed("Only the class advisor of this section can do this.")
        return sections

    def need_full(self):
        if not self.full():
            raise NotAllowed("Only teachers with full access can do this.")

    def only_mine(self, records):
        """Keep only the attendance records of this teacher's sections + subjects."""
        pairs = set(self.pairs())
        if records.empty:
            return records
        keep = [(s, subject) in pairs
                for s, subject in zip(records["section"], records["subject"])]
        return records[keep]

    def name(self):
        teacher = db.get_allowed_teacher(self.teacher)
        return teacher["full_name"] or teacher["staff_id"]


def _still_allowed(session):
    """Checked on every request: removed teachers and students are signed out at once."""
    if "teacher" in session and not db.get_allowed_teacher(session["teacher"]):
        _start_fresh(session)
        raise SignedOut("You were signed out because you are not on the allowed "
                        "teachers list.")
    if "student" in session and not db.get_student_account(session["student"]):
        _start_fresh(session)
        raise SignedOut("You were signed out because your login was removed. "
                        "Please create a new account.")


# ============================================================ JSON plumbing

def _default(value):
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return None if math.isnan(value) else float(value)
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"Cannot send {type(value).__name__}")


class JSON(JSONResponse):
    def render(self, content):
        return json.dumps(content, default=_default, ensure_ascii=False).encode("utf-8")


def rows(table):
    """A pandas table as a list of dicts (NaN becomes null)."""
    return json.loads(table.to_json(orient="records", force_ascii=False))


def pct(value):
    return None if value is None or (isinstance(value, float) and math.isnan(value)) \
        else round(float(value), 1)


def api(role=None, upload=False):
    """
    Turn a function(visit, data) into a web endpoint.
      role   : None (anyone), "teacher" or "student"
      upload : the request is a form with files (photos, backups)
    ValueError becomes a friendly error message for the page.
    """
    def wrap(function):
        async def endpoint(request):
            # A page from another website cannot add this header without our
            # permission, so this blocks cross-site requests (CSRF).
            if request.method == "POST" and request.headers.get("x-snaproll") != "1":
                return JSON({"error": "Bad request."}, status_code=400)
            token, session = _find_session(request)
            try:
                data = await _read(request, upload)
            except ValueError as error:
                return JSON({"error": str(error)}, status_code=400)

            def run():
                path = demo_data.DEMO_PATH if session.get("demo") else db.DB_PATH
                with db.using(path):
                    _still_allowed(session)
                    visit = Visit(session)
                    if role == "teacher":
                        visit.teacher
                    elif role == "student":
                        visit.student
                    return function(visit, data)

            try:
                result = await run_in_threadpool(run)
                response = result if isinstance(result, Response) else JSON(
                    result if result is not None else {"ok": True})
            except ValueError as error:
                response = JSON({"error": str(error)}, status_code=400)
            except SignedOut as error:
                response = JSON({"error": str(error), "signed_out": True}, status_code=401)
            except NotAllowed as error:
                response = JSON({"error": str(error)}, status_code=403)
            return _with_cookie(response, token, session)
        return endpoint
    return wrap


async def _read(request, upload):
    if request.method != "POST":
        return dict(request.query_params)
    if not upload:
        body = await request.body()
        if not body:
            return {}
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            raise ValueError("Bad request.") from None
        if not isinstance(data, dict):
            raise ValueError("Bad request.")
        return data
    try:
        form = await request.form(max_files=20, max_fields=50)
    except Exception:
        raise ValueError("The upload could not be read. Please try again.") from None
    data, files = {}, []
    for key, value in form.multi_items():
        if hasattr(value, "read"):
            content = await value.read()
            files.append((key, value.filename or "photo", content))
        else:
            data[key] = value
    data["_files"] = files
    return data


def _with_cookie(response, token, session):
    old_token = None
    if session.pop("_rotate", False):
        with _sessions_lock:
            SESSIONS.pop(token, None)
            old_token, token = token, secrets.token_urlsafe(32)
            SESSIONS[token] = session
        session["_new"] = True
    _save_session(token, session, forget=old_token)
    if session.pop("_new", False):
        response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="strict",
                            max_age=SESSION_IDLE, path="/")
    return response


# ============================================================ Small helpers

def text(data, key, limit=200):
    value = data.get(key, "")
    if not isinstance(value, str):
        raise ValueError("Bad request.")
    return value.strip()[:limit]


def flag(data, key, default=False):
    value = data.get(key, default)
    if isinstance(value, str):
        return value.lower() in ("1", "true", "yes", "on")
    return bool(value)


def number(data, key, default, low, high):
    try:
        value = float(data.get(key, default))
    except (TypeError, ValueError):
        raise ValueError("Bad request.") from None
    return min(high, max(low, value))


def a_date(value, not_future=True):
    try:
        day = date.fromisoformat(str(value))
    except ValueError:
        raise ValueError("Please choose a valid date.") from None
    if not_future and day > date.today():
        raise ValueError("The date cannot be in the future.")
    return day


def a_list(data, key):
    value = data.get(key, [])
    if isinstance(value, str):          # sent inside a form as JSON
        try:
            value = json.loads(value or "[]")
        except json.JSONDecodeError:
            raise ValueError("Bad request.") from None
    if not isinstance(value, list):
        raise ValueError("Bad request.")
    return value


def photos_in(data, field="photos", most=MAX_PHOTOS):
    files = [(name, content) for key, name, content in data.get("_files", []) if key == field]
    if len(files) > most:
        raise ValueError(f"Please send at most {most} photo(s).")
    for name, content in files:
        if len(content) > MAX_PHOTO_BYTES:
            raise ValueError(f"{name} is bigger than 15 MB.")
    return files


def open_photo(name, content):
    try:
        return get_engine().load_image(io.BytesIO(content))
    except (OSError, ValueError):
        raise ValueError(f"Could not open {name}. Please use a JPG or PNG photo.") from None


def picture_url(image_bgr, longest=1400, quality=82):
    """A photo as a data: URL for the page. Only sent to the browser, never saved."""
    scale = min(1.0, longest / max(image_bgr.shape[:2]))
    if scale < 1:
        image_bgr = cv2.resize(image_bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    ok, encoded = cv2.imencode(".jpg", image_bgr, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return "data:image/jpeg;base64," + base64.b64encode(encoded.tobytes()).decode()


def face_thumbnail(image, box):
    x, y, w, h = box
    half = int(0.75 * max(w, h))
    cx, cy = x + w // 2, y + h // 2
    crop = image[max(0, cy - half):cy + half, max(0, cx - half):cx + half]
    return picture_url(cv2.resize(crop, (120, 120)))


def attendance_advice(present, classes):
    """`present` includes OD. Same wording as before."""
    if classes == 0:
        return "No classes yet"
    spare = 100 * present - LOW_ATTENDANCE * classes
    if spare < 0:
        need = -(spare // (100 - LOW_ATTENDANCE))
        return f"Must attend the next {need}"
    return f"Can miss {spare // LOW_ATTENDANCE}"


def percent_by(records, column):
    attended = (records["status"] != "Absent").groupby(records[column]).mean() * 100
    return [{"label": str(k), "value": round(float(v), 1)} for k, v in attended.items()]


TREND_DAYS = 14          # "recent" = the last 2 weeks of classes
TREND_DROP = 20          # warn when attendance fell by this many points or more
                         # (smaller drops are usually just normal ups and downs)
TREND_MIN_CLASSES = 4    # ...and the student had at least this many classes in each part


def falling_students(records):
    """
    Students whose attendance in the last 2 weeks is much lower than before.
    Spots a problem early, often before the student is below 75%.
    """
    if records.empty:
        return []
    dates = pd.to_datetime(records["date"])
    cut = dates.max() - pd.Timedelta(days=TREND_DAYS)
    attended = records["status"].isin(["Present", "OD"])
    table = pd.DataFrame({"roll": records["roll"], "name": records["name"],
                          "recent": dates > cut, "attended": attended})
    out = []
    for (roll, name), group in table.groupby(["roll", "name"]):
        recent, before = group[group["recent"]], group[~group["recent"]]
        if len(recent) < TREND_MIN_CLASSES or len(before) < TREND_MIN_CLASSES:
            continue
        now_pct = 100.0 * recent["attended"].mean()
        old_pct = 100.0 * before["attended"].mean()
        if old_pct - now_pct >= TREND_DROP:
            out.append({"roll": roll, "name": name, "before": round(float(old_pct), 1),
                        "recent": round(float(now_pct), 1), "drop": round(float(old_pct - now_pct), 1),
                        "overall": round(100.0 * float(group["attended"].mean()), 1)})
    return sorted(out, key=lambda row: -row["drop"])


def no_classes_message():
    return ("You have no classes yet. Ask the admin to give you some in PowerShell: "
            "python teachers_list.py assign YOUR_ID \"SECTION\" SUBJECT")


# ================================================================ Public API

@api()
def who_am_i(visit, data):
    s = visit.session
    info = {"engine_ready": _engine["ready"], "demo": visit.demo,
            "has_teachers": db.has_allowed_teachers(), "low": LOW_ATTENDANCE,
            "max_photos": MAX_PHOTOS, "match_default": MATCH_DEFAULT}
    if "teacher" in s:
        teacher = db.get_allowed_teacher(s["teacher"])
        full, advisor = visit.full(), bool(visit.advisor_sections())
        pages = ["home", "take", "register", "dashboard", "report", "edit"]
        pages += ["od"] if advisor else []
        pages += ["timetable"]
        pages += ["manage"] if advisor else []
        pages += ["history", "accuracy"]
        pages += ["backup"] if full else []
        pages += ["account"]
        info.update(role="teacher", id=teacher["staff_id"],
                    name=teacher["full_name"] or teacher["staff_id"], pages=pages,
                    full=full, has_classes=bool(visit.pairs()))
    elif "student" in s:
        student = db.get_student_account(s["student"])
        info.update(role="student", id=student["roll"], name=student["name"],
                    section=student["section"], department=student["department"],
                    year=student["year"], pages=["mine", "skip", "odreq", "upcoming", "saccount"])
    elif "pin_for" in s:
        teacher = db.get_allowed_teacher(s["pin_for"])
        if teacher:
            info.update(role="pin", id=teacher["staff_id"],
                        name=teacher["full_name"] or teacher["staff_id"],
                        has_pin=auth.teacher_has_pin(teacher["staff_id"]),
                        pin_rule=auth.PIN_RULE, pin_length=auth.PIN_LENGTH)
    if "role" not in info:
        info["role"] = None
        info["password_rule"] = auth.PASSWORD_RULE
    return info


@api()
def teacher_sign_in(visit, data):
    staff_id = auth.teacher_login(text(data, "email"), text(data, "teacher_id"))
    _start_fresh(visit.session, pin_for=staff_id)


@api()
def teacher_pin(visit, data):
    staff_id = visit.session.get("pin_for")
    if not staff_id or not db.get_allowed_teacher(staff_id):
        _start_fresh(visit.session)
        raise SignedOut("Please sign in again.")
    pin = text(data, "pin", 20)
    if auth.teacher_has_pin(staff_id):
        auth.check_teacher_pin(staff_id, pin)
    else:
        if pin != text(data, "repeat", 20):
            raise ValueError("The two PINs are different.")
        auth.set_teacher_pin(staff_id, pin)
        db.add_history(staff_id, "Created PIN")
    _start_fresh(visit.session, teacher=staff_id)


@api()
def cancel_pin(visit, data):
    visit.session.pop("pin_for", None)


@api()
def student_sign_in(visit, data):
    roll = auth.student_login(text(data, "roll"), data.get("password", ""))
    _start_fresh(visit.session, student=roll)


@api()
def student_sign_up(visit, data):
    if data.get("password") != data.get("repeat"):
        raise ValueError("The two passwords are different.")
    try:
        year = int(data.get("year") or 0)
    except (TypeError, ValueError):
        year = 0
    roll = auth.create_student_account(text(data, "roll"), text(data, "name"),
                                       text(data, "email"), text(data, "department", 60),
                                       year, data.get("password") or "")
    _start_fresh(visit.session, student=roll)


@api()
def start_demo(visit, data):
    role = text(data, "role")
    if role not in ("teacher", "student"):
        raise ValueError("Bad request.")
    if not demo_data.is_fresh():
        demo_data.build()
    if role == "teacher":
        _start_fresh(visit.session, demo=True, teacher=demo_data.DEMO_TEACHER)
    else:
        _start_fresh(visit.session, demo=True, student=demo_data.DEMO_STUDENTS[0])


@api()
def reset_demo(visit, data):
    if not visit.demo:
        raise NotAllowed("Only in demo mode.")
    demo_data.build()


@api()
def sign_out(visit, data):
    _start_fresh(visit.session)


# =============================================================== Teacher API

@api("teacher")
def my_classes(visit, data):
    """Everything the menus of a teacher need, plus the class on now."""
    pairs = visit.pairs()
    sections = visit.sections()
    now = datetime.now()
    soon = f"{now + timedelta(minutes=10):%H:%M}"
    lesson_now = None
    timetable = db.get_timetable()
    for lesson in timetable[timetable["day"] == now.weekday()].itertuples():
        if (lesson.section, lesson.subject) in set(pairs) and \
                lesson.start_time <= soon and f"{now:%H:%M}" < lesson.end_time:
            lesson_now = {"section": lesson.section, "subject": lesson.subject,
                          "start": lesson.start_time, "end": lesson.end_time,
                          "room": lesson.room}
            break
    return {"sections": sections,
            "subjects": {s: visit.subjects(s) for s in sections},
            "advisor": visit.advisor_sections(), "full": visit.full(),
            "now": lesson_now, "message": None if pairs else no_classes_message()}


@api("teacher")
def home(visit, data):
    today = date.today().isoformat()
    records = visit.only_mine(db.get_attendance())
    todays = records[records["date"] == today] if len(records) else records
    classes = []
    if len(todays):
        for (section, subject), group in todays.groupby(["section", "subject"]):
            classes.append({"section": section, "subject": subject,
                            "present": int((group["status"] == "Present").sum()),
                            "od": int((group["status"] == "OD").sum()),
                            "absent": int((group["status"] == "Absent").sum())})
    return {
        "students": len(db.get_students(visit.sections())) if visit.pairs() else 0,
        "classes": len(visit.pairs()),
        "classes_today": len(classes),
        "attendance_today": pct((todays["status"] != "Absent").mean() * 100)
        if len(todays) else None,
        "today": classes,
        "od_requests": len(db.get_od_requests(sections=visit.advisor_sections(), status="Pending"))
        if visit.advisor_sections() else 0,
        "message": None if visit.pairs() else no_classes_message(),
    }


@api("teacher")
def class_list(visit, data):
    """The students of a section, plus the OD of a date, for the review table."""
    section = visit.need_section(text(data, "section"))
    day = text(data, "date") or date.today().isoformat()
    on_duty = db.get_on_duty_events(a_date(day).isoformat())
    subject = text(data, "subject")
    return {"students": [{"roll": s["roll"], "name": s["name"],
                          "od": on_duty.get(s["roll"], "")}
                         for s in db.get_students([section])],
            "exists": bool(subject) and db.attendance_exists(section, subject, day)}


@api("teacher", upload=True)
def scan(visit, data):
    section = visit.need_section(text(data, "section"))
    files = photos_in(data)
    if not files:
        raise ValueError("Please add at least one class photo.")
    students = db.get_students([section])
    if not students:
        raise ValueError(f"No students in {section} yet. Register them first.")
    threshold = number(data, "threshold", MATCH_DEFAULT, 0.20, 0.60)
    anti_spoofing, thorough = flag(data, "anti_spoofing", True), flag(data, "thorough", True)
    images = [open_photo(name, content) for name, content in files]

    engine = get_engine()
    started = time.time()
    results, pictures, number_ = [], [], 0
    with FACE_LOCK:
        for index, image in enumerate(images):
            found = engine.recognise(image, students, threshold, anti_spoofing, thorough)
            for result in found:
                result["photo"] = index
                if result["status"] == "unknown":
                    number_ += 1
                    result["number"] = number_
                    result["crop"] = face_thumbnail(image, result["box"])
            pictures.append(picture_url(engine.draw_results(image, found)))
            results += found
    seconds = time.time() - started

    best = {}
    for result in results:
        if result["status"] == "recognised":
            roll = result["student"]["roll"]
            if roll not in best or result["distance"] < best[roll]["distance"]:
                best[roll] = result
    spoofs = [r for r in results if r["status"] == "spoof"]
    scan_id = secrets.token_hex(8)
    # Kept in memory only for saving and learning; replaced by the next scan.
    visit.session["scan"] = {"id": scan_id, "section": section, "results": results,
                             "best": best}
    return {
        "id": scan_id, "seconds": round(seconds, 1), "pictures": pictures,
        "faces": len(results), "photos": len(images),
        "recognised": {roll: round(float(r["distance"]), 3) for roll, r in best.items()},
        "twice": sum(r["status"] == "recognised" for r in results) - len(best),
        "unknown": [{"number": r["number"], "photo": r["photo"] + 1, "crop": r["crop"]}
                    for r in results if r["status"] == "unknown"],
        "spoofs": [({"roll": r["student"]["roll"], "name": r["student"]["name"]}
                    if r["student"] else None) for r in spoofs],
        "too_small": sum(r["liveness"] == "too small" for r in results),
        "dark": sum(bool(r["dark"]) for r in results),
    }


def _learn(students, best, assigned, status):
    """Teach SnapRoll the looks the teacher confirmed (same rules as before)."""
    engine = get_engine()
    by_roll = {s["roll"]: s for s in students}
    learned, notes = [], []
    candidates = ([(roll, result, True) for roll, result in assigned.items()]
                  + [(roll, result, False) for roll, result in best.items()])
    for roll, result, picked_by_teacher in candidates:
        if status.get(roll) != "Present" or roll not in by_roll:
            continue
        if not picked_by_teacher and result["distance"] < engine.LEARN_FROM:
            continue
        ok, reason = engine.learning_check(result, by_roll[roll], students)
        if ok:
            db.add_learned(roll, [result["embedding"]])
            learned.append(by_roll[roll]["name"])
        elif picked_by_teacher:
            notes.append(f"{by_roll[roll]['name']} was marked present, but this look was not "
                         f"learned because {reason}.")
    return learned, notes


@api("teacher")
def save_attendance(visit, data):
    section, subject = visit.need_class(text(data, "section"), text(data, "subject"))
    day = a_date(text(data, "date"))
    students = db.get_students([section])
    rolls = {s["roll"] for s in students}
    status = data.get("status")
    if not isinstance(status, dict) or set(status) != rolls or \
            not set(status.values()) <= {"Present", "Absent"}:
        raise ValueError("The class list changed. Please scan again.")

    # Faces the teacher named ("Who is this?"), only from this visit's last scan.
    scan_ = visit.session.get("scan")
    best, assigned = {}, {}
    if scan_ and scan_["id"] == data.get("scan_id") and scan_["section"] == section:
        best = scan_["best"]
        unknown = {r["number"]: r for r in scan_["results"] if r["status"] == "unknown"}
        photos_of = {}
        for number_, roll in (data.get("assigned") or {}).items():
            result = unknown.get(int(number_))
            if result is None or roll not in rolls or roll in best:
                continue
            if result["photo"] in photos_of.get(roll, set()):
                raise ValueError("The same student was picked for two faces in one photo.")
            photos_of.setdefault(roll, set()).add(result["photo"])
            assigned[roll] = result

    db.save_attendance(section, subject, day.isoformat(), status, by=visit.teacher)
    learned, notes = _learn(students, best, assigned, status) if (best or assigned) else ([], [])
    visit.session.pop("scan", None)
    on_duty = db.get_on_duty_events(day.isoformat())
    present = sum(v == "Present" for v in status.values())
    od = sum(v == "Absent" and roll in on_duty for roll, v in status.items())
    message = (f"Saved {subject} ({section}), {day:%d %b %Y}: {present} present, {od} on OD, "
               f"{len(status) - present - od} absent.")
    if learned:
        message += f" 🧠 Learned a new look for: {', '.join(learned)}."
    return {"message": message, "notes": notes}


def _embeddings_from(files):
    """Registration photos → embeddings, with the same checks as before."""
    engine = get_engine()
    embeddings, errors = [], []
    with FACE_LOCK:
        for name, content in files:
            try:
                embeddings.append(engine.embedding_for_registration(open_photo(name, content)))
            except ValueError as error:
                errors.append(f"{name}: {error}")
    if errors:
        raise ValueError(" ".join(errors) + " Nothing was saved.")
    if len(embeddings) > 1:
        distances = engine.cosine_distances(np.array(embeddings), np.array(embeddings))
        if distances.max() > 0.6:
            raise ValueError("These photos do not look like the same person. Nothing was saved.")
    return embeddings


@api("teacher", upload=True)
def register(visit, data):
    section = visit.need_section(text(data, "section"))
    roll, name = text(data, "roll", 30).upper(), text(data, "name", 80)
    files = photos_in(data, most=10)
    if not (roll and name and files and flag(data, "consent")):
        raise ValueError("Please fill in the roll number and name, add a photo, and tick "
                         "the consent box.")
    everyone = db.get_students()
    if roll in {s["roll"] for s in everyone}:
        raise ValueError(f"Roll number {roll} is already registered. Use Manage Students "
                         "to add more photos.")
    embeddings = _embeddings_from(files)
    engine = get_engine()
    for student in everyone:            # every section, not only this one
        if engine.cosine_distances(np.array(embeddings), student["embeddings"]).min() \
                < engine.LOOKALIKE_THRESHOLD:
            raise ValueError(f"This face matches {student['name']} ({student['roll']}, "
                             f"{student['section']}), who is already registered.")
    db.add_student(roll, name, np.array(embeddings), section, by=visit.teacher)
    return {"message": f"Registered {name} ({roll}) in {section} with "
                       f"{len(embeddings)} photo(s)."}


@api("teacher")
def dashboard(visit, data):
    section = visit.need_section(text(data, "section"))
    subject = text(data, "subject") or None
    if subject:
        visit.need_class(section, subject)
    subjects = [subject] if subject else visit.subjects(section)
    records = db.get_attendance(section, subject)
    records = records[records["subject"].isin(subjects)]
    if records.empty:
        return {"empty": True, "subjects": subjects}
    summary = db.get_summary(section, subjects)
    summary["advice"] = [attendance_advice(p, c) for p, c in
                         zip(summary["present"] + summary["od"], summary["classes"])]
    low = summary[summary["percentage"] < LOW_ATTENDANCE].sort_values("percentage")

    # Email alerts
    email = {"demo": visit.demo}
    if not visit.demo:
        try:
            settings = emailer.load_settings()
            email["ready"] = settings is not None
            email["address"] = settings["address"] if settings else None
            if settings is None:
                email["help"] = emailer.SETUP_HELP
        except ValueError as error:
            email["ready"], email["error"] = False, str(error)
    emails = db.get_student_emails(low["roll"]) if len(low) else {}
    history = db.get_history()
    last_sent = (history[history["action"] == EMAIL_ACTION].groupby("roll")["at"].max()
                 .str[:10].to_dict())
    low_rows = rows(low)
    for row in low_rows:
        row["email"] = emails.get(row["roll"])
        row["last_alert"] = last_sent.get(row["roll"], "")

    by_date = percent_by(records, "date")
    return {
        "empty": False, "subjects": subjects,
        "cards": {"students": len(summary),
                  "classes": len(records[["date", "subject"]].drop_duplicates()),
                  "average": pct(summary["percentage"].mean()), "low": len(low)},
        "low": low_rows, "summary": rows(summary), "email": email,
        "falling": falling_students(records), "trend_days": TREND_DAYS,
        "by_subject": percent_by(records, "subject") if records["subject"].nunique() > 1 else [],
        "by_date": by_date[-14:], "more_dates": len(by_date) > 14,
        "records": rows(records[["date", "section", "subject", "roll", "name", "status"]]),
    }


@api("teacher")
def send_alerts(visit, data):
    if visit.demo:
        raise ValueError("Emails are turned off in demo mode.")
    section = visit.need_section(text(data, "section"))
    subject = text(data, "subject") or None
    if subject:
        visit.need_class(section, subject)
    subjects = [subject] if subject else visit.subjects(section)
    settings = emailer.load_settings()
    if settings is None:
        raise ValueError("Email is not set up yet.")
    summary = db.get_summary(section, subjects)
    low = summary[summary["percentage"] < LOW_ATTENDANCE]
    wanted = {str(r) for r in a_list(data, "rolls")}
    chosen = low[low["roll"].isin(wanted)]
    emails = db.get_student_emails(chosen["roll"])
    chosen = chosen[chosen["roll"].isin(list(emails))]
    if chosen.empty:
        raise ValueError("Choose at least one student who has an account.")
    scope = f"{', '.join(subjects)} ({section})"
    letters, roll_of = [], {}
    for row in chosen.itertuples():
        need = attendance_advice(row.present + row.od, row.classes)
        advice = f"You {need[0].lower()}{need[1:]} class(es) in a row to reach {LOW_ATTENDANCE}%."
        title, body = emailer.alert_letter(row.name, row.percentage, advice, scope,
                                           visit.name(), LOW_ATTENDANCE)
        letters.append((emails[row.roll], title, body))
        roll_of[emails[row.roll]] = row.roll
    sent, failed = emailer.send(settings, letters)
    for address in sent:
        db.add_history(visit.teacher, EMAIL_ACTION, section, subject, roll=roll_of[address],
                       details=f"to {address}")
    return {"message": f"Sent {len(sent)} alert email(s).",
            "notes": [f"Could not send to {a}: {e}" for a, e in failed.items()]}


def student_detail(records, with_history):
    """Cards, advice and subject table for one student (teachers AND students)."""
    if records.empty:
        return {"empty": True}
    classes = len(records)
    present = int((records["status"] == "Present").sum())
    od = int((records["status"] == "OD").sum())
    attended = present + od
    subjects = []
    for subject, group in records.groupby("subject"):
        p = int((group["status"] == "Present").sum())
        o = int((group["status"] == "OD").sum())
        subjects.append({"subject": subject, "classes": len(group), "present": p, "od": o,
                         "attended": p + o, "percentage": round(100 * (p + o) / len(group), 1),
                         "advice": attendance_advice(p + o, len(group))})
    result = {"empty": False, "classes": classes, "present": present, "od": od,
              "absent": classes - attended, "attended": attended,
              "percentage": round(100 * attended / classes, 1),
              "low": 100 * attended < LOW_ATTENDANCE * classes,
              "advice": attendance_advice(attended, classes), "subjects": subjects}
    if with_history:
        result["history"] = rows(records[["date", "subject", "status"]])
    return result


@api("teacher")
def student_report(visit, data):
    section = visit.need_section(text(data, "section"))
    students = [{"roll": s["roll"], "name": s["name"]} for s in db.get_students([section])]
    roll = text(data, "roll")
    result = {"students": students}
    if roll:
        if roll not in {s["roll"] for s in students}:
            raise NotAllowed("This student is not in your section.")
        records = visit.only_mine(db.get_attendance())
        result["detail"] = student_detail(records[records["roll"] == roll], with_history=True)
    return result


@api("teacher")
def edit_options(visit, data):
    records = visit.only_mine(db.get_attendance())
    options = {}
    for row in records[["section", "subject", "date"]].drop_duplicates().itertuples():
        options.setdefault(row.section, {}).setdefault(row.subject, []).append(row.date)
    return {"options": options}


@api("teacher")
def edit_class(visit, data):
    section, subject = visit.need_class(text(data, "section"), text(data, "subject"))
    day = a_date(text(data, "date")).isoformat()
    records = db.get_attendance(section, subject)
    records = records[records["date"] == day]
    on_duty = db.get_on_duty_events(day)
    return {"rows": [{"roll": r.roll, "name": r.name, "present": r.status == "Present",
                      "od": on_duty.get(r.roll, "")} for r in records.itertuples()]}


@api("teacher")
def edit_save(visit, data):
    section, subject = visit.need_class(text(data, "section"), text(data, "subject"))
    day = a_date(text(data, "date")).isoformat()
    records = db.get_attendance(section, subject)
    rolls = set(records[records["date"] == day]["roll"])
    status = data.get("status")
    if not isinstance(status, dict) or not rolls or set(status) != rolls or \
            not set(status.values()) <= {"Present", "Absent"}:
        raise ValueError("This class changed meanwhile. Please open it again.")
    db.save_attendance(section, subject, day, status, by=visit.teacher)
    return {"message": f"Updated {subject} ({section}), {day}."}


@api("teacher")
def edit_delete(visit, data):
    section, subject = visit.need_class(text(data, "section"), text(data, "subject"))
    day = a_date(text(data, "date")).isoformat()
    db.delete_class(section, subject, day, by=visit.teacher)
    return {"message": f"Deleted the attendance of {subject} ({section}), {day}."}


@api("teacher")
def od_list(visit, data):
    sections = visit.need_advisor()
    records = db.get_on_duty(sections)
    return {"students": [{"roll": s["roll"], "name": s["name"], "section": s["section"]}
                         for s in db.get_students(sections)],
            "od": rows(records)}


def _od_count():
    return int((db.get_attendance()["status"] == "OD").sum())


@api("teacher")
def od_give(visit, data):
    sections = visit.need_advisor()
    allowed = {s["roll"] for s in db.get_students(sections)}
    rolls = [str(r) for r in a_list(data, "rolls")]
    event = text(data, "event", 100)
    if not rolls or not event:
        raise ValueError("Please choose at least one student and fill in the sport or event.")
    if not set(rolls) <= allowed:
        raise NotAllowed("Some of these students are not in your sections.")
    start, end = a_date(data.get("start"), False), a_date(data.get("end"), False)
    if end < start:
        raise ValueError("The To date is before the From date.")
    before = _od_count()
    db.add_on_duty(rolls, start.isoformat(), end.isoformat(), event, by=visit.teacher)
    return {"message": f"Gave OD to {len(rolls)} student(s), {start:%d %b %Y} to "
                       f"{end:%d %b %Y}. Saved absences changed to OD: {_od_count() - before}."}


@api("teacher")
def od_remove(visit, data):
    sections = visit.need_advisor()
    mine = set(db.get_on_duty(sections)["id"])
    ids = [int(i) for i in a_list(data, "ids")]
    if not ids or not set(ids) <= mine:
        raise ValueError("Choose OD from your own sections.")
    db.delete_on_duty(ids, by=visit.teacher)
    return {"message": f"Removed {len(ids)} OD. Those students are back to their original "
                       "attendance."}


@api("teacher")
def timetable(visit, data):
    section = visit.need_section(text(data, "section"))
    table = db.get_timetable(section)
    mine = set(visit.subjects(section))
    result = rows(table)
    for row in result:
        row["day_name"] = DAYS[row["day"]]
        row["mine"] = row["subject"] in mine
    return {"rows": result}


@api("teacher")
def timetable_add(visit, data):
    section, subject = visit.need_class(text(data, "section"), text(data, "subject"))
    try:
        day = int(data.get("day"))
        start = datetime.strptime(text(data, "start"), "%H:%M").strftime("%H:%M")
        end = datetime.strptime(text(data, "end"), "%H:%M").strftime("%H:%M")
    except (TypeError, ValueError):
        raise ValueError("Please choose a day and times.") from None
    if not 0 <= day <= 6:
        raise ValueError("Please choose a day.")
    if end <= start:
        raise ValueError("The class must end after it starts.")
    db.add_timetable_class(section, day, start, end, subject, text(data, "room", 40))
    return {"message": f"Added {subject} for {section} on {DAYS[day]}, {start}-{end}."}


@api("teacher")
def timetable_remove(visit, data):
    section = visit.need_section(text(data, "section"))
    table = db.get_timetable(section)
    mine = set(visit.subjects(section))
    allowed = set(table[table["subject"].isin(mine)]["id"])
    ids = [int(i) for i in a_list(data, "ids")]
    if not ids:
        raise ValueError("Tick at least one class.")
    if not set(ids) <= allowed:
        raise NotAllowed("You can only remove classes of your own subjects.")
    db.delete_timetable_classes(ids)
    return {"message": f"Removed {len(ids)} class(es)."}


@api("teacher")
def manage(visit, data):
    sections = visit.need_advisor()
    full = visit.full()
    students = db.get_students(sections)
    accounts = db.get_student_emails([s["roll"] for s in students])
    result = {
        "full": full,
        "students": [{"roll": s["roll"], "name": s["name"], "section": s["section"],
                      "photos": s["photos"], "learned": s["learned"],
                      "registered": s["created_at"][:10], "login": accounts.get(s["roll"])}
                     for s in students],
    }
    if full:
        counts = pd.Series([s["section"] for s in db.get_students()]).value_counts()
        result["sections"] = [{"name": s, "students": int(counts.get(s, 0))}
                              for s in db.get_sections()]
        result["subjects"] = db.get_subjects()
    return result


def _my_student(visit, roll):
    sections = visit.need_advisor()
    student = next((s for s in db.get_students(sections) if s["roll"] == roll), None)
    if student is None:
        raise NotAllowed("This student is not in your sections.")
    return student


@api("teacher")
def manage_action(visit, data):
    action, me = text(data, "action"), visit.teacher
    if action == "add_section":
        visit.need_full()
        name = text(data, "name", 60)
        if not name:
            raise ValueError("Type a section name.")
        db.add_section(name, by=me)
        return {"message": f"Added section {name}.",
                "notes": ["Give teachers this section in PowerShell: python teachers_list.py "
                          f"assign TEACHER_ID \"{name}\" SUBJECT"]}
    if action == "delete_section":
        visit.need_full()
        name = text(data, "name", 60)
        db.delete_section(name, by=me)
        return {"message": f"Deleted section {name}."}
    if action == "add_subject":
        visit.need_full()
        name = text(data, "name", 60)
        if not name:
            raise ValueError("Type a subject name.")
        db.add_subject(name, by=me)
        return {"message": f"Added subject {name}."}

    student = _my_student(visit, text(data, "roll"))
    roll, name = student["roll"], student["name"]
    if action == "move":
        visit.need_full()
        target = text(data, "section", 60)
        if target not in db.get_sections() or target == student["section"]:
            raise ValueError("Choose another section.")
        db.move_student(roll, target, by=me)
        return {"message": f"Moved {name} to {target}."}
    if action == "forget":
        db.clear_learned(roll, by=me)
        return {"message": f"Forgot the learned looks of {name}."}
    if action == "remove_login":
        db.delete_student_account(roll, by=me)
        return {"message": f"Removed the login of {name}."}
    if action == "delete":
        if not flag(data, "sure"):
            raise ValueError("Tick 'Yes, I am sure' first.")
        db.delete_student(roll, by=me)
        return {"message": f"Deleted {name} ({roll})."}
    raise ValueError("Bad request.")


@api("teacher", upload=True)
def add_photos(visit, data):
    student = _my_student(visit, text(data, "roll"))
    files = photos_in(data, most=10)
    if not files:
        raise ValueError("Add at least one photo.")
    embeddings = _embeddings_from(files)
    distances = get_engine().cosine_distances(np.array(embeddings), student["embeddings"])
    if distances.min(axis=1).max() > 0.6:
        raise ValueError(f"At least one photo does not look like {student['name']}. "
                         "Nothing was saved.")
    db.add_photos(student["roll"], np.array(embeddings))
    db.add_history(visit.teacher, "Added photos", student["section"], roll=student["roll"],
                   details=f"{len(embeddings)} photo(s)")
    return {"message": f"Added {len(embeddings)} photo(s) for {student['name']}."}


@api("teacher")
def history(visit, data):
    lines = db.get_history()
    if not visit.full():
        pairs, sections = set(visit.pairs()), set(visit.sections())
        keep = [row.staff_id == visit.teacher or (
                    row.section in sections and
                    (pd.isna(row.subject) or (row.section, row.subject) in pairs))
                for row in lines.itertuples()]
        lines = lines[keep]
    return {"rows": rows(lines.drop(columns=["id", "staff_id"]))}


@api("teacher", upload=True)
def accuracy_run(visit, data):
    section = visit.need_section(text(data, "section"))
    students = db.get_students([section])
    names = {s["roll"]: s["name"] for s in students}
    present = {str(r) for r in a_list(data, "present")} & set(names)
    files = photos_in(data, most=1)
    if not files or not present:
        raise ValueError("Add a test photo and tick who is really in it.")
    threshold = number(data, "threshold", MATCH_DEFAULT, 0.20, 0.60)
    image = open_photo(*files[0])
    engine = get_engine()
    started = time.time()
    with FACE_LOCK:
        results = engine.recognise(image, students, threshold, flag(data, "anti_spoofing", True),
                                   flag(data, "thorough", True))
    seconds = time.time() - started
    marked = {r["student"]["roll"] for r in results if r["status"] == "recognised"}
    flagged = {r["student"]["roll"] for r in results if r["status"] == "spoof" and r["student"]}
    correct, missed, wrong = marked & present, present - marked, marked - present
    db.add_accuracy_run(visit.teacher, section, len(results), len(present), len(correct),
                        len(missed), len(wrong), threshold, seconds)
    who = lambda rolls: [{"roll": r, "name": names.get(r, "")} for r in sorted(rolls)]
    return {"faces": len(results), "present": len(present), "seconds": round(seconds, 1),
            "correct": who(correct), "missed": who(missed), "wrong": who(wrong),
            "flagged": who(flagged & present),
            "picture": picture_url(engine.draw_results(image, results))}


@api("teacher")
def accuracy_runs(visit, data):
    return {"rows": rows(db.get_accuracy_runs().drop(columns=["staff_id"]))}


@api("teacher")
def backup_download(visit, data):
    visit.need_full()
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "backup.db"
        db.backup_to(path)
        content = path.read_bytes()
    db.add_history(visit.teacher, "Made a backup")
    name = f"snaproll_backup_{datetime.now():%Y-%m-%d_%H%M}.db"
    return Response(content, media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{name}"',
                             "Cache-Control": "no-store"})


@api("teacher", upload=True)
def backup_restore(visit, data):
    visit.need_full()
    files = [(name, content) for key, name, content in data["_files"] if key == "backup"]
    if len(files) != 1:
        raise ValueError("Choose one backup file.")
    name, content = files[0]
    if len(content) > MAX_BACKUP_BYTES:
        raise ValueError("This file is too big to be a SnapRoll backup.")
    handle, temp_path = tempfile.mkstemp(suffix=".db")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(content)
        info = db.check_backup(temp_path)
        if not flag(data, "confirm"):
            return {"checked": True, **info}
        BACKUP_FOLDER.mkdir(exist_ok=True)
        safety = BACKUP_FOLDER / f"before_restore_{datetime.now():%Y-%m-%d_%H%M%S}.db"
        db.backup_to(safety)
        db.restore_from(temp_path)
        db.add_history(visit.teacher, "Restored backup",
                       details=f"{name}; old data saved as {BACKUP_FOLDER.name}/{safety.name}")
        return {"message": f"Restored {name}. The old data is in "
                           f"{BACKUP_FOLDER.name}/{safety.name}."}
    finally:
        os.remove(temp_path)


@api("teacher")
def teacher_account(visit, data):
    teacher = db.get_allowed_teacher(visit.teacher)
    classes = db.get_teacher_classes(visit.teacher)
    return {"name": teacher["full_name"], "id": teacher["staff_id"], "email": teacher["email"],
            "classes": [{"section": "All sections" if r.section == db.ALL else r.section,
                         "subject": "All subjects" if r.subject == db.ALL else r.subject}
                        for r in classes.itertuples()],
            "full": visit.full(), "advisor": visit.advisor_sections(), "demo": visit.demo,
            "pin_rule": auth.PIN_RULE, "pin_length": auth.PIN_LENGTH}


@api("teacher")
def change_pin(visit, data):
    if visit.demo:
        raise ValueError("The demo teacher has no PIN.")
    new = text(data, "new", 20)
    if new != text(data, "repeat", 20):
        raise ValueError("The two new PINs are different.")
    auth.check_teacher_pin(visit.teacher, text(data, "current", 20))
    auth.set_teacher_pin(visit.teacher, new)
    db.add_history(visit.teacher, "Changed PIN")
    return {"message": "PIN changed."}


# ============================================================== OD requests

MAX_PROOFS = 3
MAX_PROOF_BYTES = 5 * 1024 * 1024
# What a file really is, from its first bytes (not from its name).
PROOF_TYPES = [(b"%PDF-", "application/pdf", ".pdf"), (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
               (b"\x89PNG\r\n\x1a\n", "image/png", ".png")]


def _proof_type(content):
    for magic, mime, ext in PROOF_TYPES:
        if content.startswith(magic):
            return mime, ext
    return None, None


def _safe_name(name, ext):
    stem = Path(name.replace("\\", "/")).stem
    stem = "".join(ch for ch in stem if ch.isalnum() or ch in " -_().")[:60].strip() or "proof"
    return stem + ext


def _long_date(day):
    return f"{day.day} {day:%B %Y}"


def build_letter(student, event, organiser, venue, start, end, reason, proof_names, today=None):
    """The OD request letter. Same layout as the preview on the page."""
    today = today or date.today()
    days = (end - start).days + 1
    when = (f"on {_long_date(start)}" if days == 1
            else f"from {_long_date(start)} to {_long_date(end)} ({days} days)")
    proofs = "\n".join(f"  {i}. {name}" for i, name in enumerate(proof_names, start=1))
    return (
        f"From\n{student['name']}\nRoll number: {student['roll']}\n"
        f"{student['department']}, Year {student['year']}, {student['section']}\n\n"
        f"To\nThe Class Advisor\n{student['section']}, Department of {student['department']}\n\n"
        f"Date: {_long_date(today)}\n\n"
        f"Subject: Request for On Duty (OD) {when}\n\n"
        f"Respected Sir/Madam,\n\n"
        f"I, {student['name']} ({student['roll']}) of {student['section']}, kindly request On Duty "
        f"{when} to take part in {event}, organised by {organiser} at {venue}.\n\n"
        f"{reason}\n\n"
        f"I have attached the following proof(s) for your reference:\n{proofs}\n\n"
        f"I request you to kindly grant me On Duty for the above date(s).\n\n"
        f"Thanking you,\n\nYours sincerely,\n{student['name']}\n{student['roll']}"
    )


def _proof_response(proof):
    """Send a proof file. Pictures open in the browser; PDFs are downloaded."""
    if proof["content"] is None:
        raise ValueError(f"This proof was deleted {db.PROOF_DAYS} days after the decision.")
    inline = proof["mime"].startswith("image/")
    name = proof["filename"].encode("ascii", "ignore").decode() or "proof"
    return Response(proof["content"], media_type=proof["mime"], headers={
        "Content-Disposition": f'{"inline" if inline else "attachment"}; filename="{name}"',
        "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox",
        "Cache-Control": "no-store"})


def _request_view(item):
    days = (date.fromisoformat(item["end_date"]) - date.fromisoformat(item["start_date"])).days + 1
    return {key: item[key] for key in (
        "id", "roll", "name", "section_now", "event", "organiser", "venue", "start_date",
        "end_date", "reason", "letter", "status", "submitted_at", "decided_at",
        "decided_by_name", "teacher_note", "proofs")} | {"days": days}


@api("student")
def my_od_requests(visit, data):
    student = db.get_student_account(visit.student)
    return {"student": {k: student[k] for k in ("name", "roll", "section", "department", "year")},
            "requests": [_request_view(r) for r in db.get_od_requests(roll=visit.student)],
            "proof_days": db.PROOF_DAYS, "max_proofs": MAX_PROOFS}


@api("student", upload=True)
def request_od(visit, data):
    student = db.get_student_account(visit.student)
    event, organiser = text(data, "event", 120), text(data, "organiser", 120)
    venue, reason = text(data, "venue", 120), text(data, "reason", 1500)
    if len(event) < 3 or not organiser or not venue:
        raise ValueError("Please fill in the event, the organiser and the venue.")
    if len(reason) < 20:
        raise ValueError("Please explain the reason in a sentence or two (at least 20 letters).")
    start, end = a_date(data.get("start"), False), a_date(data.get("end"), False)
    if end < start:
        raise ValueError("The To date is before the From date.")
    if (end - start).days >= 30:
        raise ValueError("One request can be at most 30 days. Send separate requests.")
    if start < date.today() - timedelta(days=60) or end > date.today() + timedelta(days=365):
        raise ValueError("The dates must be within the last 60 days or the next year.")

    files = [(name, content) for key, name, content in data.get("_files", []) if key == "proofs"]
    if not files:
        raise ValueError("Please attach at least one proof (certificate, invitation or letter).")
    if len(files) > MAX_PROOFS:
        raise ValueError(f"Please attach at most {MAX_PROOFS} proofs.")
    proofs = []
    for name, content in files:
        if len(content) > MAX_PROOF_BYTES:
            raise ValueError(f"{name} is bigger than 5 MB.")
        mime, ext = _proof_type(content)
        if mime is None:
            raise ValueError(f"{name} is not a PDF, JPG or PNG file.")
        proofs.append((_safe_name(name, ext), mime, content))

    letter = build_letter(student, event, organiser, venue, start, end, reason,
                          [name for name, _, _ in proofs])
    db.add_od_request(student["roll"], event, organiser, venue, start.isoformat(),
                      end.isoformat(), reason, letter, proofs)
    return {"message": "📨 Your OD request was sent to your class advisor."}


@api("student")
def withdraw_od(visit, data):
    db.withdraw_od_request(int(data.get("id") or 0), visit.student)
    return {"message": "Request withdrawn."}


@api("student")
def my_proof(visit, data):
    proof = db.get_od_proof(int(data.get("id") or 0))
    if proof is None or proof["roll"] != visit.student:
        raise NotAllowed("This is not your file.")
    return _proof_response(proof)


@api("teacher")
def od_requests(visit, data):
    sections = visit.need_advisor()
    items = [_request_view(r) for r in db.get_od_requests(sections=sections)]
    return {"pending": [r for r in items if r["status"] == "Pending"],
            "decided": [r for r in items if r["status"] != "Pending"][:30],
            "proof_days": db.PROOF_DAYS}


@api("teacher")
def decide_od(visit, data):
    sections = visit.need_advisor()
    request_id = int(data.get("id") or 0)
    if not any(r["id"] == request_id for r in db.get_od_requests(sections=sections)):
        raise NotAllowed("This request is not from your sections.")
    approve = flag(data, "approve")
    note = text(data, "note", 300)
    if not approve and not note:
        raise ValueError("Please write a short reason for rejecting, so the student knows why.")
    done_ = db.decide_od_request(request_id, approve, visit.teacher, note)
    if approve:
        return {"message": f"Approved. {done_['roll']} now has OD for {done_['event']}, "
                           f"{done_['start_date']} to {done_['end_date']}."}
    return {"message": f"Rejected the request of {done_['roll']}."}


@api("teacher")
def teacher_proof(visit, data):
    sections = visit.need_advisor()
    proof = db.get_od_proof(int(data.get("id") or 0))
    if proof is None or proof["section"] not in sections:
        raise NotAllowed("This file is not from your sections.")
    return _proof_response(proof)


# =============================================================== Student API

def _upcoming(roll, section, days_ahead=7):
    timetable_ = db.get_timetable(section)
    now = datetime.now()
    result = []
    for offset in range(days_ahead):
        day = now.date() + timedelta(days=offset)
        on_duty = db.get_on_duty_events(day.isoformat()).get(roll, "")
        for lesson in timetable_[timetable_["day"] == day.weekday()].itertuples():
            if offset == 0 and lesson.end_time <= f"{now:%H:%M}":
                continue
            when = "Today" if offset == 0 else "Tomorrow" if offset == 1 else f"{day:%a %d %b}"
            if offset == 0 and lesson.start_time <= f"{now:%H:%M}":
                when = "Now"
            result.append({"when": when, "start": lesson.start_time, "end": lesson.end_time,
                           "subject": lesson.subject, "room": lesson.room, "od": on_duty})
    return result


def _my_records(visit):
    student = db.get_student_account(visit.student)
    records = db.get_attendance()
    return student, records[records["roll"] == student["roll"]]


@api("student")
def my_attendance(visit, data):
    student, records = _my_records(visit)
    return student_detail(records, with_history=False)


@api("student")
def can_i_skip(visit, data):
    student, records = _my_records(visit)
    upcoming = _upcoming(student["roll"], student["section"], days_ahead=14)
    next_class = {}
    for lesson in upcoming:
        next_class.setdefault(lesson["subject"],
                              f"{lesson['when']}, {lesson['start']} - {lesson['end']}")
    detail = student_detail(records, with_history=False)
    if not detail["empty"]:
        for subject in detail["subjects"]:
            subject["next"] = next_class.get(subject["subject"], "")
    return detail


@api("student")
def upcoming(visit, data):
    student = db.get_student_account(visit.student)
    return {"rows": _upcoming(student["roll"], student["section"])}


@api("student")
def student_account(visit, data):
    student = db.get_student_account(visit.student)
    return {key: student[key] for key in ("name", "roll", "section", "email", "department",
                                          "year")} | {"password_rule": auth.PASSWORD_RULE,
                                                      "demo": visit.demo}


@api("student")
def change_password(visit, data):
    if data.get("new") != data.get("repeat"):
        raise ValueError("The two new passwords are different.")
    auth.student_login(visit.student, data.get("current") or "")    # proves it is them
    auth.set_student_password(visit.student, data.get("new") or "")
    return {"message": "Password changed."}


# ===================================================================== Pages

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    # Only our own files may run. Photos are shown as data:/blob: pictures.
    "Content-Security-Policy": ("default-src 'self'; img-src 'self' data: blob:; "
                                "media-src 'self' blob:; style-src 'self'; script-src 'self'; "
                                "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                                "form-action 'self'"),
}


async def index(request):
    """The one HTML page. ?v= makes the browser fetch new CSS/JS after an update."""
    version = int(max((WEB / name).stat().st_mtime for name in ("app.js", "style.css", "theme.js")))
    page = (WEB / "index.html").read_text(encoding="utf-8").replace("{{v}}", str(version))
    return HTMLResponse(page, headers={"Cache-Control": "no-cache"})


async def favicon(request):
    return FileResponse(WEB / "favicon.svg", media_type="image/svg+xml")


# What another device on the Wi-Fi may open in --lan mode: the page itself and
# the student check-in. Everything else answers "only on the teacher's laptop".
LAN_OPEN = {"/", "/favicon.ico", "/api/me", "/api/checkin", "/api/checkin/info"}


def _from_this_laptop(scope):
    client = scope.get("client")
    return not client or client[0] in ("127.0.0.1", "::1", "localhost")


class Headers:
    """Adds the security headers to every response."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and not _from_this_laptop(scope):
            path = scope.get("path", "")
            if path not in LAN_OPEN and not path.startswith("/static/"):
                response = JSON({"error": "This page opens only on the teacher's laptop. "
                                          "Phones can only use the QR check-in."},
                                status_code=403)
                return await response(scope, receive, send)
        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                existing = {k.lower() for k, _ in message.get("headers", [])}
                extra = [(k.lower().encode(), v.encode()) for k, v in SECURITY_HEADERS.items()
                         if k.lower().encode() not in existing]
                if scope.get("path", "").startswith("/static/"):
                    extra.append((b"cache-control", b"public, max-age=604800, immutable"))
                message["headers"] = list(message.get("headers", [])) + extra
            await send(message)
        await self.app(scope, receive, send_with_headers)


def _routes():
    get, post = ["GET"], ["POST"]
    endpoints = [
        ("/api/me", who_am_i, get),
        ("/api/sign-in/teacher", teacher_sign_in, post),
        ("/api/sign-in/pin", teacher_pin, post),
        ("/api/sign-in/cancel-pin", cancel_pin, post),
        ("/api/sign-in/student", student_sign_in, post),
        ("/api/sign-up", student_sign_up, post),
        ("/api/demo", start_demo, post),
        ("/api/demo/reset", reset_demo, post),
        ("/api/sign-out", sign_out, post),
        ("/api/t/classes", my_classes, get),
        ("/api/t/home", home, get),
        ("/api/t/class-list", class_list, get),
        ("/api/t/scan", scan, post),
        ("/api/t/save", save_attendance, post),
        ("/api/t/register", register, post),
        ("/api/t/dashboard", dashboard, get),
        ("/api/t/alerts", send_alerts, post),
        ("/api/t/report", student_report, get),
        ("/api/t/edit/options", edit_options, get),
        ("/api/t/edit", edit_class, get),
        ("/api/t/edit/save", edit_save, post),
        ("/api/t/edit/delete", edit_delete, post),
        ("/api/t/od", od_list, get),
        ("/api/t/od/give", od_give, post),
        ("/api/t/od/remove", od_remove, post),
        ("/api/t/timetable", timetable, get),
        ("/api/t/timetable/add", timetable_add, post),
        ("/api/t/timetable/remove", timetable_remove, post),
        ("/api/t/manage", manage, get),
        ("/api/t/manage", manage_action, post),
        ("/api/t/photos", add_photos, post),
        ("/api/t/history", history, get),
        ("/api/t/accuracy", accuracy_runs, get),
        ("/api/t/accuracy", accuracy_run, post),
        ("/api/t/backup", backup_download, get),
        ("/api/t/restore", backup_restore, post),
        ("/api/t/account", teacher_account, get),
        ("/api/t/pin", change_pin, post),
        ("/api/s/attendance", my_attendance, get),
        ("/api/s/skip", can_i_skip, get),
        ("/api/s/upcoming", upcoming, get),
        ("/api/s/account", student_account, get),
        ("/api/s/password", change_password, post),
        ("/api/s/od", my_od_requests, get),
        ("/api/s/od", request_od, post),
        ("/api/s/od/withdraw", withdraw_od, post),
        ("/api/s/od/proof", my_proof, get),
        ("/api/t/od-requests", od_requests, get),
        ("/api/t/od-requests/decide", decide_od, post),
        ("/api/t/od-requests/proof", teacher_proof, get),
        ("/api/t/checkin/start", checkin_start, post),
        ("/api/t/checkin", checkin_status, get),
        ("/api/t/checkin/stop", checkin_stop, post),
        ("/api/checkin/info", checkin_info, get),
        ("/api/checkin", checkin, post),
    ]
    routes = [Route(path, function, methods=methods) for path, function, methods in endpoints]
    routes += [Route("/", index), Route("/favicon.ico", favicon),
               Mount("/static", StaticFiles(directory=WEB), name="static")]
    return routes


# ============================================================ QR check-in
# A backup for students the camera misses (mask, bad light, hidden face).
# The teacher shows a QR code; the student scans it on their phone (same Wi-Fi),
# signs in with their roll number + password, and appears in the teacher's list.
# The teacher approves who is really in class before anything is saved.
#  - the code inside the QR changes every 20 seconds, so a photo of it sent to a
#    friend at home stops working almost at once
#  - one phone (browser) can check in only one student per class
#  - a check-in is open for 10 minutes at most

CHECKIN_MINUTES = 10
CHECKIN_STEP = 20                    # seconds each QR code is valid (plus the one before)
CHECKINS = {}                        # id -> check-in (in memory only)
_checkin_lock = threading.Lock()
_checkin_secret = secrets.token_bytes(32)


def _checkin_code(checkin_id, step=None):
    step = int(time.time() // CHECKIN_STEP) if step is None else step
    mac = hmac.new(_checkin_secret, f"{checkin_id}:{step}".encode(), hashlib.sha256)
    return mac.hexdigest()[:10]


def _find_checkin(code):
    """The open check-in for a code from the QR, or a ValueError."""
    checkin_id, _, token = (code or "").partition("-")
    with _checkin_lock:
        item = CHECKINS.get(checkin_id)
    if not item or item["closed"] or time.time() > item["until"]:
        raise ValueError("This check-in is closed. Ask your teacher to show the QR code again.")
    step = int(time.time() // CHECKIN_STEP)
    if not any(hmac.compare_digest(token, _checkin_code(checkin_id, s)) for s in (step, step - 1)):
        raise ValueError("This QR code has expired. Scan the code on the teacher's screen again.")
    return item


def lan_address():
    """This laptop's address on the Wi-Fi (what a phone must open)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("10.255.255.255", 1))     # sends nothing; picks the Wi-Fi card
            return probe.getsockname()[0]
    except OSError:
        return socket.gethostbyname(socket.gethostname())


def qr_picture(link):
    import qrcode
    import qrcode.image.svg
    image = qrcode.make(link, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    buffer = io.BytesIO()
    image.save(buffer)
    return "data:image/svg+xml;base64," + base64.b64encode(buffer.getvalue()).decode()


def _checkin_view(item):
    code = f"{item['id']}-{_checkin_code(item['id'])}"
    link = f"http://{item['address']}:{PORT}/#/checkin/{code}"
    names = {s["roll"]: s["name"] for s in db.get_students([item["section"]])}
    return {
        "id": item["id"], "link": link, "qr": qr_picture(link), "lan": LAN,
        "seconds_left": max(0, int(item["until"] - time.time())),
        "refresh_in": CHECKIN_STEP - int(time.time()) % CHECKIN_STEP,
        "closed": item["closed"] or time.time() > item["until"],
        "students": [{"roll": roll, "name": names.get(roll, roll), "at": at}
                     for roll, at in sorted(item["rolls"].items(), key=lambda x: x[1])],
    }


def _my_checkin(visit, data):
    with _checkin_lock:
        item = CHECKINS.get(text(data, "id"))
    if not item or item["teacher"] != visit.teacher or item["demo"] != visit.demo:
        raise ValueError("This check-in was not found. Start a new one.")
    return item


@api("teacher")
def checkin_start(visit, data):
    section, subject = visit.need_class(text(data, "section"), text(data, "subject"))
    day = a_date(text(data, "date"))
    if not LAN:
        raise ValueError("QR check-in needs phones to reach this laptop. Stop SnapRoll and "
                         "start it with:  python server.py --lan   (then allow it on "
                         "private networks if Windows asks).")
    now = time.time()
    with _checkin_lock:
        for old in [k for k, v in CHECKINS.items() if now > v["until"] + 3600]:
            del CHECKINS[old]
        for item in CHECKINS.values():          # one open check-in per teacher
            if item["teacher"] == visit.teacher:
                item["closed"] = True
        checkin_id = secrets.token_hex(6)
        CHECKINS[checkin_id] = {
            "id": checkin_id, "teacher": visit.teacher, "demo": visit.demo,
            "path": str(db.current_path()), "section": section, "subject": subject,
            "date": day.isoformat(), "until": now + CHECKIN_MINUTES * 60, "closed": False,
            "rolls": {}, "address": lan_address()}
    return _checkin_view(CHECKINS[checkin_id])


@api("teacher")
def checkin_status(visit, data):
    return _checkin_view(_my_checkin(visit, data))


@api("teacher")
def checkin_stop(visit, data):
    _my_checkin(visit, data)["closed"] = True


@api()
def checkin_info(visit, data):
    """For the student's phone: which class this QR code is for."""
    item = _find_checkin(text(data, "code", 40))
    return {"section": item["section"], "subject": item["subject"], "date": item["date"]}


@api()
def checkin(visit, data):
    item = _find_checkin(text(data, "code", 40))
    roll = text(data, "roll", 40).upper()
    password = data.get("password") if isinstance(data.get("password"), str) else ""
    if not roll or not password:
        raise ValueError("Type your roll number and password.")
    done_here = visit.session.setdefault("checked_in", {})
    if done_here.get(item["id"]) not in (None, roll):
        raise ValueError(f"This phone already checked in {done_here[item['id']]}. "
                         "Each student must use their own phone.")
    with db.using(Path(item["path"])):
        auth.student_login(roll, password)
        student = db.get_student(roll)
    if not student or student["section"] != item["section"]:
        raise ValueError(f"You are not in {item['section']}.")
    with _checkin_lock:
        item["rolls"].setdefault(roll, datetime.now().strftime("%H:%M:%S"))
    done_here[item["id"]] = roll
    return {"message": f"Checked in for {item['subject']}, {student['name']}. "
                       "Your teacher will confirm it."}


# ============================================================ Daily backup
# Once a day the real database is copied to backups/auto_YYYY-MM-DD.db.
# Only the newest AUTO_BACKUP_KEEP copies are kept. (Demo data is not backed up.)

def auto_backup(today=None):
    """Make today's automatic backup if it is not there yet. Returns its path or None."""
    today = today or date.today()
    if not db.DB_PATH.exists():
        return None
    BACKUP_FOLDER.mkdir(parents=True, exist_ok=True)
    target = BACKUP_FOLDER / f"auto_{today.isoformat()}.db"
    if target.exists():
        return None
    temp = target.with_suffix(".part")
    with db.using(db.DB_PATH):
        db.backup_to(temp)
    temp.replace(target)
    for old in sorted(BACKUP_FOLDER.glob("auto_*.db"))[:-AUTO_BACKUP_KEEP]:
        try:
            old.unlink()
        except OSError:              # open somewhere else; try again tomorrow
            pass
    return target


def _backup_loop():
    while True:
        try:
            auto_backup()
        except Exception as error:   # never stop the server because of a backup
            print("Automatic backup failed:", error)
        time.sleep(60 * 60)          # check again every hour


@asynccontextmanager
async def lifespan(app):
    db.init_db()
    threading.Thread(target=_warm_up, daemon=True).start()
    threading.Thread(target=_backup_loop, daemon=True).start()
    yield


app = Headers(Starlette(routes=_routes(), lifespan=lifespan,
                        middleware=[Middleware(GZipMiddleware, minimum_size=800)],
                        max_body_size=MAX_BACKUP_BYTES + 1024 * 1024))


if __name__ == "__main__":
    import uvicorn
    print(f"SnapRoll website: http://localhost:{PORT}   (Ctrl+C to stop)")
    if LAN:
        print(f"QR check-in is on: phones on this Wi-Fi can reach http://{lan_address()}:{PORT}"
              " (check-in page only)")
    bind = os.environ.get("SNAPROLL_BIND") or ("0.0.0.0" if LAN else HOST)   # tests use 127.0.0.1
    uvicorn.run(app, host=bind, port=PORT, log_level="warning")
