"""
app.py - the web page (Streamlit).

Start it with:  streamlit run app.py

Each page_... function below draws one page. Face work is done in
face_engine.py, all saving/loading in database.py, signing in in auth.py and
email alerts in emailer.py.

Two kinds of users:
  teachers - sign in with email + teacher ID (from the allowed list) + their PIN.
             Each teacher only sees the sections + subjects the admin gave them.
  students - create their own account and only SEE their attendance and upcoming classes
"""

import os
import tempfile
import time as clock
from datetime import date, datetime, time, timedelta
from pathlib import Path

import altair as alt
import cv2
import numpy as np
import pandas as pd
import streamlit as st

import auth
import database as db
import demo_data
import emailer

LOW_ATTENDANCE = 75  # percent

# Same value as face_engine.DEFAULT_THRESHOLD. Written here because importing
# face_engine takes about 10 seconds, and the slider is shown before that.
MATCH_DEFAULT = 0.40

# A teacher can scan up to this many photos of one class (left side, right side, back).
MAX_PHOTOS = 3

# Copies of the database made just before a backup is restored.
BACKUP_FOLDER = Path(__file__).with_name("backups")

# Colours (dark & emerald theme). The card colours are dark enough for white text.
EMERALD, SKY, PURPLE, AMBER, ROSE = "#047857", "#0369A1", "#6D28D9", "#B45309", "#BE123C"
BANNER = "linear-gradient(110deg, #064E3B, #047857 55%, #0F766E)"
CARD_BG, CARD_BORDER, MUTED = "#13201B", "#1F3A30", "#A7C4B5"
CHART_BAR, CHART_LIMIT = "#34D399", "#FB7185"   # bright, so they show on dark

st.set_page_config(page_title="SnapRoll", page_icon="🎓", layout="wide")


@st.cache_resource(show_spinner="Starting the face engine...")
def get_engine():
    """Load face_engine only when a page needs it, so the app opens quickly."""
    import face_engine
    return face_engine


# ==================================================================== Design

def banner(title, subtitle):
    """Colourful heading at the top of a page. Only pass fixed text, never user input."""
    st.markdown(
        f"""<div style="background:{BANNER};color:white;
        padding:1.3rem 1.6rem;border-radius:16px;margin-bottom:1rem">
        <div style="font-size:1.9rem;font-weight:700">{title}</div>
        <div style="font-size:1rem">{subtitle}</div></div>""",
        unsafe_allow_html=True,
    )


def number_cards(cards):
    """Show a row of coloured cards. `cards` is a list of (label, value, colour)."""
    for column, (label, value, colour) in zip(st.columns(len(cards)), cards):
        column.markdown(
            f"""<div style="background:{colour};color:white;padding:0.9rem 1.1rem;
            border-radius:14px;margin-bottom:0.8rem">
            <div style="font-size:0.95rem">{label}</div>
            <div style="font-size:1.9rem;font-weight:700">{value}</div></div>""",
            unsafe_allow_html=True,
        )


def percent_chart(data, column, title, horizontal=False):
    """Bar chart of attendance % with a dashed line at the minimum attendance."""
    percent = alt.X if horizontal else alt.Y
    category = alt.Y if horizontal else alt.X
    value_axis = percent("percentage:Q", title="Attendance %", scale=alt.Scale(domain=[0, 100]),
                         axis=alt.Axis(values=[0, 25, 50, 75, 100]))
    name_axis = category(f"{column}:N", title=None, axis=alt.Axis(labelAngle=0))
    bars = alt.Chart(data).mark_bar(color=CHART_BAR, size=24, cornerRadiusEnd=4).encode(
        value_axis, name_axis,
        tooltip=[alt.Tooltip(f"{column}:N", title=title),
                 alt.Tooltip("percentage:Q", title="Attendance %", format=".1f")],
    )
    limit = alt.Chart(pd.DataFrame({"limit": [LOW_ATTENDANCE]})).mark_rule(
        color=CHART_LIMIT, strokeDash=[6, 4], strokeWidth=2
    ).encode(percent("limit:Q"), tooltip=alt.value(f"Minimum: {LOW_ATTENDANCE}%"))
    # Step gives every horizontal bar its own 44 pixels, so bars never overlap.
    height = alt.Step(44) if horizontal else 300
    st.altair_chart((bars + limit).properties(height=height))
    st.caption(f"The dashed line is the {LOW_ATTENDANCE}% minimum.")


def percent_attended(records, column):
    """Attendance % for each value of a column, e.g. for each date or each subject."""
    # Present and OD both count as attended, so only "Absent" lowers the percentage.
    attended = (records["status"] != "Absent").groupby(records[column]).mean() * 100
    return attended.rename("percentage").reset_index()


