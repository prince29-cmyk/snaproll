"""
demo_data.py - builds demo.db, a separate database full of SAMPLE data for demos.

The front page has a "Try the demo" button. It signs you in to demo.db instead of
the real attendance.db, so the dashboard, history and alerts look full on stage
while your real students and attendance are never touched.

Everything in demo.db is made up:
  - 2 sections with 15 students each (made-up names)
  - their face data is RANDOM numbers, not real faces. So the demo students can
    never be found in a photo. To show a live scan in the demo, register yourself
    in demo mode first.
  - a weekly timetable and about 4 weeks of attendance, with a few students below 75%
  - one OD event, and the edit history that all of this creates

The data is rebuilt every day, so the dates always look fresh. You can also
rebuild it by hand:  python demo_data.py
"""

import os
import random
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np

import auth
import database as db

DEMO_PATH = Path(__file__).with_name("demo.db")

DEMO_TEACHER = "DEMO01"           # full access
DEMO_JAVA_TEACHER = "DEMO02"      # only Java, to show the per-teacher rights
DEMO_PASSWORD = "Demo@Student1"   # password of the demo student accounts
WEEKS = 4

SECTIONS = {
    "CSE-A 2nd year": [
        "Aarav Kumar", "Diya Sharma", "Rohan Iyer", "Sneha Reddy", "Karthik Raj",
        "Ananya Nair", "Vikram Singh", "Meera Pillai", "Arjun Das", "Priya Menon",
        "Rahul Verma", "Kavya Krishnan", "Siddharth Rao", "Ishita Gupta", "Naveen Joseph",
    ],
    "CSE-B 2nd year": [
        "Aditi Joshi", "Harish Babu", "Lakshmi Prasad", "Manoj Kumar", "Nithya Suresh",
        "Pranav Bhat", "Riya Thomas", "Sanjay Murthy", "Tanvi Kapoor", "Varun Shetty",
        "Yamini Devi", "Gokul Anand", "Fathima Begum", "Deepak Mohan", "Swetha Ravi",
    ],
}
ROLL_START = {"CSE-A 2nd year": 2301, "CSE-B 2nd year": 2401}
SUBJECTS = ["Java", "Python", "C Programming", "Data Structures", "DBMS", "UI/UX"]
SLOTS = [("09:00", "09:50"), ("10:00", "10:50"), ("11:10", "12:00"), ("14:00", "14:50")]
ROOMS = {"CSE-A 2nd year": "Room 204", "CSE-B 2nd year": "Room 206"}

# The first student of each section gets a demo login. Their attendance is set
# close to 75%, so the "Can I skip?" page is interesting to show.
DEMO_STUDENTS = ["CSE2301", "CSE2401"]


def roll_numbers(section):
    return [f"CSE{ROLL_START[section] + i}" for i in range(len(SECTIONS[section]))]


def is_fresh(path=None):
    """True if demo.db exists and was built today."""
    path = path or DEMO_PATH
    return (path.exists()
            and date.fromtimestamp(path.stat().st_mtime) == date.today())


def build(path=None, seed=7):
    """Make a new demo.db. It is built in a temporary file first, then swapped in."""
    path = path or DEMO_PATH
    rng = random.Random(seed)
    numbers = np.random.default_rng(seed)
    building = path.with_name(path.stem + "_building.db")
    building.unlink(missing_ok=True)

    with db.using(building):
        db.init_db()
        db.allow_teacher(DEMO_TEACHER, "demo.teacher@snaproll.demo", "Demo Teacher")
        db.assign_class(DEMO_TEACHER, db.ALL, db.ALL)
        db.allow_teacher(DEMO_JAVA_TEACHER, "java.teacher@snaproll.demo", "Ms. Kavitha (Java)")
        for subject in SUBJECTS:
            if subject not in db.get_subjects():
                db.add_subject(subject, by=DEMO_TEACHER)

        for section, names in SECTIONS.items():
            db.add_section(section, by=DEMO_TEACHER)
            db.assign_class(DEMO_JAVA_TEACHER, section, "Java")
            for roll, name in zip(roll_numbers(section), names):
                # Random numbers instead of a real face. Never matches anybody.
                fake_face = numbers.normal(size=(1, db.EMBEDDING_SIZE)).astype(np.float32)
                db.add_student(roll, name, fake_face, section, by=DEMO_TEACHER)
            _add_timetable(section, rng)

        for roll, section in zip(DEMO_STUDENTS, SECTIONS):
            name = SECTIONS[section][0]
            auth.create_student_account(roll, name, f"{name.split()[0].lower()}@snaproll.demo",
                                        "CSE", 2, DEMO_PASSWORD)

        # A sports event a week ago: two students of CSE-A were on duty.
        event_day = _last_weekday(date.today() - timedelta(days=7))
        db.add_on_duty(["CSE2305", "CSE2309"], event_day.isoformat(), event_day.isoformat(),
                       "Inter-college cricket", by=DEMO_TEACHER)

        _add_attendance(rng)

    os.replace(building, path)


def _last_weekday(day):
    while day.weekday() > 4:
        day -= timedelta(days=1)
    return day


def _add_timetable(section, rng):
    """Monday to Friday, 4 different subjects a day."""
    for day in range(5):
        for (start, end), subject in zip(SLOTS, rng.sample(SUBJECTS, len(SLOTS))):
            db.add_timetable_class(section, day, start, end, subject, ROOMS[section])


def _how_regular(rng, section):
    """The chance that each student comes to a class."""
    chance = {}
    for number, roll in enumerate(roll_numbers(section)):
        if roll in DEMO_STUDENTS:
            chance[roll] = 0.80               # just above the limit
        elif number % 5 == 3:
            chance[roll] = rng.uniform(0.55, 0.70)   # a few below 75%
        else:
            chance[roll] = rng.uniform(0.82, 0.98)
    return chance


def _slipping(section):
    """Two students per section who came often, then stopped in the last 2 weeks
    (so the dashboard's "attendance is falling" warning has something to show)."""
    return {roll for number, roll in enumerate(roll_numbers(section)) if number % 7 == 5}


def _add_attendance(rng):
    """Every class of the last few weeks that has already finished."""
    now = datetime.now()
    for section in SECTIONS:
        chance = _how_regular(rng, section)
        slipping = _slipping(section)
        timetable = db.get_timetable(section)
        for back in range(WEEKS * 7, -1, -1):
            day = now.date() - timedelta(days=back)
            for lesson in timetable[timetable["day"] == day.weekday()].itertuples():
                if back == 0 and lesson.end_time > f"{now:%H:%M}":
                    continue                  # this class has not finished yet
                status = {roll: "Present" if rng.random() < (
                              0.45 if roll in slipping and back < 14 else p) else "Absent"
                          for roll, p in chance.items()}
                teacher = DEMO_JAVA_TEACHER if lesson.subject == "Java" else DEMO_TEACHER
                db.save_attendance(section, lesson.subject, day.isoformat(), status, by=teacher)

    # One correction, so the Edit History also shows a change.
    records = db.get_attendance("CSE-A 2nd year")
    absent = records[records["status"] == "Absent"]
    if len(absent):
        first = absent.iloc[0]
        db.save_attendance(first["section"], first["subject"], first["date"],
                           {first["roll"]: "Present"}, by=DEMO_TEACHER)


if __name__ == "__main__":
    build()
    with db.using(DEMO_PATH):
        print(f"Built {DEMO_PATH.name}: {len(db.get_students())} students, "
              f"{len(db.get_attendance())} attendance records.")
