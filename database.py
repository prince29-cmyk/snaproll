"""
database.py - everything that talks to the SQLite database.

Tables
------
students   : one row per student. `embedding` holds one or more face embeddings
             (lists of 512 numbers) from registration. `learned` holds looks
             learned later from confirmed class photos. Photos are NEVER stored.
             `section` is the student's class, like "CSE-A 2nd year".
sections   : the classes of students. "General" is created automatically.
subjects   : the subjects a teacher can take attendance for.
attendance : one row per student, per subject, per day. `section` is the section
             the student was in that day, so moving a student keeps old records right.
on_duty    : OD given to a student (e.g. for sports) from one date to another.
od_requests / od_proofs : OD that students ask for, with a letter and proof files
             (PDF/JPG/PNG). Proof files are deleted 30 days after the decision.
allowed_teachers : the ONLY teachers who may sign in (email + teacher ID + PIN).
             Managed from PowerShell with teachers_list.py, not from the web page.
             Only a hash of the PIN is stored, never the PIN (see auth.py).
teacher_classes  : which section + subject each teacher may see and change.
             "*" means "all". A teacher with section "*" and subject "*" has
             full access (backups, sections, subjects...).
student_accounts : logins that students create for themselves. Only a password
             hash is stored, never the password (see auth.py).
timetable  : the weekly timetable of each section, for the students' upcoming classes.
history    : who changed what and when (the edit history / audit log).
accuracy_runs : results of the Accuracy Test page, to show real accuracy numbers.
"""

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

# The database file sits next to this script, wherever you start the app from.
DB_PATH = Path(__file__).with_name("attendance.db")

MAX_LEARNED = 7               # learned looks kept per student (the newest ones)
EMBEDDING_SIZE = 512          # Facenet512 gives 512 numbers per face
DEFAULT_SUBJECT = "General"   # created automatically so the app works straight away
DEFAULT_SECTION = "General"
ALL = "*"                     # "every section" or "every subject" in teacher_classes

# Tables that a real SnapRoll database (or backup) must have.
REQUIRED_TABLES = {"students", "subjects", "attendance", "allowed_teachers"}


# Demo mode: the app can point a visit at a different database file (demo.db).
# `_path_finder` is set by app.py and asked on every connect, so each browser
# visit uses its own choice. `using()` overrides it for a moment (e.g. while the
# demo data is being built). Without either, the real attendance.db is used.
_path_finder = None
_override = threading.local()


def set_path_finder(finder):
    """finder() returns the database file to use now, or None for the real one."""
    global _path_finder
    _path_finder = finder


@contextmanager
def using(path):
    """Use another database file inside a `with` block (in this thread only)."""
    old = getattr(_override, "path", None)
    _override.path = path
    try:
        yield
    finally:
        _override.path = old


def current_path():
    path = getattr(_override, "path", None)
    if path is None and _path_finder is not None:
        path = _path_finder()
    return path or DB_PATH