def attendance_advice(present, classes):
    """
    Explain how far a student is above or below the minimum attendance.
    `present` must include the classes on OD.
    """
    if classes == 0:
        return "No classes yet"
    # Whole-number maths avoids rounding mistakes exactly at the limit.
    spare = 100 * present - LOW_ATTENDANCE * classes
    if spare < 0:
        need = -(spare // (100 - LOW_ATTENDANCE))  # rounds up
        return f"Must attend the next {need}"
    return f"Can miss {spare // LOW_ATTENDANCE}"


# =================================================================== Helpers

def show_message_from_last_run():
    """Show the success message (and any notes) set just before st.rerun()."""
    if "message" in st.session_state:
        st.success(st.session_state.pop("message"))
    for note in st.session_state.pop("notes", []):
        st.info(note)


def open_photo(file):
    """Open an uploaded photo, or show an error and return None."""
    try:
        return get_engine().load_image(file)
    except (OSError, ValueError):
        st.error(f"Could not open {file.name}. Please use a JPG or PNG photo.")
        return None


def open_page(name):
    """Used by buttons to jump to another page."""
    st.session_state["menu"] = name


# ================================================================ Demo mode
# "Try the demo" uses demo.db (sample data from demo_data.py) instead of the real
# attendance.db, only for this browser visit. Logging out leaves demo mode.

def in_demo():
    return bool(st.session_state.get("demo"))


def database_for_this_visit():
    try:
        return demo_data.DEMO_PATH if in_demo() else None
    except Exception:       # not inside a page visit (e.g. a background thread)
        return None


db.set_path_finder(database_for_this_visit)


def start_demo(role):
    """Sign in to the demo database as the demo teacher or a demo student."""
    if not demo_data.is_fresh():
        with st.spinner("Preparing the demo data (only once a day)..."):
            demo_data.build()
    st.session_state.clear()
    st.session_state["demo"] = True
    if role == TEACHER:
        st.session_state["teacher"] = demo_data.DEMO_TEACHER
        st.session_state["message"] = ("🎬 Demo mode: sample data only. "
                                       "Your real students and attendance are not touched.")
    else:
        st.session_state["student"] = demo_data.DEMO_STUDENTS[0]
    st.rerun()


def reset_demo():
    demo_data.build()
    st.session_state["message"] = "Demo data rebuilt."


# ============================================================ Who may do what
# A teacher only sees the (section, subject) pairs the admin gave them with
# teachers_list.py. "Class advisors" (subject *) also look after the students of
# their section, and "full access" (* and *) can do everything, including backups.

NO_CLASSES = ("You have no classes yet. Ask the admin to give you some in PowerShell:\n\n"
              "`python teachers_list.py assign YOUR_ID \"SECTION\" SUBJECT`")
ALL_MY_SUBJECTS = "All my subjects"


def me():
    return st.session_state["teacher"]


def my_name():
    teacher = db.get_allowed_teacher(me())
    return teacher["full_name"] or teacher["staff_id"]


def my_pairs():
    return db.allowed_pairs(me())


def my_sections():
    return sorted({section for section, _ in my_pairs()})


def my_subjects(section):
    return [subject for s, subject in my_pairs() if s == section]


def only_mine(records):
    """Keep only the attendance records of this teacher's sections + subjects."""
    pairs = set(my_pairs())
    keep = [(s, subject) in pairs for s, subject in zip(records["section"], records["subject"])]
    return records[keep] if len(records) else records


def choose_section(column=st, key="section", sections=None):
    sections = my_sections() if sections is None else sections
    return column.selectbox("Section", sections, key=key)


def choose_class(columns, key, all_subjects=False):
    """Section + subject menus with only this teacher's classes. Returns (section, subject)."""
    section = choose_section(columns[0], f"{key}_section")
    subjects = ([ALL_MY_SUBJECTS] if all_subjects else []) + my_subjects(section)
    subject = columns[1].selectbox("Subject", subjects, key=f"{key}_subject")
    return section, (None if subject == ALL_MY_SUBJECTS else subject)


# =============================================================== Front page

DEPARTMENTS = ["CSE", "IT", "AI & DS", "ECE", "EEE", "MECH", "CIVIL", "Science & Humanities"]

FEATURES = [
    ("📸", "Attendance in under a minute",
     "Snap one photo of your class. SnapRoll finds every face, even on the back bench."),
    ("✅", "You have the final say",
     "Check the list, fix anything with one tick, then save. Nothing is saved without you."),
    ("🛡️", "Catch proxy tricks",
     "A friend holding up a photo or a phone screen? SnapRoll spots it and warns you."),
    ("📊", "See who is falling behind",
     "Know who is below 75%, email them an alert, and download reports in one click."),
    ("🏅", "Fair for sports stars",
     "Players away for matches and events keep their attendance with OD."),
    ("🔒", "Private and safe",
     "No photos are kept, every change is recorded, and everything stays on your laptop."),
]

NO_LIST_YET = ("No teachers are on the allowed list yet. The admin must add them in PowerShell, "
               "in the project folder:\n\n"
               "`python teachers_list.py add TEACHER_ID EMAIL \"Full name\"`")

STEPS = [
    ("Add your students", "Once, with 3 quick photos each"),
    ("Snap the class", "Upload a photo or use the webcam"),
    ("Tick and save", "Fix any mistake in seconds"),
    ("Watch the dashboard", "Percentages, alerts and reports"),
]

TEACHER, STUDENT = "👩‍🏫 Teacher", "🎓 Student"


def info_card(icon, title, text):
    """A dark card with an icon, a title and a short text. Only fixed text, never user input."""
    return f"""<div style="background:{CARD_BG};border:1px solid {CARD_BORDER};
        border-radius:14px;padding:1rem 1.1rem;min-height:150px;margin-bottom:0.9rem">
        <div style="font-size:1.7rem">{icon}</div>
        <div style="font-weight:700;font-size:1.05rem;margin:0.3rem 0">{title}</div>
        <div style="color:{MUTED};font-size:0.93rem">{text}</div></div>"""


def step_card(number, title, text):
    return f"""<div style="text-align:center;padding:0.4rem">
        <div style="width:44px;height:44px;line-height:44px;margin:0 auto 0.5rem;
        border-radius:50%;background:{EMERALD};color:white;font-weight:700;
        font-size:1.2rem">{number}</div><div style="font-weight:700">{title}</div>
        <div style="color:{MUTED};font-size:0.92rem">{text}</div></div>"""


def show_front(view):
    """Buttons use this to switch between the front page, sign in and sign up."""
    st.session_state["front"] = view
    st.session_state.pop("pin_for", None)


def page_front():
    """The first page everyone sees: what SnapRoll is, plus Sign in / Create account."""
    if "front_error" in st.session_state:
        st.error(st.session_state.pop("front_error"))
    view = st.session_state.get("front")
    if view == "sign_in":
        return page_sign_in()
    if view == "sign_up":
        return page_sign_up()

    st.markdown(
        f"""<div style="background:{BANNER};color:white;padding:2.4rem 2rem;
        border-radius:20px;margin-bottom:1.2rem;text-align:center">
        <div style="font-size:3rem;font-weight:800">🎓 SnapRoll</div>
        <div style="font-size:1.35rem;font-weight:600">Smart Attendance System using
        Face Recognition</div>
        <div style="font-size:1.05rem;margin-top:0.6rem">One photo. The whole class.
        Attendance done.</div></div>""",
        unsafe_allow_html=True,
    )
    left, col1, col2, right = st.columns([1, 2, 2, 1])
    col1.button("🔐 Sign in", type="primary", width="stretch",
                on_click=show_front, args=("sign_in",))
    col2.button("✨ Create account", width="stretch",
                on_click=show_front, args=("sign_up",))
    if not db.has_allowed_teachers():
        st.warning(NO_LIST_YET)
    with st.expander("🎬 Try the demo (sample data, no sign-in)"):
        st.write("Look around with 30 made-up students, a timetable and 4 weeks of "
                 "attendance. The demo uses a separate database, so **your real data is "
                 "never touched**.")
        demo1, demo2 = st.columns(2)
        if demo1.button("👩‍🏫 Demo as a teacher", width="stretch"):
            start_demo(TEACHER)
        if demo2.button("🎓 Demo as a student", width="stretch"):
            start_demo(STUDENT)
    st.caption("👩‍🏫 **Teachers** sign in with their college email, teacher ID and PIN.  \n"
               "🎓 **Students** create an account once, then check their attendance and "
               "upcoming classes anytime.")

    st.subheader("Why teachers love SnapRoll")
    for row in (FEATURES[:3], FEATURES[3:]):
        for column, feature in zip(st.columns(3), row):
            column.markdown(info_card(*feature), unsafe_allow_html=True)

    st.subheader("Start in 4 easy steps")
    for number, (column, step) in enumerate(zip(st.columns(4), STEPS), start=1):
        column.markdown(step_card(number, *step), unsafe_allow_html=True)

    st.divider()
    st.markdown(
        f"""<div style="background:{CARD_BG};border:1px solid {CARD_BORDER};border-radius:16px;
        padding:1.4rem;text-align:center;margin-top:0.5rem">
        <div style="font-size:1.6rem;font-weight:800">Less roll call. More teaching.</div>
        <div style="color:{MUTED};margin-top:0.3rem">No more calling out names one by one.
        Works offline, right in your classroom.</div></div>""",
        unsafe_allow_html=True,
    )


def page_sign_in():
    banner("🔐 Sign in", "Choose who you are, then sign in")
    st.button("← Back to the front page", on_click=show_front, args=(None,))
    if "pin_for" in st.session_state:
        return teacher_pin_step(st.session_state["pin_for"])
    role = st.radio("I am a", [TEACHER, STUDENT], horizontal=True, key="sign_in_role")

    if role == TEACHER:
        with st.form("teacher_sign_in"):
            email = st.text_input("College email", placeholder="name@college.edu")
            # Hidden like a password, because the teacher ID is part of what lets a teacher in.
            teacher_id = st.text_input("Teacher ID", type="password",
                                       placeholder="e.g. T1001")
            submitted = st.form_submit_button("Next", type="primary")
        if submitted:
            try:
                # Step 1 of 2. The teacher is only signed in after the PIN.
                st.session_state["pin_for"] = auth.teacher_login(email, teacher_id)
            except ValueError as error:
                st.error(str(error))
                return
            st.rerun()
    else:
        with st.form("student_sign_in"):
            roll = st.text_input("Roll number")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Sign in", type="primary")
        st.button("New student? Create your account", on_click=show_front, args=("sign_up",))
        if submitted:
            try:
                st.session_state["student"] = auth.student_login(roll, password)
            except ValueError as error:
                st.error(str(error))
                return
            st.session_state.pop("front", None)
            st.rerun()


def cancel_pin():
    st.session_state.pop("pin_for", None)


def finish_teacher_sign_in(staff_id):
    for key in ("pin_for", "front"):
        st.session_state.pop(key, None)
    st.session_state["teacher"] = staff_id
    st.rerun()


def teacher_pin_step(staff_id):
    """Step 2 of the teacher sign-in: enter the PIN, or create it the first time."""
    teacher = db.get_allowed_teacher(staff_id)
    if teacher is None:          # taken off the list meanwhile
        cancel_pin()
        st.rerun()
    st.button("Use a different email", on_click=cancel_pin)

    if auth.teacher_has_pin(staff_id):
        st.subheader(f"🔢 Hi {teacher['full_name'] or staff_id}, enter your PIN")
        with st.form("enter_pin"):
            pin = st.text_input("6-digit PIN", type="password", max_chars=auth.PIN_LENGTH)
            submitted = st.form_submit_button("Sign in", type="primary")
        st.caption("Forgot your PIN? Ask the admin to run "
                   f"`python teachers_list.py reset-pin {staff_id}`.")
        if submitted:
            try:
                auth.check_teacher_pin(staff_id, pin)
            except ValueError as error:
                st.error(str(error))
                return
            finish_teacher_sign_in(staff_id)
        return

    st.subheader("🔢 Create your PIN")
    st.write("Welcome! This is your first sign-in. Make a **6-digit PIN**. You will need it "
             "every time, so nobody can sign in with only your email and teacher ID.")
    with st.form("create_pin"):
        pin = st.text_input("New PIN", type="password", max_chars=auth.PIN_LENGTH)
        repeat = st.text_input("Repeat the PIN", type="password", max_chars=auth.PIN_LENGTH)
        st.caption(f"🔑 PIN rule: {auth.PIN_RULE}.")
        submitted = st.form_submit_button("Save PIN and sign in", type="primary")
    if submitted:
        if pin != repeat:
            st.error("The two PINs are different.")
            return
        try:
            auth.set_teacher_pin(staff_id, pin)
        except ValueError as error:
            st.error(str(error))
            return
        db.add_history(staff_id, "Created PIN")
        finish_teacher_sign_in(staff_id)


def page_sign_up():
    """Create account: for students only. Teachers come from the allowed list."""
    banner("✨ Create account", "For students. Teachers do not need an account")
    st.button("← Back to the front page", on_click=show_front, args=(None,))
    st.info("👩‍🏫 **Teachers:** no account needed. Go to **Sign in** and use your college "
            "email, teacher ID and PIN.")
    st.write("🎓 Your teacher must **register your face first**. Then type your roll number "
             "and your name exactly as your teacher registered them.")

    with st.form("student_sign_up"):
        col1, col2 = st.columns(2)
        roll = col1.text_input("Roll number")
        full_name = col2.text_input("Full name (as registered)")
        email = st.text_input("College email", placeholder="name@college.edu")
        col3, col4 = st.columns(2)
        department = col3.selectbox("Department", DEPARTMENTS, index=None,
                                    placeholder="Choose, or type your own",
                                    accept_new_options=True)
        year = col4.selectbox("Year", [1, 2, 3, 4], index=None, placeholder="Choose",
                              format_func=lambda y: f"Year {y}")
        password = st.text_input("Create a password", type="password", help=auth.PASSWORD_RULE)
        repeat = st.text_input("Repeat the password", type="password")
        st.caption(f"🔑 Password rule: {auth.PASSWORD_RULE}.")
        submitted = st.form_submit_button("Create account", type="primary")
    if not submitted:
        return

    if password != repeat:
        st.error("The two passwords are different.")
        return
    try:
        st.session_state["student"] = auth.create_student_account(
            roll, full_name, email, department, year, password)
    except ValueError as error:
        st.error(str(error))
        return
    st.session_state.pop("front", None)
    st.session_state["message"] = "Welcome! Your account is ready."
    st.rerun()


def log_out():
    """Forget everything from this visit, including the last class photo."""
    st.session_state.clear()


# ===================================================================== Home

def page_home():
    banner("🎓 Welcome to SnapRoll", "Attendance for the whole class from one photo")
    show_message_from_last_run()
    if not my_pairs():
        st.warning(NO_CLASSES)
        return
    today = date.today()
    records = only_mine(db.get_attendance())
    todays = records[records["date"] == today.isoformat()]
    attendance_today = (f"{(todays['status'] != 'Absent').mean() * 100:.0f}%"
                        if len(todays) else "-")

    st.subheader(f"Today, {today:%d %B %Y}")
    number_cards([
        ("👥 My students", len(db.get_students(my_sections())), PURPLE),
        ("📚 My classes", len(my_pairs()), SKY),
        ("🗓️ Classes today", len(todays[["section", "subject"]].drop_duplicates()), AMBER),
        ("✅ Attendance today", attendance_today, EMERALD),
    ])

    cols = st.columns(3)
    cols[0].button("📸 Take attendance", type="primary", width="stretch",
                   on_click=open_page, args=(TAKE,))
    cols[1].button("🧑‍🎓 Register a student", width="stretch",
                   on_click=open_page, args=(REGISTER,))
    cols[2].button("📊 Open dashboard", width="stretch",
                   on_click=open_page, args=(DASHBOARD,))

    st.subheader("Today's classes")
    if todays.empty:
        st.info("No attendance taken today.")
    else:
        table = todays.groupby(["section", "subject"])["status"].agg(
            Present=lambda s: (s == "Present").sum(),
            OD=lambda s: (s == "OD").sum(),
            Absent=lambda s: (s == "Absent").sum(),
        ).reset_index().rename(columns={"section": "Section", "subject": "Subject"})
        st.dataframe(table, hide_index=True)


# ========================================================== Take Attendance

def class_on_now():
    """This teacher's class happening now (or starting within 10 minutes), from the timetable."""
    now = datetime.now()
    soon = f"{now + timedelta(minutes=10):%H:%M}"
    timetable = db.get_timetable()
    pairs = set(my_pairs())
    for lesson in timetable[timetable["day"] == now.weekday()].itertuples():
        if (lesson.section, lesson.subject) in pairs and \
                lesson.start_time <= soon and f"{now:%H:%M}" < lesson.end_time:
            return lesson
    return None


def fill_in_from_timetable():
    """
    Choose the section and subject of the class on now, the first time the page opens.
    Returns the lesson, so the page can say where the choice came from.
    """
    lesson = class_on_now()
    if lesson is not None and "take_section" not in st.session_state:
        st.session_state["take_section"] = lesson.section
        st.session_state["take_subject"] = lesson.subject
    return lesson


def page_take_attendance():
    banner("📸 Take Attendance", "Choose a class, add class photos, then check the list")
    show_message_from_last_run()
    if not my_pairs():
        st.warning(NO_CLASSES)
        return

    lesson = fill_in_from_timetable()
    col1, col2, col3 = st.columns(3)
    section, subject = choose_class((col1, col2), "take")
    day = col3.date_input("Date", date.today(), max_value=date.today())
    if lesson is not None and (section, subject) == (lesson.section, lesson.subject):
        st.caption(f"⏰ Filled in from the timetable: {subject}, {section}, "
                   f"{lesson.start_time} - {lesson.end_time}"
                   + (f", {lesson.room}" if lesson.room else "") + ".")
    students = db.get_students([section])
    if not students:
        st.info(f"No students in {section} yet. Open **Register Student** first.")
        return

    source = st.radio("Photos from", ["Upload", "Webcam"], horizontal=True)
    if source == "Upload":
        photos = st.file_uploader(
            f"Class photos (up to {MAX_PHOTOS})", type=["jpg", "jpeg", "png"],
            accept_multiple_files=True,
            help="A big class rarely fits in one photo. Take one of the left side, one of "
                 "the right side and one of the back rows. Each student is counted once.")
        if len(photos) > MAX_PHOTOS:
            st.warning(f"Only the first {MAX_PHOTOS} photos are used.")
            photos = photos[:MAX_PHOTOS]
    else:
        shot = st.camera_input("Take the class photo")
        photos = [shot] if shot is not None else []

    with st.expander("Recognition settings"):
        thorough = st.checkbox(
            "Thorough scan (finds more back-row faces in big photos, slower)", value=True)
        anti_spoofing = st.checkbox(
            "Check for proxy attempts (printed photos / phone screens)", value=True)
        threshold = st.slider(
            "Match strictness (lower = stricter)", 0.20, 0.60, MATCH_DEFAULT, 0.01,
            help="0.40 is the tested best balance. Faces in poor light automatically get "
                 "a stricter 0.38, because dark faces are easier to mix up.")

    if not photos:
        st.session_state.pop("scan", None)
        return
    # One id for this set of photos, so we notice when a photo is added or removed.
    photo_id = "+".join(photo.file_id for photo in photos)

    if st.button("Find students", type="primary"):
        scan = scan_photos(photos, students, threshold, anti_spoofing, thorough)
        if scan is None:
            return
        # Streamlit re-runs this whole file on every click, so the result is kept
        # in session_state. photo_id tells us if different photos are chosen later.
        st.session_state["scan"] = scan | {"photo_id": photo_id, "section": section}

    scan = st.session_state.get("scan")
    if scan and scan["photo_id"] == photo_id:
        if scan["section"] != section:
            st.info("You changed the section. Click **Find students** again.")
            return
        show_review(scan, students, section, subject, day)


def scan_photos(photos, students, threshold, anti_spoofing, thorough):
    """Find the faces in every photo. Returns the scan, or None if a photo can't be opened."""
    images = [open_photo(photo) for photo in photos]
    if any(image is None for image in images):
        return None
    engine = get_engine()
    started = clock.time()
    all_results, pictures, number = [], [], 0
    for index, image in enumerate(images):
        label = f" (photo {index + 1} of {len(images)})" if len(images) > 1 else ""
        with st.spinner(f"Looking at every face{label}. This can take up to a minute..."):
            results = engine.recognise(image, students, threshold, anti_spoofing, thorough)
        # Number the unknown faces and keep a small picture of each, so the teacher
        # can say who they are. The pictures stay in memory only, never in the database.
        for result in results:
            result["photo"] = index
            if result["status"] == "unknown":
                number += 1
                result["number"] = number
                result["crop"] = face_thumbnail(image, result["box"])
        pictures.append(cv2.cvtColor(engine.draw_results(image, results), cv2.COLOR_BGR2RGB))
        all_results += results
    return {"seconds": clock.time() - started, "pictures": pictures, "results": all_results}


def best_matches(results):
    """
    {roll: face result} of the recognised students. A student found in more than one
    photo is counted once, with their closest match.
    """
    best = {}
    for result in results:
        if result["status"] != "recognised":
            continue
        roll = result["student"]["roll"]
        if roll not in best or result["distance"] < best[roll]["distance"]:
            best[roll] = result
    return best


def face_thumbnail(image, box):
    """A small square RGB picture of one face, with a little space around it."""
    x, y, w, h = box
    half = int(0.75 * max(w, h))            # half the side of the square
    cx, cy = x + w // 2, y + h // 2
    crop = image[max(0, cy - half):cy + half, max(0, cx - half):cx + half]
    return cv2.cvtColor(cv2.resize(crop, (120, 120)), cv2.COLOR_BGR2RGB)


def ask_who_is_this(scan, students, recognised):
    """
    Let the teacher name each unknown face. Returns {roll: face result}, or None
    if the same student was picked for two faces.
    """
    unknown = [r for r in scan["results"] if r["status"] == "unknown"]
    if not unknown:
        return {}
    st.subheader("❓ Who is this?")
    st.write("Pick the student for any unknown face. SnapRoll marks them present and "
             "**learns this look** (for example a new beard, haircut or glasses), so it "
             "recognises them next time.")
    if len(scan["pictures"]) > 1:
        st.caption("With several photos, the same person can show up in two of them. "
                   "Picking the same student for faces in different photos is fine.")
    names = {s["roll"]: s["name"] for s in students}
    choices = [None] + [roll for roll in names if roll not in recognised]
    assigned, photos_of = {}, {}
    for start in range(0, len(unknown), 4):
        for column, result in zip(st.columns(4), unknown[start:start + 4]):
            where = f" · photo {result['photo'] + 1}" if len(scan["pictures"]) > 1 else ""
            column.image(result["crop"], caption=f"Unknown {result['number']}{where}")
            roll = column.selectbox(
                "Who is this?", choices, label_visibility="collapsed",
                format_func=lambda r: "Not a student / skip" if r is None
                else f"{r} - {names[r]}",
                key=f"who_{scan['photo_id']}_{result['number']}")
            if roll is None:
                continue
            if result["photo"] in photos_of.get(roll, set()):
                st.error(f"{names[roll]} was picked for two faces in the same photo. "
                         "Please fix it.")
                return None
            photos_of.setdefault(roll, set()).add(result["photo"])
            assigned[roll] = result
    return assigned


def learn_new_looks(students, recognised, assigned, status):
    """
    After saving, teach SnapRoll the looks the teacher confirmed.
    Returns (names learned, notes about faces that were not learned).
    """
    engine = get_engine()
    by_roll = {s["roll"]: s for s in students}
    learned, notes = [], []
    candidates = ([(roll, result, True) for roll, result in assigned.items()]
                  + [(roll, result, False) for roll, result in recognised.items()])
    for roll, result, picked_by_teacher in candidates:
        if status.get(roll) != "Present" or roll not in by_roll:
            continue
        if not picked_by_teacher and result["distance"] < engine.LEARN_FROM:
            continue    # this face already looks just like the saved photos
        ok, reason = engine.learning_check(result, by_roll[roll], students)
        if ok:
            db.add_learned(roll, [result["embedding"]])
            learned.append(by_roll[roll]["name"])
        elif picked_by_teacher:
            notes.append(f"{by_roll[roll]['name']} was marked present, but this look was not "
                         f"learned because {reason}.")
    return learned, notes


def show_review(scan, students, section, subject, day):
    """Show the marked photo and an editable list, then save it."""
    results = scan["results"]
    recognised = best_matches(results)
    spoofs = [r for r in results if r["status"] == "spoof"]
    unknown = sum(r["status"] == "unknown" for r in results)
    pictures = scan["pictures"]

    caption = "Green = recognised, red = unknown, orange = possible proxy"
    if len(pictures) == 1:
        st.image(pictures[0], caption=caption)
    else:
        for number, (tab, picture) in enumerate(zip(st.tabs(
                [f"Photo {i}" for i in range(1, len(pictures) + 1)]), pictures), start=1):
            tab.image(picture, caption=f"Photo {number}. {caption}")
    number_cards([
        ("🙂 Faces found", len(results), SKY),
        ("✅ Students recognised", len(recognised), EMERALD),
        ("❓ Unknown", unknown, ROSE),
        ("⚠️ Possible proxy", len(spoofs), AMBER),
        ("⏱️ Scan time", f"{scan['seconds']:.0f} s", PURPLE),
    ])
    twice = sum(r["status"] == "recognised" for r in results) - len(recognised)
    if twice:
        st.caption(f"📷 {twice} face(s) were the same student in another photo, so they "
                   "were counted once.")

    for spoof in spoofs:
        who = spoof["student"]
        name = f"**{who['name']}** ({who['roll']})" if who else "an unknown person"
        st.warning(f"Possible proxy: a face that looks like {name} seems to be a photo or "
                   "screen, so it was not counted. Please check.")
    too_small = sum(r["liveness"] == "too small" for r in results)
    if too_small:
        st.caption(f"{too_small} face(s) were too small for the proxy check.")
    dark = sum(r["dark"] for r in results)
    if dark:
        st.info(f"💡 {dark} face(s) are in poor light, so SnapRoll used stricter matching "
                "for them. Please check their names, or retake the photo with more light.")

    assigned = ask_who_is_this(scan, students, recognised)

    st.subheader("Review before saving")
    st.write("Tick or untick **Present** to correct any mistake.")
    on_duty = db.get_on_duty_events(day.isoformat())
    if any(s["roll"] in on_duty for s in students):
        st.info("Students with an event in the **OD** column are on duty. Leave them unticked "
                "if they are not in class. It still counts as attended.")
    table = pd.DataFrame([
        {
            "Present": s["roll"] in recognised or s["roll"] in (assigned or {}),
            "Roll": s["roll"],
            "Name": s["name"],
            "OD": on_duty.get(s["roll"], ""),
            "Distance": recognised[s["roll"]]["distance"] if s["roll"] in recognised else None,
        }
        for s in students
    ])
    edited = st.data_editor(
        table,
        hide_index=True,
        disabled=["Roll", "Name", "OD", "Distance"],
        column_config={"Distance": st.column_config.NumberColumn(
            format="%.2f", help="0 = perfect match. Close to the limit = double-check.")},
        # The date is in the key because the OD column changes with the date.
        key=f"review_{scan['photo_id']}_{day}",
    )

    if db.attendance_exists(section, subject, day.isoformat()):
        st.warning(f"{subject} in {section} already has attendance for {day:%d %b %Y}. "
                   "Saving replaces it (the changes are kept in the Edit History).")
    if st.button("Save attendance", type="primary", disabled=assigned is None):
        status = {row.Roll: "Present" if row.Present else "Absent"
                  for row in edited.itertuples()}
        db.save_attendance(section, subject, day.isoformat(), status, by=me())
        learned, notes = learn_new_looks(students, recognised, assigned, status)
        present = sum(value == "Present" for value in status.values())
        od = sum(value == "Absent" and roll in on_duty for roll, value in status.items())
        st.session_state["message"] = (
            f"Saved {subject} ({section}), {day:%d %b %Y}: {present} present, {od} on OD, "
            f"{len(status) - present - od} absent."
            + (f" 🧠 Learned a new look for: {', '.join(learned)}." if learned else ""))
        st.session_state["notes"] = notes
        del st.session_state["scan"]
        st.rerun()


# ========================================================= Register Student

def page_register():
    banner("🧑‍🎓 Register Student", "Teach SnapRoll a new face")
    show_message_from_last_run()
    if not my_pairs():
        st.warning(NO_CLASSES)
        return
    st.write("Add **3 photos** if you can: one facing the camera, one turned slightly, and "
             "one in classroom light. Photos are not stored, only numbers describing the face.")

    # Outside the form, because switching it must redraw the page immediately.
    source = st.radio("Photos from", ["Upload", "Webcam"], horizontal=True)
    with st.form("register"):
        section = choose_section(key="register_section")
        roll = st.text_input("Roll number").strip().upper()
        name = st.text_input("Full name").strip()
        if source == "Upload":
            photos = st.file_uploader("Photos (one person in each)", type=["jpg", "jpeg", "png"],
                                      accept_multiple_files=True)
        else:
            shot = st.camera_input("Take a photo")
            photos = [shot] if shot else []
        consent = st.checkbox("The student agreed to their face data being stored")
        submitted = st.form_submit_button("Register", type="primary")

    if not submitted:
        return
    if not (roll and name and photos and consent):
        st.error("Please fill in the roll number and name, add a photo, and tick the consent box.")
        return
    everyone = db.get_students()
    if roll in {s["roll"] for s in everyone}:
        st.error(f"Roll number {roll} is already registered. "
                 "Use **Manage Students** to add more photos.")
        return

    embeddings = read_face_photos(photos)
    if len(embeddings) == 0:
        return
    twin = find_lookalike(embeddings, everyone)   # checks every section, not only this one
    if twin:
        st.error(f"This face matches {twin['name']} ({twin['roll']}, {twin['section']}), "
                 "who is already registered.")
        return
    db.add_student(roll, name, embeddings, section, by=me())
    st.session_state["message"] = (f"Registered {name} ({roll}) in {section} with "
                                   f"{len(embeddings)} photo(s).")
    st.rerun()


def read_face_photos(photos):
    """Turn photos into embeddings. Returns [] if any photo has a problem."""
    embeddings, failed = [], False
    with st.spinner(f"Reading {len(photos)} photo(s)..."):
        for photo in photos:
            image = open_photo(photo)
            if image is None:
                failed = True
                continue
            try:
                embeddings.append(get_engine().embedding_for_registration(image))
            except ValueError as error:
                st.error(f"{photo.name}: {error}")
                failed = True
    if failed:
        st.info("Nothing was saved. Please replace the photo(s) above and try again.")
        return []

    # If somebody else's photo slipped in, recognition would mix up two people.
    if len(embeddings) > 1:
        distances = get_engine().cosine_distances(np.array(embeddings), np.array(embeddings))
        if distances.max() > 0.6:
            st.error("These photos do not look like the same person. Nothing was saved.")
            return []
    return embeddings


def find_lookalike(embeddings, students):
    """Return an already registered student with the same face, or None."""
    engine = get_engine()
    for student in students:
        if engine.cosine_distances(np.array(embeddings), student["embeddings"]).min() \
                < engine.LOOKALIKE_THRESHOLD:
            return student
    return None


# ================================================================ Dashboard

SUMMARY_COLUMNS = {
    "roll": "Roll", "name": "Name", "classes": "Classes", "present": "Present", "od": "OD",
    "subject": "Subject", "advice": f"To stay at {LOW_ATTENDANCE}%",
    "percentage": st.column_config.ProgressColumn(
        "Attendance %", min_value=0, max_value=100, format="%.1f%%"),
}

EMAIL_ACTION = "Emailed attendance alert"


def page_dashboard():
    banner("📊 Dashboard", "See how attendance is going and who needs help")
    show_message_from_last_run()
    if not my_pairs():
        st.warning(NO_CLASSES)
        return
    col1, col2 = st.columns(2)
    section, subject = choose_class((col1, col2), "dashboard", all_subjects=True)
    subjects = [subject] if subject else my_subjects(section)

    records = db.get_attendance(section, subject)
    records = records[records["subject"].isin(subjects)]
    if records.empty:
        st.info(f"No attendance saved yet for {section}.")
        return
    summary = db.get_summary(section, subjects)
    low = summary[summary["percentage"] < LOW_ATTENDANCE].sort_values("percentage")
    low["advice"] = [attendance_advice(p, c) for p, c in zip(low["present"] + low["od"],
                                                             low["classes"])]

    number_cards([
        ("👥 Students", len(summary), PURPLE),
        ("🗓️ Classes held", len(records[["date", "subject"]].drop_duplicates()), SKY),
        ("📈 Average attendance", f"{summary['percentage'].mean():.1f}%", EMERALD),
        (f"⚠️ Below {LOW_ATTENDANCE}%", len(low), ROSE),
    ])

    st.subheader(f"Students below {LOW_ATTENDANCE}%")
    if low.empty:
        st.success("Nobody is below the limit.")
    else:
        st.dataframe(low, hide_index=True, column_config=SUMMARY_COLUMNS)
        email_alerts(low, section, subject, subjects)

    st.subheader("All students")
    search = st.text_input("🔍 Search by name or roll number").strip()
    shown = summary
    if search:
        # regex=False so that characters like ( or * are searched as they are.
        shown = summary[summary["name"].str.contains(search, case=False, regex=False)
                        | summary["roll"].str.contains(search, case=False, regex=False)]
    st.dataframe(shown, hide_index=True, column_config=SUMMARY_COLUMNS)

    if records["subject"].nunique() > 1:
        st.subheader("Attendance by subject")
        percent_chart(percent_attended(records, "subject"), "subject", "Subject", horizontal=True)
    st.subheader("Attendance by date")
    percent_chart(percent_attended(records, "date").tail(14), "date", "Date")
    if records["date"].nunique() > 14:
        st.caption("Showing the last 14 days with classes.")

    st.subheader("Download")
    col1, col2 = st.columns(2)
    # utf-8-sig makes Excel show non-English names correctly.
    col1.download_button("Summary (CSV)", summary.to_csv(index=False).encode("utf-8-sig"),
                         "attendance_summary.csv", "text/csv")
    col2.download_button("All records (CSV)", records.to_csv(index=False).encode("utf-8-sig"),
                         "attendance_records.csv", "text/csv")


def email_alerts(low, section, subject, subjects):
    """Let the teacher email the students below the minimum."""
    with st.expander(f"📧 Email these {len(low)} student(s) an alert"):
        if in_demo():
            st.info("Emails are turned off in demo mode, because the demo students are "
                    "made up. Sign in normally to send real alerts.")
            return
        try:
            settings = emailer.load_settings()
        except ValueError as error:
            st.error(str(error))
            return
        if settings is None:
            st.info(emailer.SETUP_HELP)
            return

        emails = db.get_student_emails(low["roll"])
        history = db.get_history()
        last_sent = (history[history["action"] == EMAIL_ACTION].groupby("roll")["at"].max()
                     .str[:10])
        table = pd.DataFrame({
            "Send": low["roll"].isin(list(emails)),
            "Roll": low["roll"], "Name": low["name"], "Attendance %": low["percentage"],
            "Email": low["roll"].map(emails).fillna("no account yet"),
            "Last alert": low["roll"].map(last_sent).fillna(""),
        })
        st.write(f"Sent from **{settings['address']}**. Students without an account have no "
                 "email, so they cannot get an alert.")
        edited = st.data_editor(table, hide_index=True,
                                disabled=[c for c in table.columns if c != "Send"],
                                key=f"alerts_{section}_{subject}")
        chosen = low[edited["Send"].to_numpy() & low["roll"].isin(list(emails)).to_numpy()]
        if not st.button(f"Send {len(chosen)} email(s)", disabled=chosen.empty, type="primary"):
            return
        scope = f"{', '.join(subjects)} ({section})"
        letters, roll_of = [], {}
        for row in chosen.itertuples():
            title, body = emailer.alert_letter(
                row.name, row.percentage, alert_advice(row.present + row.od, row.classes),
                scope, my_name(), LOW_ATTENDANCE)
            letters.append((emails[row.roll], title, body))
            roll_of[emails[row.roll]] = row.roll
        with st.spinner("Sending..."):
            try:
                sent, failed = emailer.send(settings, letters)
            except ValueError as error:
                st.error(str(error))
                return
        for address in sent:
            db.add_history(me(), EMAIL_ACTION, section, subject, roll=roll_of[address],
                           details=f"to {address}")
        st.session_state["message"] = f"Sent {len(sent)} alert email(s)."
        st.session_state["notes"] = [f"Could not send to {a}: {e}" for a, e in failed.items()]
        st.rerun()


def alert_advice(attended, classes):
    """The advice line of an alert email."""
    need = attendance_advice(attended, classes)            # "Must attend the next 3"
    return f"You {need[0].lower()}{need[1:]} class(es) in a row to reach {LOW_ATTENDANCE}%."


# =========================================================== Student Report

def page_student_report():
    banner("📄 Student Report", "Everything about one student's attendance")
    if not my_pairs():
        st.warning(NO_CLASSES)
        return
    section = choose_section(key="report_section")
    names = {s["roll"]: s["name"] for s in db.get_students([section])}
    if not names:
        st.info(f"No students in {section} yet. Open **Register Student** first.")
        return
    roll = st.selectbox("Student", list(names), format_func=lambda r: f"{r} - {names[r]}")
    records = only_mine(db.get_attendance())
    show_attendance(records[records["roll"] == roll], roll, with_history=True)


def show_attendance(records, roll, with_history):
    """Cards, advice and the subject table for one student. Used by teachers AND students."""
    if records.empty:
        st.info("No attendance saved for this student yet.")
        return

    classes = len(records)
    present = int((records["status"] == "Present").sum())
    od = int((records["status"] == "OD").sum())
    attended = present + od  # OD counts as attended
    is_low = 100 * attended < LOW_ATTENDANCE * classes
    number_cards([
        ("🗓️ Classes", classes, SKY),
        ("✅ Present", present, EMERALD),
        ("🏅 OD", od, PURPLE),
        ("❌ Absent", classes - attended, AMBER),
        ("Attendance", f"{100 * attended / classes:.1f}%", ROSE if is_low else EMERALD),
    ])
    advice = attendance_advice(attended, classes)
    if is_low:
        st.error(f"Below {LOW_ATTENDANCE}%. {advice} class(es) in a row to reach it.")
    else:
        st.success(f"At or above {LOW_ATTENDANCE}%. {advice} class(es) and still stay there.")

    st.subheader("By subject")
    rows = []
    for subject, group in records.groupby("subject"):
        present = int((group["status"] == "Present").sum())
        od = int((group["status"] == "OD").sum())
        attended = present + od
        rows.append({"subject": subject, "classes": len(group), "present": present, "od": od,
                     "percentage": 100 * attended / len(group),
                     "advice": attendance_advice(attended, len(group))})
    st.dataframe(pd.DataFrame(rows), hide_index=True, column_config=SUMMARY_COLUMNS)

    if not with_history:
        return
    st.subheader("History")
    history = records[["date", "subject", "status"]]
    icons = {"Present": "✅ Present", "OD": "🏅 OD", "Absent": "❌ Absent"}
    st.dataframe(history.assign(status=history["status"].map(icons)), hide_index=True,
                 column_config={"date": "Date", "subject": "Subject", "status": "Status"})
    st.download_button("⬇️ Download this report (CSV)",
                       history.to_csv(index=False).encode("utf-8-sig"),
                       f"attendance_{roll}.csv", "text/csv")


# ========================================================== Edit Attendance

def page_edit_attendance():
    banner("✏️ Edit Attendance", "Correct a class that was already saved")
    show_message_from_last_run()
    records = only_mine(db.get_attendance())
    if records.empty:
        st.info("No attendance saved yet for your classes.")
        return

    col1, col2, col3 = st.columns(3)
    section = col1.selectbox("Section", sorted(records["section"].unique()))
    records = records[records["section"] == section]
    subject = col2.selectbox("Subject", sorted(records["subject"].unique()))
    records = records[records["subject"] == subject]
    day = col3.selectbox("Date", records["date"].unique())  # newest first
    records = records[records["date"] == day]

    table = pd.DataFrame({"Present": records["status"] == "Present",
                          "Roll": records["roll"], "Name": records["name"],
                          "OD": records["roll"].map(db.get_on_duty_events(day)).fillna("")})
    edited = st.data_editor(table, hide_index=True, disabled=["Roll", "Name", "OD"],
                            key=f"edit_{section}_{subject}_{day}")
    st.caption("Every change is recorded in the 📜 Edit History with your name.")
    if st.button("Save changes", type="primary"):
        db.save_attendance(section, subject, day, {
            row.Roll: "Present" if row.Present else "Absent" for row in edited.itertuples()},
            by=me())
        st.session_state["message"] = f"Updated {subject} ({section}), {day}."
        st.rerun()

    with st.expander("Delete this class"):
        st.write("Use this if attendance was saved under the wrong subject or date.")
        sure = st.checkbox("Yes, I am sure", key=f"sure_{section}_{subject}_{day}")
        if st.button("Delete class", disabled=not sure):
            db.delete_class(section, subject, day, by=me())
            st.session_state["message"] = f"Deleted the attendance of {subject} ({section}), {day}."
            st.rerun()


# ============================================================= On Duty (OD)

def count_od_classes():
    """How many absences are covered by OD at the moment."""
    return int((db.get_attendance()["status"] == "OD").sum())


def page_on_duty():
    banner("🏅 On Duty (OD)", "Give attendance to students who are away for sports or events")
    show_message_from_last_run()
    sections = db.advisor_sections(me())
    names = {s["roll"]: f"{s['name']} ({s['section']})" for s in db.get_students(sections)}
    if not names:
        st.info("No students in your sections yet. Open **Register Student** first.")
        return

    st.subheader("Give OD")
    st.write("Classes a student misses on these dates count as attended. "
             "This also works for classes you already saved, and for future dates.")
    with st.form("give_od"):
        rolls = st.multiselect("Students", list(names),
                               format_func=lambda r: f"{r} - {names[r]}")
        event = st.text_input("Sport or event",
                              placeholder="Inter-college football match").strip()
        col1, col2 = st.columns(2)
        start = col1.date_input("From", date.today())
        end = col2.date_input("To (included)", date.today())
        submitted = st.form_submit_button("Give OD", type="primary")
    if submitted:
        if not (rolls and event):
            st.error("Please choose at least one student and fill in the sport or event.")
        elif end < start:
            st.error("The **To** date is before the **From** date.")
        else:
            before = count_od_classes()
            db.add_on_duty(rolls, start.isoformat(), end.isoformat(), event, by=me())
            st.session_state["message"] = (
                f"Gave OD to {len(rolls)} student(s), {start:%d %b %Y} to {end:%d %b %Y}. "
                f"Saved absences changed to OD: {count_od_classes() - before}.")
            st.rerun()

    st.subheader("OD list")
    records = db.get_on_duty(sections)
    if records.empty:
        st.info("No OD given yet.")
        return
    starts = pd.to_datetime(records["start_date"])
    ends = pd.to_datetime(records["end_date"])
    table = pd.DataFrame({
        "Remove": False, "Roll": records["roll"], "Name": records["name"],
        "Section": records["section"],
        "Sport or event": records["event"], "From": starts.dt.date, "To": ends.dt.date,
        "Days": (ends - starts).dt.days + 1,
    })
    edited = st.data_editor(
        table, hide_index=True, disabled=[c for c in table.columns if c != "Remove"],
        column_config={"From": st.column_config.DateColumn(format="DD MMM YYYY"),
                       "To": st.column_config.DateColumn(format="DD MMM YYYY")},
        # A new key after every change, so an old tick never lands on a different row.
        key="od_list_" + "_".join(map(str, records["id"])),
    )
    chosen = records["id"][edited["Remove"]]
    if st.button("Remove ticked OD", disabled=chosen.empty):
        db.delete_on_duty(chosen, by=me())
        st.session_state["message"] = (
            f"Removed {len(chosen)} OD. Those students are back to their original attendance.")
        st.rerun()
    st.download_button("⬇️ Download OD list (CSV)",
                       records.drop(columns="id").to_csv(index=False).encode("utf-8-sig"),
                       "od_list.csv", "text/csv")


# ========================================================== Manage Students

def page_manage():
    banner("🗂️ Manage Students", "Sections, subjects, extra photos, learned looks and removing")
    show_message_from_last_run()
    full = db.has_full_access(me())
    if full:
        manage_sections_and_subjects()

    st.subheader("Students")
    sections = db.advisor_sections(me())
    students = db.get_students(sections)
    if not students:
        st.info("No students in your sections yet.")
        return
    accounts = set(db.get_student_emails([s["roll"] for s in students]))
    st.dataframe(pd.DataFrame([
        {"Roll": s["roll"], "Name": s["name"], "Section": s["section"],
         "Photos used": s["photos"], "Learned looks": s["learned"],
         "Registered": s["created_at"][:10],
         "Student login": "✅ Yes" if s["roll"] in accounts else "—"}
        for s in students
    ]), hide_index=True)

    # The menu holds roll numbers, not whole students, because Streamlit cannot
    # compare dicts that contain NumPy arrays.
    by_roll = {s["roll"]: s for s in students}
    roll = st.selectbox("Choose a student", list(by_roll),
                        format_func=lambda r: f"{r} - {by_roll[r]['name']} "
                                              f"({by_roll[r]['section']})")
    student = by_roll[roll]

    with st.form("more_photos", clear_on_submit=True):
        photos = st.file_uploader("Add more photos of this student (improves accuracy)",
                                  type=["jpg", "jpeg", "png"], accept_multiple_files=True)
        if st.form_submit_button("Add photos") and photos:
            add_more_photos(student, photos)

    if full:
        with st.expander("Move to another section"):
            others = [s for s in db.get_sections() if s != student["section"]]
            if not others:
                st.write("Add another section first (above).")
            else:
                target = st.selectbox("New section", others, key=f"move_{roll}")
                st.caption("Their old attendance stays in the old section.")
                if st.button("Move student", key=f"move_btn_{roll}"):
                    db.move_student(roll, target, by=me())
                    st.session_state["message"] = f"Moved {student['name']} to {target}."
                    st.rerun()

    if student["learned"]:
        with st.expander(f"Forget learned looks ({student['learned']})"):
            st.write("SnapRoll learned these looks from class photos you confirmed. Forget them "
                     "if this student was ever mixed up with someone else. The registration "
                     "photos stay.")
            if st.button("Forget learned looks", key=f"forget_{roll}"):
                db.clear_learned(roll, by=me())
                st.session_state["message"] = f"Forgot the learned looks of {student['name']}."
                st.rerun()

    account = db.get_student_account(roll)
    if account:
        with st.expander("Reset this student's login"):
            st.write(f"Login email: {account['email']}. Use this if the student forgot their "
                     "password. Their attendance is kept, and they can create a new account.")
            if st.button("Remove login", key=f"reset_{roll}"):
                db.delete_student_account(roll, by=me())
                st.session_state["message"] = f"Removed the login of {student['name']}."
                st.rerun()

    with st.expander("Delete this student"):
        st.write("This also deletes their face data and all their attendance records.")
        sure = st.checkbox("Yes, I am sure", key=f"sure_{roll}")
        if st.button("Delete student", disabled=not sure):
            db.delete_student(roll, by=me())
            st.session_state["message"] = f"Deleted {student['name']} ({roll})."
            st.rerun()


def manage_sections_and_subjects():
    """Only for teachers with full access."""
    col1, col2 = st.columns(2)
    with col1:
        st.subheader("Sections")
        counts = pd.Series([s["section"] for s in db.get_students()]).value_counts()
        st.dataframe(pd.DataFrame({"Section": db.get_sections()}).assign(
            Students=lambda t: t["Section"].map(counts).fillna(0).astype(int)), hide_index=True)
        with st.form("add_section", clear_on_submit=True):
            new_section = st.text_input("New section", placeholder="CSE-A 2nd year").strip()
            if st.form_submit_button("Add section") and new_section:
                try:
                    db.add_section(new_section, by=me())
                    st.session_state["message"] = f"Added section {new_section}."
                    st.session_state["notes"] = [
                        "Give teachers this section in PowerShell: python teachers_list.py "
                        f"assign TEACHER_ID \"{new_section}\" SUBJECT"]
                    st.rerun()
                except ValueError as error:
                    st.error(str(error))
        with st.expander("Delete an empty section"):
            gone = st.selectbox("Section", db.get_sections(), key="delete_section")
            if st.button("Delete section"):
                try:
                    db.delete_section(gone, by=me())
                    st.session_state["message"] = f"Deleted section {gone}."
                    st.rerun()
                except ValueError as error:
                    st.error(str(error))
    with col2:
        st.subheader("Subjects")
        st.write(", ".join(db.get_subjects()))
        with st.form("add_subject", clear_on_submit=True):
            new_subject = st.text_input("New subject").strip()
            if st.form_submit_button("Add subject") and new_subject:
                try:
                    db.add_subject(new_subject, by=me())
                    st.session_state["message"] = f"Added subject {new_subject}."
                    st.rerun()
                except ValueError as error:
                    st.error(str(error))


def add_more_photos(student, photos):
    embeddings = read_face_photos(photos)
    if len(embeddings) == 0:
        return
    distances = get_engine().cosine_distances(np.array(embeddings), student["embeddings"])
    if distances.min(axis=1).max() > 0.6:
        st.error(f"At least one photo does not look like {student['name']}. Nothing was saved.")
        return
    db.add_photos(student["roll"], embeddings)
    db.add_history(me(), "Added photos", student["section"], roll=student["roll"],
                   details=f"{len(embeddings)} photo(s)")
    st.session_state["message"] = f"Added {len(embeddings)} photo(s) for {student['name']}."
    st.rerun()


# ================================================================ Timetable

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def page_timetable():
    banner("🗓️ Timetable", "Weekly classes. Students see their upcoming classes from this")
    show_message_from_last_run()
    if not my_pairs():
        st.warning(NO_CLASSES)
        return

    st.subheader("Add a class")
    col1, col2 = st.columns(2)
    section, subject = choose_class((col1, col2), "timetable")
    with st.form("add_class"):
        col3, col4, col5, col6 = st.columns(4)
        day = col3.selectbox("Day", range(7), format_func=lambda d: DAYS[d])
        start = col4.time_input("Starts", time(9, 0), step=300)
        end = col5.time_input("Ends", time(10, 0), step=300)
        room = col6.text_input("Room (optional)", placeholder="Room 204").strip()
        submitted = st.form_submit_button("Add to timetable", type="primary")
    if submitted:
        if end <= start:
            st.error("The class must end after it starts.")
        else:
            try:
                db.add_timetable_class(section, day, f"{start:%H:%M}", f"{end:%H:%M}",
                                       subject, room)
                st.session_state["message"] = (
                    f"Added {subject} for {section} on {DAYS[day]}, "
                    f"{start:%H:%M}-{end:%H:%M}.")
                st.rerun()
            except ValueError as error:
                st.error(str(error))

    st.subheader(f"Weekly timetable of {section}")
    timetable = db.get_timetable(section)
    if timetable.empty:
        st.info("No classes yet. Add the first class above.")
        return
    mine = set(my_subjects(section))
    table = pd.DataFrame({
        "Remove": False, "Day": timetable["day"].map(lambda d: DAYS[d]),
        "Time": timetable["start_time"] + " - " + timetable["end_time"],
        "Subject": timetable["subject"], "Room": timetable["room"],
    })
    edited = st.data_editor(
        table, hide_index=True, disabled=[c for c in table.columns if c != "Remove"],
        # A new key after every change, so an old tick never lands on a different row.
        key="timetable_" + "_".join(map(str, timetable["id"])),
    )
    ticked = edited["Remove"] & timetable["subject"].isin(mine)
    if (edited["Remove"] & ~timetable["subject"].isin(mine)).any():
        st.warning("You can only remove classes of your own subjects.")
    chosen = timetable["id"][ticked]
    if st.button("Remove ticked classes", disabled=chosen.empty):
        db.delete_timetable_classes(chosen)
        st.session_state["message"] = f"Removed {len(chosen)} class(es)."
        st.rerun()


def upcoming_classes(roll, section, days_ahead=7):
    """Classes from now until `days_ahead` days later, from the section's weekly timetable."""
    timetable = db.get_timetable(section)
    now = datetime.now()
    rows = []
    for offset in range(days_ahead):
        day = now.date() + timedelta(days=offset)
        on_duty = db.get_on_duty_events(day.isoformat()).get(roll, "")
        for lesson in timetable[timetable["day"] == day.weekday()].itertuples():
            if offset == 0 and lesson.end_time <= f"{now:%H:%M}":
                continue    # already over today
            when = "Today" if offset == 0 else "Tomorrow" if offset == 1 else f"{day:%a %d %b}"
            if offset == 0 and lesson.start_time <= f"{now:%H:%M}":
                when = "Now"
            rows.append({"When": when, "Time": f"{lesson.start_time} - {lesson.end_time}",
                         "Subject": lesson.subject, "Room": lesson.room,
                         "OD": f"🏅 {on_duty}" if on_duty else ""})
    return pd.DataFrame(rows)


# ============================================================= Edit History

HISTORY_COLUMNS = {"at": "When", "teacher": "Teacher", "action": "What", "section": "Section",
                   "subject": "Subject", "date": "Class date", "roll": "Roll",
                   "name": "Student", "details": "Details"}


def visible_history(history):
    """Full access sees everything. Others see their own classes and their own actions."""
    if db.has_full_access(me()):
        return history
    pairs, sections = set(my_pairs()), set(my_sections())
    keep = [row.staff_id == me() or (row.section in sections and
                                     (pd.isna(row.subject) or (row.section, row.subject) in pairs))
            for row in history.itertuples()]
    return history[keep]


def page_history():
    banner("📜 Edit History", "Who took, changed or deleted attendance, and when")
    history = visible_history(db.get_history())
    if history.empty:
        st.info("Nothing has happened yet.")
        return
    col1, col2, col3 = st.columns(3)
    action = col1.selectbox("What", ["Everything"] + sorted(history["action"].unique()))
    teacher = col2.selectbox("Teacher", ["Everyone"] + sorted(history["teacher"].dropna().unique()))
    search = col3.text_input("🔍 Roll number or name").strip()
    if action != "Everything":
        history = history[history["action"] == action]
    if teacher != "Everyone":
        history = history[history["teacher"] == teacher]
    if search:
        history = history[history["roll"].fillna("").str.contains(search, case=False, regex=False)
                          | history["name"].fillna("").str.contains(search, case=False,
                                                                    regex=False)]
    shown = history[list(HISTORY_COLUMNS)].assign(at=history["at"].str.replace("T", " "))
    st.caption(f"{len(shown)} line(s), newest first. The history cannot be edited from the app.")
    st.dataframe(shown, hide_index=True, column_config=HISTORY_COLUMNS)
    st.download_button("⬇️ Download (CSV)", shown.to_csv(index=False).encode("utf-8-sig"),
                       "edit_history.csv", "text/csv")


# ============================================================ Accuracy Test

def page_accuracy():
    banner("🎯 Accuracy Test", "Measure SnapRoll on a real class photo. Nothing is saved "
                              "as attendance")
    show_message_from_last_run()
    if not my_pairs():
        st.warning(NO_CLASSES)
        return
    st.write("1. Take a class photo that was **not** used for registration.  \n"
             "2. Tick who is **really** in it.  \n"
             "3. SnapRoll scans it and compares its answer with yours.")

    section = choose_section(key="accuracy_section")
    students = db.get_students([section])
    if not students:
        st.info(f"No students in {section} yet.")
        return
    photo = st.file_uploader("Test photo", type=["jpg", "jpeg", "png"], key="accuracy_photo")
    table = pd.DataFrame({"Really in the photo": False,
                          "Roll": [s["roll"] for s in students],
                          "Name": [s["name"] for s in students]})
    edited = st.data_editor(table, hide_index=True, disabled=["Roll", "Name"],
                            key=f"accuracy_truth_{section}")
    present = set(edited["Roll"][edited["Really in the photo"]])
    with st.expander("Settings"):
        thorough = st.checkbox("Thorough scan", value=True, key="accuracy_thorough")
        anti_spoofing = st.checkbox("Proxy check", value=True, key="accuracy_spoof")
        threshold = st.slider("Match strictness", 0.20, 0.60, MATCH_DEFAULT, 0.01,
                              key="accuracy_threshold")

    if st.button("Run the test", type="primary", disabled=photo is None or not present):
        image = open_photo(photo)
        if image is not None:
            run_accuracy_test(image, students, section, present, threshold, anti_spoofing,
                              thorough)
    if st.session_state.get("accuracy"):
        show_accuracy_result(st.session_state["accuracy"])
    show_accuracy_runs()


def run_accuracy_test(image, students, section, present, threshold, anti_spoofing, thorough):
    engine = get_engine()
    started = clock.time()
    with st.spinner("Scanning the photo..."):
        results = engine.recognise(image, students, threshold, anti_spoofing, thorough)
    seconds = clock.time() - started
    marked = {r["student"]["roll"] for r in results if r["status"] == "recognised"}
    flagged = {r["student"]["roll"] for r in results if r["status"] == "spoof" and r["student"]}
    names = {s["roll"]: s["name"] for s in students}
    result = {
        "faces": len(results), "present": len(present), "seconds": seconds,
        "correct": sorted(marked & present), "missed": sorted(present - marked),
        "wrong": sorted(marked - present), "names": names,
        "flagged": sorted(flagged & present),
        "picture": cv2.cvtColor(engine.draw_results(image, results), cv2.COLOR_BGR2RGB),
    }
    db.add_accuracy_run(me(), section, len(results), len(present), len(result["correct"]),
                        len(result["missed"]), len(result["wrong"]), threshold, seconds)
    st.session_state["accuracy"] = result


def show_accuracy_result(result):
    def who(rolls):
        return ", ".join(f"{r} {result['names'].get(r, '')}" for r in rolls)

    st.subheader("Result of this photo")
    found = len(result["correct"]) / result["present"] * 100
    number_cards([
        ("✅ Correct", f"{len(result['correct'])} / {result['present']}", EMERALD),
        ("🎯 Found", f"{found:.0f}%", SKY),
        ("🔍 Missed", len(result["missed"]), AMBER),
        ("❌ Wrongly marked", len(result["wrong"]), ROSE),
        ("⏱️ Time", f"{result['seconds']:.0f} s", PURPLE),
    ])
    if result["missed"]:
        st.warning("Missed (would have to be ticked by hand): " + who(result["missed"]))
    if result["wrong"]:
        st.error("Marked present but NOT in the photo: " + who(result["wrong"]))
    if result["flagged"]:
        st.info("Missed because the proxy check thought these faces were a photo or screen: "
                + who(result["flagged"]) + ". Try again with the proxy check off to test "
                "recognition alone.")
    st.image(result["picture"], caption="Check that every name is on the right face")


def show_accuracy_runs():
    runs = db.get_accuracy_runs()
    st.subheader("All test runs")
    if runs.empty:
        st.info("No tests yet. Your first result will appear here.")
        return
    present, correct = runs["really_present"].sum(), runs["correct"].sum()
    number_cards([
        ("📷 Photos tested", len(runs), SKY),
        ("🎯 Students found", f"{100 * correct / present:.1f}%", EMERALD),
        ("❌ Wrong names per photo", f"{runs['wrong'].mean():.2f}", ROSE),
        ("⏱️ Average time", f"{runs['seconds'].mean():.0f} s", PURPLE),
    ])
    st.caption("Use these real numbers for the judges. For comparison, on the public LFW "
               "benchmark (1000 pairs) SnapRoll scored 90.9% at strictness 0.40.")
    st.dataframe(runs.assign(at=runs["at"].str.replace("T", " "))[
        ["at", "teacher", "section", "faces", "really_present", "correct", "missed", "wrong",
         "threshold", "seconds"]], hide_index=True,
        column_config={"at": "When", "teacher": "Teacher", "section": "Section",
                       "faces": "Faces", "really_present": "Really present",
                       "correct": "Correct", "missed": "Missed", "wrong": "Wrong",
                       "threshold": st.column_config.NumberColumn("Strictness", format="%.2f"),
                       "seconds": st.column_config.NumberColumn("Seconds", format="%.0f")})


# =================================================================== Backup

def page_backup():
    banner("💾 Backup & Restore", "Keep a safe copy of all the data")
    show_message_from_last_run()
    st.warning("A backup holds face data, attendance and login hashes. Keep it private, "
               "e.g. on a pen drive, and never upload it anywhere public.")

    st.subheader("Make a backup")
    if st.button("Prepare backup", type="primary"):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "backup.db"
            db.backup_to(path)
            st.session_state["backup"] = path.read_bytes()
        db.add_history(me(), "Made a backup")
    if "backup" in st.session_state:
        st.download_button("⬇️ Download backup", st.session_state["backup"],
                           f"snaproll_backup_{datetime.now():%Y-%m-%d_%H%M}.db",
                           "application/octet-stream")

    st.subheader("Restore a backup")
    st.write("This **replaces all current data** with the backup. A copy of the current data "
             f"is saved first in the **{BACKUP_FOLDER.name}** folder, just in case.")
    upload = st.file_uploader("Backup file (.db)", type=["db"], key="restore_file")
    if upload is None:
        return
    handle, temp_path = tempfile.mkstemp(suffix=".db")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(upload.getvalue())
        try:
            info = db.check_backup(temp_path)
        except ValueError as error:
            st.error(str(error))
            return
        st.info(f"This backup has {info['students']} student(s) and {info['teachers']} "
                "allowed teacher(s). If you are not on its allowed list, you will be signed out.")
        sure = st.checkbox("Yes, replace all current data with this backup")
        if st.button("Restore", disabled=not sure):
            BACKUP_FOLDER.mkdir(exist_ok=True)
            safety = BACKUP_FOLDER / f"before_restore_{datetime.now():%Y-%m-%d_%H%M%S}.db"
            db.backup_to(safety)
            db.restore_from(temp_path)
            db.add_history(me(), "Restored backup",
                           details=f"{upload.name}; old data saved as {BACKUP_FOLDER.name}/"
                                   f"{safety.name}")
            st.session_state["message"] = (f"Restored {upload.name}. The old data is in "
                                           f"{BACKUP_FOLDER.name}/{safety.name}.")
            st.rerun()
    finally:
        os.remove(temp_path)


# =========================================================== Teacher account

def page_teacher_account():
    banner("🔑 My Account", "Your details, your classes and your PIN")
    show_message_from_last_run()
    teacher = db.get_allowed_teacher(me())
    st.write(f"**Name:** {teacher['full_name'] or '-'}  \n**Teacher ID:** {teacher['staff_id']}  \n"
             f"**Email:** {teacher['email']}")

    st.subheader("My classes")
    rows = db.get_teacher_classes(me())
    if rows.empty:
        st.warning(NO_CLASSES)
    else:
        st.dataframe(pd.DataFrame({
            "Section": rows["section"].replace(db.ALL, "All sections"),
            "Subject": rows["subject"].replace(db.ALL, "All subjects")}), hide_index=True)
    if db.has_full_access(me()):
        st.caption("⭐ You have full access: every section and subject, sections, backups.")
    elif db.advisor_sections(me()):
        st.caption("🧑‍🏫 Class advisor of: " + ", ".join(db.advisor_sections(me()))
                   + ". You can give OD and manage these students.")
    st.caption("Only the admin can change your classes (in PowerShell).")

    st.subheader("Change PIN")
    if in_demo():
        st.info("The demo teacher has no PIN. Sign in normally to change yours.")
        return
    with st.form("teacher_pin", clear_on_submit=True):
        current = st.text_input("Current PIN", type="password", max_chars=auth.PIN_LENGTH)
        new = st.text_input("New PIN", type="password", max_chars=auth.PIN_LENGTH,
                            help=auth.PIN_RULE)
        repeat = st.text_input("Repeat the new PIN", type="password", max_chars=auth.PIN_LENGTH)
        if st.form_submit_button("Change PIN", type="primary"):
            if new != repeat:
                st.error("The two new PINs are different.")
            else:
                try:
                    auth.check_teacher_pin(me(), current)   # proves it is them
                    auth.set_teacher_pin(me(), new)
                    db.add_history(me(), "Changed PIN")
                    st.session_state["message"] = "PIN changed."
                    st.rerun()
                except ValueError as error:
                    st.error(str(error))


# ============================================================ Student pages

def page_my_attendance():
    banner("📈 My Attendance", "How you are doing in every subject")
    show_message_from_last_run()
    student = db.get_student_account(st.session_state["student"])
    st.subheader(f"👋 Hi, {student['name']}")
    records = db.get_attendance()
    show_attendance(records[records["roll"] == student["roll"]], student["roll"],
                    with_history=False)


def page_can_i_skip():
    banner("🤔 Can I skip?", f"Plan your leave and stay above {LOW_ATTENDANCE}%")
    student = db.get_student_account(st.session_state["student"])
    records = db.get_attendance()
    records = records[records["roll"] == student["roll"]]
    if records.empty:
        st.info("No attendance saved for you yet, so there is nothing to plan.")
        return
    upcoming = upcoming_classes(student["roll"], student["section"], days_ahead=14)

    def next_class(subject):
        if upcoming.empty:
            return ""
        lessons = upcoming[upcoming["Subject"] == subject]
        return "" if lessons.empty else f"{lessons.iloc[0]['When']}, {lessons.iloc[0]['Time']}"

    # OD counts as attended, like everywhere else in SnapRoll.
    counts = {subject: (int((group["status"] != "Absent").sum()), len(group))
              for subject, group in records.groupby("subject")}
    st.subheader("Your subjects")
    rows = []
    for subject, (attended, classes) in counts.items():
        spare = (100 * attended - LOW_ATTENDANCE * classes) // LOW_ATTENDANCE
        rows.append({
            "Subject": subject,
            "Attendance %": 100 * attended / classes,
            "Skip the next class?": "✅ Safe" if spare >= 1 else "❌ No",
            "What to do": ("Don't miss the next one" if spare == 0
                           else attendance_advice(attended, classes)),
            "Next class": next_class(subject),
        })
    st.dataframe(pd.DataFrame(rows), hide_index=True, column_config={
        "Attendance %": st.column_config.ProgressColumn(format="%.1f%%", min_value=0,
                                                        max_value=100)})

    st.subheader("🧮 Plan it")
    subject = st.selectbox("Subject", list(counts))
    attended, classes = counts[subject]
    col1, col2 = st.columns(2)
    skip = col1.slider("Classes I will miss", 0, 10, 1)
    then = col2.slider("Then classes I will attend", 0, 20, 0)
    now_pct = 100 * attended / classes
    after_att, after_classes = attended + then, classes + skip + then
    after_pct = 100 * after_att / after_classes
    overall_att = int((records["status"] != "Absent").sum()) + then
    overall_pct = 100 * overall_att / (len(records) + skip + then)
    safe = 100 * after_att >= LOW_ATTENDANCE * after_classes
    number_cards([
        (f"📊 {subject} now", f"{now_pct:.1f}%", SKY),
        ("🔮 After your plan", f"{after_pct:.1f}%", EMERALD if safe else ROSE),
        ("📈 Change", f"{after_pct - now_pct:+.1f}%", PURPLE),
        ("🎓 Overall after", f"{overall_pct:.1f}%",
         EMERALD if overall_pct >= LOW_ATTENDANCE else ROSE),
    ])
    if safe:
        left = (100 * after_att - LOW_ATTENDANCE * after_classes) // LOW_ATTENDANCE
        st.success(f"✅ Safe! {subject} stays at or above {LOW_ATTENDANCE}%. "
                   + (f"After that you can still miss {left} more." if left else
                      "But after that you cannot miss any more."))
    else:
        st.error(f"❌ {subject} drops below {LOW_ATTENDANCE}%. Then you "
                 f"{attendance_advice(after_att, after_classes).lower()} classes in a row "
                 "to get back.")
    if next_class(subject):
        st.caption(f"⏰ Your next {subject} class: {next_class(subject)}.")
    st.caption("🏅 OD counts as attended. This is only a plan: your teacher still marks "
               "the real attendance.")


def page_upcoming():
    banner("🗓️ Upcoming Classes", "Your classes for the next 7 days")
    student = db.get_student_account(st.session_state["student"])
    classes = upcoming_classes(student["roll"], student["section"])
    if classes.empty:
        st.info("No upcoming classes. Your teacher has not added the timetable yet.")
        return
    first = classes.iloc[0]
    number_cards([
        ("⏰ Next class", first["Subject"], EMERALD),
        ("🕘 When", f"{first['When']}, {first['Time'][:5]}", SKY),
        ("📚 Next 7 days", f"{len(classes)} classes", PURPLE),
    ])
    if (classes["OD"] != "").any():
        st.info("🏅 You are on OD for some of these classes. They still count as attended.")
    else:
        classes = classes.drop(columns="OD")
    st.dataframe(classes, hide_index=True)


def page_student_account():
    banner("🔑 My Account", "Your details and your password")
    show_message_from_last_run()
    student = db.get_student_account(st.session_state["student"])
    st.write(f"**Name:** {student['name']}  \n**Roll number:** {student['roll']}  \n"
             f"**Section:** {student['section']}  \n**Email:** {student['email']}  \n"
             f"**Department:** {student['department']}, year {student['year']}")
    st.caption("Wrong details? Ask your teacher.")

    st.subheader("Change password")
    with st.form("student_password", clear_on_submit=True):
        current = st.text_input("Current password", type="password")
        new = st.text_input("New password", type="password", help=auth.PASSWORD_RULE)
        repeat = st.text_input("Repeat the new password", type="password")
        if st.form_submit_button("Change password", type="primary"):
            if new != repeat:
                st.error("The two new passwords are different.")
            else:
                try:
                    auth.student_login(student["roll"], current)  # proves it is them
                    auth.set_student_password(student["roll"], new)
                    st.session_state["message"] = "Password changed."
                    st.rerun()
                except ValueError as error:
                    st.error(str(error))


# ===================================================================== Menu

TAKE, REGISTER, DASHBOARD = "📸 Take Attendance", "🧑‍🎓 Register Student", "📊 Dashboard"


def teacher_pages(staff_id):
    """The menu of one teacher. Some pages need more rights (see 'Who may do what')."""
    advisor = bool(db.advisor_sections(staff_id))
    pages = {
        "🏠 Home": page_home,
        TAKE: page_take_attendance,
        REGISTER: page_register,
        DASHBOARD: page_dashboard,
        "📄 Student Report": page_student_report,
        "✏️ Edit Attendance": page_edit_attendance,
    }
    if advisor:
        pages["🏅 On Duty (OD)"] = page_on_duty
    pages["🗓️ Timetable"] = page_timetable
    if advisor:
        pages["🗂️ Manage Students"] = page_manage
    pages["📜 Edit History"] = page_history
    pages["🎯 Accuracy Test"] = page_accuracy
    if db.has_full_access(staff_id):
        pages["💾 Backup"] = page_backup
    pages["🔑 My Account"] = page_teacher_account
    return pages


# Students can only LOOK. None of these pages can change attendance.
STUDENT_PAGES = {
    "📈 My Attendance": page_my_attendance,
    "🤔 Can I skip?": page_can_i_skip,
    "🗓️ Upcoming Classes": page_upcoming,
    "🔑 My Account": page_student_account,
}

db.init_db()

# Checked on every click: a teacher taken off the allowed list, or a student whose
# login was removed, is signed out at once.
if "teacher" in st.session_state and not db.get_allowed_teacher(st.session_state["teacher"]):
    log_out()
    st.session_state["front_error"] = ("You were signed out because you are not on the "
                                       "allowed teachers list.")
if "student" in st.session_state and not db.get_student_account(st.session_state["student"]):
    log_out()
    st.session_state["front_error"] = ("You were signed out because your login was removed. "
                                       "Please create a new account.")

# Nothing below st.stop() runs, so no page can open without signing in.
if "teacher" not in st.session_state and "student" not in st.session_state:
    page_front()
    st.stop()

st.sidebar.title("🎓 SnapRoll")
if in_demo():
    st.sidebar.warning("🎬 **Demo mode.** Sample data only. Your real data is not touched.")
if "teacher" in st.session_state:
    teacher = db.get_allowed_teacher(st.session_state["teacher"])
    pages = teacher_pages(teacher["staff_id"])
    if st.session_state.get("menu") not in pages:   # e.g. the admin took a right away
        st.session_state.pop("menu", None)
    page = st.sidebar.radio("Menu", list(pages), key="menu")
    st.sidebar.divider()
    st.sidebar.markdown(f"**👩‍🏫 {teacher['full_name'] or teacher['staff_id']}**")
    st.sidebar.caption(f"Teacher · {teacher['staff_id']}")
else:
    student = db.get_student_account(st.session_state["student"])
    pages = STUDENT_PAGES
    page = st.sidebar.radio("Menu", list(pages), key="student_menu")
    st.sidebar.divider()
    st.sidebar.markdown(f"**🎓 {student['name']}**")
    st.sidebar.caption(f"Student · {student['roll']} · {student['section']}  \n"
                       f"{student['department']}, year {student['year']}")
if in_demo():
    st.sidebar.button("🔄 Reset demo data", on_click=reset_demo,
                      help="Throw away changes made in the demo and start fresh.")
st.sidebar.button("🚪 Log out" if not in_demo() else "🚪 Leave demo", on_click=log_out)
pages[page]()