@contextmanager
def connect(path=None):
    """Open the database, save changes if all went well, and always close it."""
    conn = sqlite3.connect(path or current_path())
    conn.execute("PRAGMA foreign_keys = ON")  # lets deletes cascade to attendance
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _columns(conn, table):
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def init_db():
    """Create the tables, or upgrade an older database. Safe to call many times."""
    with connect() as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS students (
                roll       TEXT PRIMARY KEY,
                name       TEXT NOT NULL,
                embedding  BLOB NOT NULL,
                created_at TEXT NOT NULL,
                learned    BLOB,
                section    TEXT NOT NULL DEFAULT 'General'
            );

            CREATE TABLE IF NOT EXISTS sections (
                name TEXT PRIMARY KEY
            );

            CREATE TABLE IF NOT EXISTS subjects (
                name TEXT PRIMARY KEY
            );

            CREATE TABLE IF NOT EXISTS attendance (
                roll      TEXT NOT NULL REFERENCES students(roll) ON DELETE CASCADE,
                subject   TEXT NOT NULL REFERENCES subjects(name) ON DELETE CASCADE,
                date      TEXT NOT NULL,
                status    TEXT NOT NULL CHECK (status IN ('Present', 'Absent')),
                marked_at TEXT NOT NULL,
                section   TEXT NOT NULL DEFAULT 'General',
                PRIMARY KEY (roll, subject, date)
            );

            CREATE TABLE IF NOT EXISTS on_duty (
                id         INTEGER PRIMARY KEY,
                roll       TEXT NOT NULL REFERENCES students(roll) ON DELETE CASCADE,
                start_date TEXT NOT NULL,
                end_date   TEXT NOT NULL,
                event      TEXT NOT NULL,
                UNIQUE (roll, start_date, end_date),
                CHECK (start_date <= end_date)
            );

            CREATE TABLE IF NOT EXISTS od_requests (
                id           INTEGER PRIMARY KEY,
                roll         TEXT NOT NULL REFERENCES students(roll) ON DELETE CASCADE,
                section      TEXT NOT NULL,
                event        TEXT NOT NULL,
                organiser    TEXT NOT NULL,
                venue        TEXT NOT NULL,
                start_date   TEXT NOT NULL,
                end_date     TEXT NOT NULL,
                reason       TEXT NOT NULL,
                letter       TEXT NOT NULL,
                status       TEXT NOT NULL DEFAULT 'Pending',
                submitted_at TEXT NOT NULL,
                decided_at   TEXT,
                decided_by   TEXT,
                teacher_note TEXT NOT NULL DEFAULT '',
                CHECK (start_date <= end_date),
                CHECK (status IN ('Pending', 'Approved', 'Rejected', 'Withdrawn'))
            );

            CREATE TABLE IF NOT EXISTS od_proofs (
                id          INTEGER PRIMARY KEY,
                request_id  INTEGER NOT NULL REFERENCES od_requests(id) ON DELETE CASCADE,
                filename    TEXT NOT NULL,
                mime        TEXT NOT NULL,
                size        INTEGER NOT NULL,
                content     BLOB,              -- NULL once deleted (30 days after the decision)
                deleted_at  TEXT
            );

            CREATE TABLE IF NOT EXISTS allowed_teachers (
                staff_id  TEXT PRIMARY KEY,
                email     TEXT NOT NULL UNIQUE,
                full_name TEXT,
                added_at  TEXT NOT NULL,
                pin_salt  BLOB,
                pin_hash  BLOB
            );

            CREATE TABLE IF NOT EXISTS teacher_classes (
                staff_id TEXT NOT NULL REFERENCES allowed_teachers(staff_id) ON DELETE CASCADE,
                section  TEXT NOT NULL,     -- a section name, or * for all
                subject  TEXT NOT NULL,     -- a subject name, or * for all
                PRIMARY KEY (staff_id, section, subject)
            );

            CREATE TABLE IF NOT EXISTS student_accounts (
                roll          TEXT PRIMARY KEY REFERENCES students(roll) ON DELETE CASCADE,
                email         TEXT NOT NULL UNIQUE,
                department    TEXT NOT NULL,
                year          INTEGER NOT NULL,
                salt          BLOB NOT NULL,
                password_hash BLOB NOT NULL,
                created_at    TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS timetable (
                id         INTEGER PRIMARY KEY,
                section    TEXT NOT NULL REFERENCES sections(name) ON DELETE CASCADE,
                day        INTEGER NOT NULL CHECK (day BETWEEN 0 AND 6),  -- 0 = Monday
                start_time TEXT NOT NULL,                                 -- "09:00"
                end_time   TEXT NOT NULL,
                subject    TEXT NOT NULL REFERENCES subjects(name) ON DELETE CASCADE,
                room       TEXT NOT NULL DEFAULT '',
                UNIQUE (section, day, start_time, subject),
                CHECK (start_time < end_time)
            );

            CREATE TABLE IF NOT EXISTS history (
                id       INTEGER PRIMARY KEY,
                at       TEXT NOT NULL,
                staff_id TEXT,              -- who did it (kept even if they leave)
                action   TEXT NOT NULL,
                section  TEXT,
                subject  TEXT,
                date     TEXT,              -- the class date, if it is about a class
                roll     TEXT,
                details  TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS accuracy_runs (
                id            INTEGER PRIMARY KEY,
                at            TEXT NOT NULL,
                staff_id      TEXT,
                section       TEXT NOT NULL,
                faces         INTEGER NOT NULL,
                really_present INTEGER NOT NULL,
                correct       INTEGER NOT NULL,
                missed        INTEGER NOT NULL,
                wrong         INTEGER NOT NULL,
                threshold     REAL NOT NULL,
                seconds       REAL NOT NULL
            );
            """
        )
        _upgrade_old_database(conn)
        # Make sure there is always at least one subject and one section to choose.
        conn.execute("INSERT OR IGNORE INTO sections VALUES (?)", (DEFAULT_SECTION,))
        if conn.execute("SELECT COUNT(*) FROM subjects").fetchone()[0] == 0:
            conn.execute("INSERT INTO subjects VALUES (?)", (DEFAULT_SUBJECT,))
        # Teachers who were allowed BEFORE teacher classes existed keep full access,
        # so upgrading never locks anybody out.
        if "teacher_classes" not in tables and "allowed_teachers" in tables:
            conn.execute("INSERT INTO teacher_classes SELECT staff_id, '*', '*' "
                         "FROM allowed_teachers")


def _upgrade_old_database(conn):
    """Add the columns that older versions of SnapRoll did not have."""
    students = _columns(conn, "students")
    if "learned" not in students:
        conn.execute("ALTER TABLE students ADD COLUMN learned BLOB")
    if "section" not in students:
        conn.execute("ALTER TABLE students ADD COLUMN section TEXT NOT NULL DEFAULT 'General'")
    if "section" not in _columns(conn, "attendance"):
        conn.execute("ALTER TABLE attendance ADD COLUMN section TEXT NOT NULL DEFAULT 'General'")
        conn.execute("UPDATE attendance SET section = COALESCE((SELECT s.section FROM "
                     "students s WHERE s.roll = attendance.roll), 'General')")
    teachers = _columns(conn, "allowed_teachers")
    if "pin_hash" not in teachers:
        conn.execute("ALTER TABLE allowed_teachers ADD COLUMN pin_salt BLOB")
        conn.execute("ALTER TABLE allowed_teachers ADD COLUMN pin_hash BLOB")
    # The old timetable had no section. SQLite cannot change a UNIQUE rule, so the
    # table is rebuilt and the old classes are put in the General section.
    if "section" not in _columns(conn, "timetable"):
        conn.execute("INSERT OR IGNORE INTO sections VALUES (?)", (DEFAULT_SECTION,))
        conn.execute("ALTER TABLE timetable RENAME TO timetable_old")
        conn.execute("""
            CREATE TABLE timetable (
                id         INTEGER PRIMARY KEY,
                section    TEXT NOT NULL REFERENCES sections(name) ON DELETE CASCADE,
                day        INTEGER NOT NULL CHECK (day BETWEEN 0 AND 6),
                start_time TEXT NOT NULL,
                end_time   TEXT NOT NULL,
                subject    TEXT NOT NULL REFERENCES subjects(name) ON DELETE CASCADE,
                room       TEXT NOT NULL DEFAULT '',
                UNIQUE (section, day, start_time, subject),
                CHECK (start_time < end_time))""")
        conn.execute("""INSERT INTO timetable (id, section, day, start_time, end_time, subject, room)
                        SELECT id, 'General', day, start_time, end_time, subject, room
                        FROM timetable_old""")
        conn.execute("DROP TABLE timetable_old")


def _now():
    return datetime.now().isoformat(timespec="seconds")


# ------------------------------------------------------------------- history

def _log(conn, by, action, section=None, subject=None, date=None, roll=None, details=""):
    conn.execute(
        """INSERT INTO history (at, staff_id, action, section, subject, date, roll, details)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (_now(), by, action, section, subject, date, roll, details))


def add_history(by, action, section=None, subject=None, date=None, roll=None, details=""):
    """Write one line in the edit history."""
    with connect() as conn:
        _log(conn, by, action, section, subject, date, roll, details)


def get_history(limit=2000):
    """The newest history lines, with the teacher's name and the student's name."""
    query = """
        SELECT h.id, h.at, h.staff_id, COALESCE(NULLIF(t.full_name, ''), h.staff_id) AS teacher,
               h.action, h.section, h.subject, h.date, h.roll, s.name, h.details
        FROM history h
        LEFT JOIN allowed_teachers t ON t.staff_id = h.staff_id
        LEFT JOIN students s ON s.roll = h.roll
        ORDER BY h.id DESC LIMIT ?
    """
    with connect() as conn:
        return pd.read_sql_query(query, conn, params=(limit,))


# ---------------------------------------------------------------- embeddings
# SQLite cannot store a NumPy array directly, so we convert it to raw bytes.

def _to_bytes(embeddings):
    return np.asarray(embeddings, dtype=np.float32).tobytes()


def _from_bytes(blob):
    """Return an array with one row per registered photo, 512 columns."""
    return np.frombuffer(blob, dtype=np.float32).reshape(-1, EMBEDDING_SIZE)


# ------------------------------------------------------------------ sections

def get_sections():
    with connect() as conn:
        rows = conn.execute("SELECT name FROM sections ORDER BY name").fetchall()
    return [row[0] for row in rows]


def add_section(name, by=None):
    """Add a section. Raises ValueError if it already exists."""
    if name == ALL:
        raise ValueError("'*' cannot be a section name.")
    with connect() as conn:
        try:
            conn.execute("INSERT INTO sections VALUES (?)", (name,))
        except sqlite3.IntegrityError:
            raise ValueError(f"Section '{name}' already exists.") from None
        _log(conn, by, "Added section", section=name)


def delete_section(name, by=None):
    """Delete an EMPTY section, with its timetable and teacher classes."""
    with connect() as conn:
        if conn.execute("SELECT 1 FROM students WHERE section = ?", (name,)).fetchone():
            raise ValueError(f"Section '{name}' still has students. Move them first.")
        if conn.execute("SELECT COUNT(*) FROM sections").fetchone()[0] <= 1:
            raise ValueError("There must be at least one section.")
        conn.execute("DELETE FROM sections WHERE name = ?", (name,))
        conn.execute("DELETE FROM teacher_classes WHERE section = ?", (name,))
        _log(conn, by, "Deleted section", section=name)


# ------------------------------------------------------------------ students

def add_student(roll, name, embeddings, section=DEFAULT_SECTION, by=None):
    """Add a new student. Raises ValueError if the roll number is already used."""
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sections WHERE name = ?", (section,)).fetchone():
            raise ValueError(f"There is no section '{section}'.")
        try:
            conn.execute(
                """INSERT INTO students (roll, name, embedding, created_at, section)
                   VALUES (?, ?, ?, ?, ?)""",
                (roll, name, _to_bytes(embeddings), _now(), section),
            )
        except sqlite3.IntegrityError:
            raise ValueError(f"Roll number {roll} is already registered.") from None
        _log(conn, by, "Registered student", section=section, roll=roll,
             details=f"{len(np.atleast_2d(embeddings))} photo(s)")


def add_photos(roll, embeddings):
    """Add more face embeddings to a student who is already registered."""
    with connect() as conn:
        row = conn.execute(
            "SELECT embedding FROM students WHERE roll = ?", (roll,)
        ).fetchone()
        if row is None:
            raise ValueError(f"No student with roll number {roll}.")
        combined = np.vstack([_from_bytes(row[0]), np.asarray(embeddings)])
        conn.execute(
            "UPDATE students SET embedding = ? WHERE roll = ?",
            (_to_bytes(combined), roll),
        )


def get_students(sections=None):
    """
    Return a list of dicts: roll, name, section, embeddings, photos, learned, created_at.
    sections=None means every section, otherwise only students in these sections.
    `embeddings` has the registration photos AND the learned looks, so recognition
    uses both. `photos` and `learned` say how many of each there are.
    """
    with connect() as conn:
        rows = conn.execute(
            "SELECT roll, name, section, embedding, learned, created_at FROM students "
            "ORDER BY roll").fetchall()
    students = []
    for roll, name, section, registered, learned, created_at in rows:
        if sections is not None and section not in sections:
            continue
        registered = _from_bytes(registered)
        learned = _from_bytes(learned) if learned else np.empty((0, EMBEDDING_SIZE), np.float32)
        students.append({
            "roll": roll, "name": name, "section": section,
            "embeddings": np.vstack([registered, learned]),
            "photos": len(registered), "learned": len(learned), "created_at": created_at,
        })
    return students


def move_student(roll, section, by=None):
    """Move a student to another section. Their old attendance stays as it was."""
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sections WHERE name = ?", (section,)).fetchone():
            raise ValueError(f"There is no section '{section}'.")
        old = conn.execute("SELECT section FROM students WHERE roll = ?", (roll,)).fetchone()
        if old is None:
            raise ValueError(f"No student with roll number {roll}.")
        conn.execute("UPDATE students SET section = ? WHERE roll = ?", (section, roll))
        _log(conn, by, "Moved student", section=section, roll=roll,
             details=f"{old[0]} → {section}")


def add_learned(roll, embeddings):
    """Add looks learned from a class photo. Only the newest MAX_LEARNED are kept."""
    with connect() as conn:
        row = conn.execute("SELECT learned FROM students WHERE roll = ?", (roll,)).fetchone()
        if row is None:
            return  # the student was deleted meanwhile
        old = _from_bytes(row[0]) if row[0] else np.empty((0, EMBEDDING_SIZE), np.float32)
        combined = np.vstack([old, np.asarray(embeddings, dtype=np.float32)])[-MAX_LEARNED:]
        conn.execute("UPDATE students SET learned = ? WHERE roll = ?",
                     (_to_bytes(combined), roll))


def clear_learned(roll, by=None):
    """Forget every learned look of a student (the registration photos stay)."""
    with connect() as conn:
        conn.execute("UPDATE students SET learned = NULL WHERE roll = ?", (roll,))
        _log(conn, by, "Forgot learned looks", section=_section_of(conn, roll), roll=roll)


def delete_student(roll, by=None):
    """Delete a student, their face data and their attendance records."""
    with connect() as conn:
        row = conn.execute("SELECT name, section FROM students WHERE roll = ?", (roll,)).fetchone()
        conn.execute("DELETE FROM students WHERE roll = ?", (roll,))
        if row:
            _log(conn, by, "Deleted student", section=row[1], roll=roll,
                 details=f"{row[0]}, with face data and attendance")


def _section_of(conn, roll):
    row = conn.execute("SELECT section FROM students WHERE roll = ?", (roll,)).fetchone()
    return row[0] if row else None


# ---------------------------------------------------------- student accounts

def get_student(roll):
    """Return {"roll", "name", "section"} of a registered student, or None."""
    with connect() as conn:
        row = conn.execute("SELECT roll, name, section FROM students WHERE roll = ?",
                           (roll,)).fetchone()
    return {"roll": row[0], "name": row[1], "section": row[2]} if row else None


def add_student_account(roll, email, department, year, salt, password_hash):
    """Save a student's login. Raises ValueError if the roll or email already has one."""
    with connect() as conn:
        try:
            conn.execute("INSERT INTO student_accounts VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (roll, email, department, year, salt, password_hash, _now()))
        except sqlite3.IntegrityError as error:
            if "email" in str(error):
                raise ValueError("This email already has an account.") from None
            raise ValueError("This roll number already has an account. "
                             "Please sign in instead.") from None


def get_student_account(roll):
    """The student's login and details (with their name and section), or None."""
    with connect() as conn:
        conn.row_factory = sqlite3.Row      # lets us read columns by name
        row = conn.execute(
            """SELECT a.*, s.name, s.section FROM student_accounts a
               JOIN students s ON s.roll = a.roll WHERE a.roll = ?""", (roll,)).fetchone()
    return dict(row) if row else None


def get_student_emails(rolls):
    """{roll: email} for the students in `rolls` who have created an account."""
    with connect() as conn:
        rows = conn.execute("SELECT roll, email FROM student_accounts").fetchall()
    wanted = set(rolls)
    return {roll: email for roll, email in rows if roll in wanted}


def update_student_password(roll, salt, password_hash):
    with connect() as conn:
        changed = conn.execute(
            "UPDATE student_accounts SET salt = ?, password_hash = ? WHERE roll = ?",
            (salt, password_hash, roll)).rowcount
    if changed == 0:
        raise ValueError(f"Roll number {roll} has no account.")


def delete_student_account(roll, by=None):
    """Remove only the login. The student can then create a new account."""
    with connect() as conn:
        conn.execute("DELETE FROM student_accounts WHERE roll = ?", (roll,))
        _log(conn, by, "Removed student login", section=_section_of(conn, roll), roll=roll)


# ----------------------------------------------------------------- timetable

def add_timetable_class(section, day, start_time, end_time, subject, room):
    with connect() as conn:
        try:
            conn.execute(
                """INSERT INTO timetable (section, day, start_time, end_time, subject, room)
                   VALUES (?, ?, ?, ?, ?, ?)""", (section, day, start_time, end_time, subject, room))
        except sqlite3.IntegrityError:
            raise ValueError("This subject is already in this section's timetable "
                             "at that time.") from None


def get_timetable(section=None):
    """The weekly timetable (of one section, or all), Monday first, then by time."""
    with connect() as conn:
        return pd.read_sql_query(
            "SELECT * FROM timetable WHERE ? IS NULL OR section = ? "
            "ORDER BY section, day, start_time, subject", conn, params=(section, section))


def delete_timetable_classes(ids):
    with connect() as conn:
        conn.executemany("DELETE FROM timetable WHERE id = ?", [(int(i),) for i in ids])


# ---------------------------------------------------------- allowed teachers

def allow_teacher(staff_id, email, full_name=""):
    """Put a teacher on the allowed list, or update their email/name if already there."""
    with connect() as conn:
        try:
            conn.execute(
                """INSERT INTO allowed_teachers (staff_id, email, full_name, added_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT (staff_id)
                   DO UPDATE SET email = excluded.email, full_name = excluded.full_name""",
                (staff_id, email, full_name, _now()))
        except sqlite3.IntegrityError:
            raise ValueError(f"{email} is already on the list with another staff ID.") from None


def remove_allowed_teacher(staff_id):
    """Take a teacher off the list. Returns False if they were not on it."""
    with connect() as conn:
        return conn.execute("DELETE FROM allowed_teachers WHERE staff_id = ?",
                            (staff_id,)).rowcount > 0


def get_allowed_teachers():
    """The whole allowed list, with whether a PIN is set."""
    with connect() as conn:
        return pd.read_sql_query(
            "SELECT staff_id, email, full_name, added_at, pin_hash IS NOT NULL AS has_pin "
            "FROM allowed_teachers ORDER BY staff_id", conn)


def has_allowed_teachers():
    with connect() as conn:
        return conn.execute("SELECT 1 FROM allowed_teachers LIMIT 1").fetchone() is not None


def get_allowed_teacher(staff_id):
    """Return {"staff_id", "email", "full_name"} if the teacher is on the list, else None."""
    with connect() as conn:
        row = conn.execute(
            "SELECT staff_id, email, full_name FROM allowed_teachers WHERE staff_id = ?",
            (staff_id,)).fetchone()
    return {"staff_id": row[0], "email": row[1], "full_name": row[2]} if row else None


def is_allowed(staff_id, email):
    """True if this teacher ID AND this email are on the same row of the list."""
    with connect() as conn:
        return conn.execute(
            "SELECT 1 FROM allowed_teachers WHERE staff_id = ? AND email = ?",
            (staff_id, email)).fetchone() is not None


def get_teacher_pin(staff_id):
    """(salt, hash) of the teacher's PIN, or None if they have not made one yet."""
    with connect() as conn:
        row = conn.execute("SELECT pin_salt, pin_hash FROM allowed_teachers WHERE staff_id = ?",
                           (staff_id,)).fetchone()
    return (row[0], row[1]) if row and row[1] else None


def set_teacher_pin(staff_id, salt, pin_hash):
    """Save a PIN hash. salt=None and pin_hash=None removes the PIN (admin reset)."""
    with connect() as conn:
        return conn.execute(
            "UPDATE allowed_teachers SET pin_salt = ?, pin_hash = ? WHERE staff_id = ?",
            (salt, pin_hash, staff_id)).rowcount > 0


# ----------------------------------------------------------- teacher classes

def assign_class(staff_id, section, subject):
    """Let a teacher see and change one section + subject ("*" = all)."""
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM allowed_teachers WHERE staff_id = ?",
                            (staff_id,)).fetchone():
            raise ValueError(f"{staff_id} is not on the allowed teachers list.")
        if section != ALL and not conn.execute("SELECT 1 FROM sections WHERE name = ?",
                                               (section,)).fetchone():
            raise ValueError(f"There is no section '{section}'. Teachers with full access "
                             "can add it in Manage Students.")
        if subject != ALL and not conn.execute("SELECT 1 FROM subjects WHERE name = ?",
                                               (subject,)).fetchone():
            raise ValueError(f"There is no subject '{subject}'.")
        conn.execute("INSERT OR IGNORE INTO teacher_classes VALUES (?, ?, ?)",
                     (staff_id, section, subject))


def unassign_class(staff_id, section, subject):
    with connect() as conn:
        return conn.execute(
            "DELETE FROM teacher_classes WHERE staff_id = ? AND section = ? AND subject = ?",
            (staff_id, section, subject)).rowcount > 0


def get_teacher_classes(staff_id=None):
    """The rows of teacher_classes, exactly as given (with the * in them)."""
    with connect() as conn:
        return pd.read_sql_query(
            "SELECT staff_id, section, subject FROM teacher_classes "
            "WHERE ? IS NULL OR staff_id = ? ORDER BY staff_id, section, subject",
            conn, params=(staff_id, staff_id))


def has_full_access(staff_id):
    with connect() as conn:
        return conn.execute(
            "SELECT 1 FROM teacher_classes WHERE staff_id = ? AND section = '*' AND subject = '*'",
            (staff_id,)).fetchone() is not None


def allowed_pairs(staff_id):
    """Every (section, subject) the teacher may use, with the * worked out."""
    sections, subjects = get_sections(), get_subjects()
    pairs = set()
    for row in get_teacher_classes(staff_id).itertuples():
        for section in (sections if row.section == ALL else [row.section]):
            for subject in (subjects if row.subject == ALL else [row.subject]):
                pairs.add((section, subject))
    return sorted(pairs)


def advisor_sections(staff_id):
    """
    Sections where the teacher has EVERY subject (subject "*"). They look after these
    students: OD, adding photos, logins and deleting.
    """
    sections = get_sections()
    result = set()
    for row in get_teacher_classes(staff_id).itertuples():
        if row.subject == ALL:
            result.update(sections if row.section == ALL else [row.section])
    return sorted(s for s in result if s in sections)


# ------------------------------------------------------------------ subjects

def get_subjects():
    with connect() as conn:
        rows = conn.execute("SELECT name FROM subjects ORDER BY name").fetchall()
    return [row[0] for row in rows]


def add_subject(name, by=None):
    """Add a subject. Raises ValueError if it already exists."""
    if name == ALL:
        raise ValueError("'*' cannot be a subject name.")
    with connect() as conn:
        try:
            conn.execute("INSERT INTO subjects VALUES (?)", (name,))
        except sqlite3.IntegrityError:
            raise ValueError(f"Subject '{name}' already exists.") from None
        _log(conn, by, "Added subject", subject=name)


# ------------------------------------------------------------- on duty (OD)

# The attendance table only says who was in the room. This query adds the OD:
# an absent student who has OD on that date gets the status 'OD' instead.
# Nothing is overwritten, so removing an OD brings the original 'Absent' back.
ATTENDANCE_WITH_OD = """
    SELECT a.roll, a.section, a.subject, a.date, a.marked_at,
           CASE WHEN a.status = 'Absent' AND EXISTS (
                    SELECT 1 FROM on_duty o
                    WHERE o.roll = a.roll AND a.date BETWEEN o.start_date AND o.end_date)
                THEN 'OD' ELSE a.status END AS status
    FROM attendance a
"""


def add_on_duty(rolls, start_date, end_date, event, by=None):
    """Give OD to several students. Both dates are included (YYYY-MM-DD)."""
    with connect() as conn:
        conn.executemany(
            """
            INSERT INTO on_duty (roll, start_date, end_date, event) VALUES (?, ?, ?, ?)
            ON CONFLICT (roll, start_date, end_date) DO UPDATE SET event = excluded.event
            """,
            [(roll, start_date, end_date, event) for roll in rolls],
        )
        for roll in rolls:
            _log(conn, by, "Gave OD", section=_section_of(conn, roll), roll=roll,
                 details=f"{event}, {start_date} to {end_date}")


def get_on_duty(sections=None):
    """Every OD (of students in these sections) as a table, newest first."""
    query = """
        SELECT o.id, o.roll, s.name, s.section, o.event, o.start_date, o.end_date
        FROM on_duty o JOIN students s ON s.roll = o.roll
        ORDER BY o.start_date DESC, o.event, o.roll
    """
    with connect() as conn:
        table = pd.read_sql_query(query, conn)
    if sections is not None:
        table = table[table["section"].isin(sections)].reset_index(drop=True)
    return table


# -------------------------------------------------------- OD requests
# Students ask for OD with a letter and proofs. The class advisor approves (which
# gives the OD) or rejects it. Proof files are deleted PROOF_DAYS after the
# decision; the letter, the decision and the file names stay.

PROOF_DAYS = 30
MAX_PENDING_REQUESTS = 5


def add_od_request(roll, event, organiser, venue, start_date, end_date, reason, letter, proofs):
    """Save a request. `proofs` is a list of (filename, mime, bytes). Returns its id."""
    with connect() as conn:
        section = _section_of(conn, roll)
        if section is None:
            raise ValueError("You are not registered.")
        waiting = conn.execute("SELECT COUNT(*) FROM od_requests WHERE roll = ? AND status = "
                               "'Pending'", (roll,)).fetchone()[0]
        if waiting >= MAX_PENDING_REQUESTS:
            raise ValueError(f"You already have {waiting} requests waiting. Wait for a decision "
                             "or withdraw one first.")
        if conn.execute("""SELECT 1 FROM od_requests WHERE roll = ? AND status = 'Pending'
                           AND start_date <= ? AND end_date >= ?""",
                        (roll, end_date, start_date)).fetchone():
            raise ValueError("You already have a waiting request for some of these dates.")
        cursor = conn.execute(
            """INSERT INTO od_requests (roll, section, event, organiser, venue, start_date,
                   end_date, reason, letter, submitted_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (roll, section, event, organiser, venue, start_date, end_date, reason, letter,
             _now()))
        request_id = cursor.lastrowid
        conn.executemany(
            "INSERT INTO od_proofs (request_id, filename, mime, size, content) "
            "VALUES (?, ?, ?, ?, ?)",
            [(request_id, name, mime, len(content), content) for name, mime, content in proofs])
        _log(conn, None, "Requested OD", section=section, roll=roll,
             details=f"by the student: {event}, {start_date} to {end_date}, "
                     f"{len(proofs)} proof(s)")
        return request_id


def get_od_requests(roll=None, sections=None, status=None):
    """Requests (newest first) as a list of dicts, each with its proofs (without content)."""
    purge_old_proofs()
    with connect() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """SELECT r.*, s.name, s.section AS section_now,
                      COALESCE(NULLIF(t.full_name, ''), r.decided_by) AS decided_by_name
               FROM od_requests r JOIN students s ON s.roll = r.roll
               LEFT JOIN allowed_teachers t ON t.staff_id = r.decided_by
               WHERE (? IS NULL OR r.roll = ?) AND (? IS NULL OR r.status = ?)
               ORDER BY r.id DESC""", (roll, roll, status, status)).fetchall()
        proofs = conn.execute(
            "SELECT id, request_id, filename, mime, size, content IS NOT NULL AS available "
            "FROM od_proofs ORDER BY id").fetchall()
    by_request = {}
    for proof in proofs:
        by_request.setdefault(proof["request_id"], []).append(
            {"id": proof["id"], "filename": proof["filename"], "mime": proof["mime"],
             "size": proof["size"], "available": bool(proof["available"])})
    result = []
    for row in rows:
        if sections is not None and row["section_now"] not in sections:
            continue
        item = dict(row)
        item["proofs"] = by_request.get(row["id"], [])
        result.append(item)
    return result


def get_od_proof(proof_id):
    """One proof file with its request's roll and section, or None."""
    with connect() as conn:
        row = conn.execute(
            """SELECT p.filename, p.mime, p.content, r.roll, s.section
               FROM od_proofs p JOIN od_requests r ON r.id = p.request_id
               JOIN students s ON s.roll = r.roll WHERE p.id = ?""",
            (proof_id,)).fetchone()
    if row is None:
        return None
    return dict(zip(("filename", "mime", "content", "roll", "section"), row))


def decide_od_request(request_id, approve, by, note=""):
    """Approve (gives the OD) or reject a waiting request. Returns the request."""
    with connect() as conn:
        row = conn.execute("SELECT r.roll, s.section, r.event, r.start_date, r.end_date, r.status "
                           "FROM od_requests r JOIN students s ON s.roll = r.roll WHERE r.id = ?",
                           (request_id,)).fetchone()
        if row is None:
            raise ValueError("This request no longer exists.")
        roll, section, event, start, end, status = row
        if status != "Pending":
            raise ValueError(f"This request was already {status.lower()}.")
        conn.execute("UPDATE od_requests SET status = ?, decided_at = ?, decided_by = ?, "
                     "teacher_note = ? WHERE id = ?",
                     ("Approved" if approve else "Rejected", _now(), by, note, request_id))
        _log(conn, by, "Approved OD request" if approve else "Rejected OD request",
             section=section, roll=roll,
             details=f"{event}, {start} to {end}" + (f". Note: {note}" if note else ""))
    if approve:
        add_on_duty([roll], start, end, event, by=by)
    return {"roll": roll, "event": event, "start_date": start, "end_date": end}


def withdraw_od_request(request_id, roll):
    """A student takes back their own waiting request."""
    with connect() as conn:
        changed = conn.execute(
            "UPDATE od_requests SET status = 'Withdrawn', decided_at = ? "
            "WHERE id = ? AND roll = ? AND status = 'Pending'",
            (_now(), request_id, roll)).rowcount
        if not changed:
            raise ValueError("Only your own waiting requests can be withdrawn.")
        _log(conn, None, "Withdrew OD request", section=_section_of(conn, roll), roll=roll,
             details="by the student")


def purge_old_proofs(days=PROOF_DAYS):
    """Delete proof files of requests decided more than `days` days ago. Returns how many."""
    cutoff = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    with connect() as conn:
        return conn.execute(
            """UPDATE od_proofs SET content = NULL, deleted_at = ?
               WHERE content IS NOT NULL AND request_id IN (
                   SELECT id FROM od_requests WHERE decided_at IS NOT NULL AND decided_at < ?)""",
            (_now(), cutoff)).rowcount


def get_on_duty_events(date):
    """Who has OD on one date, like {"101": "Football match"}."""
    with connect() as conn:
        return dict(conn.execute(
            "SELECT roll, event FROM on_duty WHERE ? BETWEEN start_date AND end_date",
            (date,)).fetchall())


def delete_on_duty(ids, by=None):
    with connect() as conn:
        for i in ids:
            row = conn.execute("SELECT roll, event, start_date, end_date FROM on_duty "
                               "WHERE id = ?", (int(i),)).fetchone()
            if row:
                conn.execute("DELETE FROM on_duty WHERE id = ?", (int(i),))
                _log(conn, by, "Removed OD", section=_section_of(conn, row[0]), roll=row[0],
                     details=f"{row[1]}, {row[2]} to {row[3]}")


# ---------------------------------------------------------------- attendance

def save_attendance(section, subject, date, status_by_roll, by=None):
    """
    Save one class. `status_by_roll` looks like {"101": "Present", "102": "Absent"}.
    Saving the same subject and date again REPLACES the earlier status, and every
    change is written in the history (old status → new status).
    """
    marked_at = _now()
    with connect() as conn:
        before = dict(conn.execute(
            "SELECT roll, status FROM attendance WHERE section = ? AND subject = ? AND date = ?",
            (section, subject, date)).fetchall())
        conn.executemany(
            """
            INSERT INTO attendance (roll, subject, date, status, marked_at, section)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (roll, subject, date)
            DO UPDATE SET status = excluded.status, marked_at = excluded.marked_at,
                          section = excluded.section
            """,
            [(roll, subject, date, status, marked_at, section)
             for roll, status in status_by_roll.items()],
        )
        if not before:
            present = sum(s == "Present" for s in status_by_roll.values())
            _log(conn, by, "Took attendance", section, subject, date,
                 details=f"{present} present, {len(status_by_roll) - present} absent")
            return
        for roll, status in status_by_roll.items():
            if before.get(roll) != status:
                _log(conn, by, "Changed attendance", section, subject, date, roll,
                     details=f"{before.get(roll, 'not marked')} → {status}")


def delete_class(section, subject, date, by=None):
    """Delete the attendance of one class, e.g. if it was saved under the wrong subject."""
    with connect() as conn:
        deleted = conn.execute(
            "DELETE FROM attendance WHERE section = ? AND subject = ? AND date = ?",
            (section, subject, date)).rowcount
        _log(conn, by, "Deleted class", section, subject, date,
             details=f"{deleted} record(s) deleted")


def attendance_exists(section, subject, date):
    """True if attendance was already saved for this section + subject on this date."""
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM attendance WHERE section = ? AND subject = ? AND date = ? LIMIT 1",
            (section, subject, date),
        ).fetchone()
    return row is not None


def get_attendance(section=None, subject=None):
    """
    Attendance records as a table. None means every section / every subject.
    The status is 'Present', 'Absent' or 'OD'.
    """
    query = f"""
        SELECT a.date, a.section, a.subject, a.roll, s.name, a.status, a.marked_at
        FROM ({ATTENDANCE_WITH_OD}) a JOIN students s ON s.roll = a.roll
        WHERE (? IS NULL OR a.section = ?) AND (? IS NULL OR a.subject = ?)
        ORDER BY a.date DESC, a.section, a.subject, a.roll
    """
    with connect() as conn:
        return pd.read_sql_query(query, conn, params=(section, section, subject, subject))


def get_summary(section, subjects=None):
    """
    One row per student of a section: classes held, attended, on OD, percentage.
    subjects=None means every subject, otherwise only these subjects.
    OD counts as attended in the percentage.
    A student with no classes yet has an empty percentage (not 0%), so new
    students are not wrongly listed as below 75%.
    """
    subjects = list(subjects) if subjects is not None else None
    subject_rule = ""
    if subjects is not None:
        # One ? per subject. An empty list matches nothing.
        subject_rule = (f"AND a.subject IN ({', '.join('?' * len(subjects))})"
                        if subjects else "AND 0")
    query = f"""
        SELECT s.roll, s.name,
               COUNT(a.date) AS classes,
               COALESCE(SUM(a.status = 'Present'), 0) AS present,
               COALESCE(SUM(a.status = 'OD'), 0) AS od,
               ROUND(100.0 * SUM(a.status IN ('Present', 'OD')) / COUNT(a.date), 1) AS percentage
        FROM students s
        LEFT JOIN ({ATTENDANCE_WITH_OD}) a
               ON a.roll = s.roll AND a.section = s.section {subject_rule}
        WHERE s.section = ?
        GROUP BY s.roll, s.name
        ORDER BY s.roll
    """
    with connect() as conn:
        return pd.read_sql_query(query, conn, params=(*(subjects or []), section))


# ------------------------------------------------------------ accuracy runs

def add_accuracy_run(staff_id, section, faces, really_present, correct, missed, wrong,
                     threshold, seconds):
    with connect() as conn:
        conn.execute(
            """INSERT INTO accuracy_runs (at, staff_id, section, faces, really_present,
                   correct, missed, wrong, threshold, seconds)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (_now(), staff_id, section, faces, really_present, correct, missed, wrong,
             threshold, seconds))


def get_accuracy_runs():
    with connect() as conn:
        return pd.read_sql_query(
            """SELECT r.*, COALESCE(NULLIF(t.full_name, ''), r.staff_id) AS teacher
               FROM accuracy_runs r LEFT JOIN allowed_teachers t ON t.staff_id = r.staff_id
               ORDER BY r.id DESC""", conn)


# -------------------------------------------------------- backup and restore

def backup_to(path):
    """Copy the whole database into a new file, safely, even while the app runs."""
    with connect() as source, connect(path) as target:
        source.backup(target)


def check_backup(path):
    """Raise ValueError if the file is not a healthy SnapRoll database."""
    try:
        with connect(path) as conn:
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("The backup file is damaged.")
            tables = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            missing = REQUIRED_TABLES - tables
            if missing:
                raise ValueError("This is not a SnapRoll backup (missing: "
                                 + ", ".join(sorted(missing)) + ").")
            students = conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]
            teachers = conn.execute("SELECT COUNT(*) FROM allowed_teachers").fetchone()[0]
    except sqlite3.DatabaseError:
        raise ValueError("This file is not a database.") from None
    if teachers == 0:
        raise ValueError("This backup has no allowed teachers, so nobody could sign in.")
    return {"students": students, "teachers": teachers}


def restore_from(path):
    """Replace the whole database with a backup (check it with check_backup first)."""
    with connect(path) as source, connect() as target:
        source.backup(target)
    init_db()   # upgrades backups made by older versions of SnapRoll
