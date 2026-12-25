# SnapRoll - Smart Attendance System using Face Recognition

A teacher takes one photo of the class. SnapRoll finds every face, recognises the
registered students and fills in the attendance. The teacher checks the list before
anything is saved.

## Features

- Attendance from class photos (upload up to 3, e.g. left side, right side, back rows, or
  use the webcam). A student seen in two photos is counted once
- Take Attendance fills in the section and subject from the timetable when a class is on now
- Separate attendance for each subject
- Review and correct the list before saving
- Proxy check: warns when a face looks like a printed photo or a phone screen
- Front page about the project, with **Sign in** and **Create account**
- Two kinds of users: **teachers** (sign in with college email + teacher ID from the allowed
  list) and **students** (create their own account; can only look, never change anything)
- Students see their attendance % in every subject and their upcoming classes
- Weekly timetable, entered by teachers
- Home page with today's numbers
- Dashboard with charts, search, students below 75%, and CSV download
- Student report showing how many classes a student must attend, or can miss, to stay at 75%
- Edit or delete attendance that was already saved
- On Duty (OD) for sports players and events: missed classes on the OD dates count as attended
- Privacy: only face embeddings (lists of numbers) are stored, never photos
- Accuracy benchmark on the public LFW face dataset, used to choose the match setting
- Learns new looks (beard, haircut, glasses) from class photos the teacher confirms
- **Sections** (like "CSE-A 2nd year"): each section has its own students and timetable
- **Teacher classes**: each teacher only sees the sections + subjects the admin gave them
- **Teacher PIN**: a 6-digit PIN the teacher makes at the first sign-in
- **Edit History**: who took, changed or deleted attendance, and when (old → new status)
- **Accuracy Test page**: test a real class photo in the app; every run is saved, so you
  have real accuracy numbers to show
- **Email alerts** to students below 75% (from a Gmail account)
- **Backup & Restore** of all the data
- **OD requests from students**: a student writes the request (event, organiser, venue, dates,
  reason), SnapRoll turns it into a formal letter, the student attaches 1-3 proofs (PDF/JPG/PNG),
  and the class advisor approves (OD is given automatically) or rejects with a reason
- **"Can I skip?"** page for students: how many classes they can miss in each subject, and a
  planner ("if I miss 2 and then attend 3, where will I be?")
- **Demo mode**: a separate demo database with sample students and 4 weeks of attendance,
  for showing SnapRoll without touching your real data

## Set up (Windows, PowerShell)

You need Python 3.11. Open PowerShell in this folder and run:

```powershell
py -3.11 -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

## Run

```powershell
.\venv\Scripts\Activate.ps1
python server.py
```

Then open **http://localhost:8502** in your browser. Press `Ctrl+C` in PowerShell to stop.
Only this laptop can open it (the server listens on 127.0.0.1 only).

SnapRoll is a real website: the pages (`web/` folder: HTML, CSS, JavaScript) run in the
browser and switch instantly; they ask `server.py` for data through small JSON requests.
The face models start loading in the background as soon as the server starts, so pages
open straight away and the first scan does not wait for them.

The old Streamlit version (`app.py`) still works if you ever need it:
`python -m streamlit run app.py --server.port 8503`. Both use the same database.

The first use downloads about 210 MB of AI models, so run one scan on good internet
before a demo. After that SnapRoll works offline.

## How to use

The front page explains SnapRoll and has two buttons: **Sign in** and **Create account**.

### Teachers
Teachers do not create an account. The admin adds them to the **allowed teachers list**
(below). On **Sign in**, choose *Teacher*, type your college email and teacher ID, then
your 6-digit PIN. The first time, you make the PIN yourself (not all the same digit like
111111, not a run like 123456). Change it in **My Account**. Forgot it? The admin runs
`python teachers_list.py reset-pin YOUR_ID` and you make a new one at the next sign-in.

### Students
1. The teacher registers the student's face first (**Register Student**).
2. The student clicks **Create account** and fills in:

| Field | Rule |
|---|---|
| Roll number | Must already be registered by a teacher; one account per roll number |
| Full name | Must match the name the teacher registered (capitals and extra spaces do not matter) |
| College email | Must look like `name@college.edu`; one account per email |
| Department, year | Choose from the list (or type your own department) |
| Password | At least 10 characters, with an upper-case letter, a lower-case letter, a number and a symbol; must not contain the roll number |

3. Then **Sign in** as *Student* with the roll number and password.

Students only see **My Attendance** (percentages per subject, and how many classes they
must attend or can miss), **Can I skip?** (plan missed classes and see the % before it
happens), **Request OD** (send an OD letter with proofs and follow its status), **Upcoming Classes** (next 7 days, from the timetable) and
**My Account** (change password). None of their pages can change attendance.
Forgot the password? A teacher opens **Manage Students**, picks the student and clicks
**Remove login**. The student can then create a new account; their attendance is kept.

After 5 wrong tries, that account must wait 60 seconds. Refreshing the browser page signs
you out.

### Allowed teachers list (admin only)

Only teachers on this list can sign in, take attendance or edit it. The list can only be
changed from PowerShell, never from the web page. In the project folder, with the venv
active:

```powershell
python teachers_list.py show
python teachers_list.py add T1001 anita@college.edu "Anita Sharma"
python teachers_list.py remove T1001
python teachers_list.py import teachers.csv
```

The CSV file needs the columns `staff_id,email,full_name`. Removing a teacher signs them out
on their next click. The attendance they took is kept.

**Which classes each teacher sees.** A new teacher sees nothing until the admin gives them
classes (a section + a subject; `*` means all):

```powershell
python teachers_list.py assign MAT07 "CSE-A 2nd year" Java     # one subject in one section
python teachers_list.py assign MAT07 "CSE-A 2nd year" "*"      # class advisor of CSE-A
python teachers_list.py assign T1001 "*" "*"                 # full access (admin)
python teachers_list.py unassign MAT07 "CSE-A 2nd year" Java
python teachers_list.py classes
python teachers_list.py reset-pin MAT07
```

| Teacher has | Can do |
|---|---|
| A section + subject | Take, edit and see attendance of that class; timetable; register students into that section; Accuracy Test; history of their classes |
| A section + `*` (class advisor) | Also: OD and **Manage Students** for that section (extra photos, logins, delete) |
| `*` + `*` (full access) | Everything, also: add sections and subjects, move students, **Backup & Restore**, whole history |

Teachers who were already on the list before sections existed got full access
automatically, so nobody was locked out. Sections are added in **Manage Students** by a
teacher with full access (the first section, *General*, exists already).

### Teacher pages

1. **Manage Students** - add your sections and subjects (full access).
2. **Register Student** - choose the section, add each student with 3 photos if possible.
3. **Take Attendance** - choose the section, subject and up to 3 photos, click *Find
   students*, correct any mistakes, then click *Save attendance*. If the timetable has your
   class on now (or starting in the next 10 minutes), the section and subject are already
   filled in. For a big class, take one photo of each side and one of the back rows: each
   photo is scanned on its own (about 10-15 s each) and every student is counted once.
4. **Dashboard** - see percentages and charts, download CSV files, and email the students
   below 75%.
5. **Student Report** - see one student's attendance in every subject.
6. **Edit Attendance** - correct a class that was already saved.
7. **On Duty (OD)** - at the top, the **OD requests** students sent: read the letter, open the
   proofs, then *Approve and give OD* or *Reject* (a short reason is required, the student
   sees it). Home shows how many requests are waiting. Below that, give OD yourself: choose
   the students, the sport or event, and the dates.
8. **Timetable** - add the weekly classes of each section (day, time, subject, room).
   Students see their own section's classes under **Upcoming Classes**.
9. **Edit History** - every save, change (e.g. *Absent → Present*), deleted class, OD, new or
   deleted student, email alert, backup and restore, with the teacher's name and the time.
   It cannot be edited from the app.
10. **Accuracy Test** - see below.
11. **Backup** (full access) - *Prepare backup* then *Download*; keep the file private (it
    has face data and login hashes). *Restore* checks the file first, and saves a copy of
    the current data in the `backups` folder before replacing anything.
12. **My Account** - your classes, and change your PIN.

### Email alerts (optional)
On the **Dashboard**, open *Email these students an alert*, tick the students and click
*Send*. Each student gets their %, how many classes they must attend, and your name. Only
students who created an account have an email. Set it up once:

1. In the Gmail account that will send the alerts: **Security → 2-Step Verification**
   (turn it on), then search **App passwords**, create one called *SnapRoll*, copy it.
2. Create the file `.streamlit\secrets.toml`:

```toml
[email]
address = "your.alerts.account@gmail.com"
app_password = "abcd efgh ijkl mnop"
```

3. Restart the app. `secrets.toml` is in `.gitignore`, so the password is never uploaded.
   Use the App Password, never the real Gmail password.

How OD is counted: attendance % = (present + OD) / classes held. A class missed on an OD date
shows as *OD* instead of *Absent*. OD days without a class change nothing. Removing an OD
brings back the original attendance.

Box colours: green = recognised, red = unknown, orange = possible proxy.

### SnapRoll learns new looks
If a student is not recognised (for example after shaving a beard), the review screen shows
each unknown face under **Who is this?**. Pick the student: they are marked present and,
after **Save attendance**, SnapRoll saves this look so it recognises them next time.
Students who were recognised but look a little different are learned automatically.

Safety rules: a look is only learned when the teacher kept the student *Present*, the face
passed the proxy check and is big enough, and the face is not one SnapRoll would recognise as
a different student. Each student keeps at most 7 learned looks (the newest). If a student
was ever mixed up, open **Manage Students** and click **Forget learned looks**; the
registration photos stay. Only numbers are saved, never photos.

## Measure the accuracy

**In the app:** open **Accuracy Test**, choose the section, upload a class photo that was
**not** used for registration, tick who is really in it and click *Run the test*. You get
correct / missed / wrongly marked, the time, and the marked photo. Every run is saved, and
the page shows the totals of all runs ("students found" and "wrong names per photo"): these
are the real numbers to show the judges. The test never saves attendance or learns looks,
and the photo is not kept.

**From PowerShell:** list the roll numbers of everyone really in the photo:

```powershell
python accuracy_test.py class.jpg --present 101,102,105
```

The report shows how many students were recognised, missed, or wrongly marked present.
It never changes attendance. Add `--quick` to test the quick scan, or `--no-proxy-check`
to test face recognition only.

### On the public LFW dataset

LFW ("Labeled Faces in the Wild") is the standard research test for face recognition:
pairs of photos of public figures, half showing the same person twice and half showing two
different people. The script downloads it once (about 240 MB, into `datasets/`), checks
the download, and reports how often SnapRoll's matching is right:

```powershell
python benchmark_lfw.py                 # 300 pairs, a few minutes
python benchmark_lfw.py --pairs 1000    # more reliable
python benchmark_lfw.py --all           # all 6000 pairs, about an hour
```

LFW photos are clear news photos, so a real classroom is harder. Quote both numbers.

Results on this laptop (1000 pairs): at the app's setting 0.40, **90.9% accurate**, 82.0% of
same-person pairs matched, 0.2% of strangers wrongly matched. In 400 simulated classes of 60
LFW people (48 present, 12 absent, 3 visitors), 0.40 recognised 45.6 of 48 with about one
wrong name per 50 classes. The old setting 0.35 recognised 43.2; 0.45 recognised 47.3 but gave
a wrong name about once every 9 classes. That is why 0.40 is the default.

## How it works

1. **RetinaFace** finds the faces. Large photos (thorough scan) are scanned in 4
   overlapping zoomed parts, so that small back-row faces are not missed. Registration
   photos are read from a smaller copy, which is about 3 times faster.
2. Each face is straightened using the eye positions.
3. **Facenet512** turns each face into 512 numbers (an embedding).
4. The embedding is compared with every registered student using cosine distance.
   Below 0.40 counts as a match (0.38 for faces in poor light, which are easier to mix
   up), and each student can match only one face.
5. **MiniFASNet** checks whether the face is live or a picture of a picture.

All models run on ONNX Runtime using only the CPU.

### Demo mode (for presentations)
On the front page, open **Try the demo** and click *Demo as a teacher* or *Demo as a
student*. No sign-in is needed. SnapRoll then uses `demo.db` instead of `attendance.db`, only
for that browser tab:

- 2 sections, 30 made-up students, a timetable, 4 weeks of attendance, an OD event, a few
  students below 75%, and the edit history all of that creates
- the demo students' face data is random numbers, so they can never be found in a photo.
  To show a live scan, register yourself in demo mode first
- email alerts are turned off in demo mode
- the sidebar says **Demo mode**. *Reset demo* starts fresh, *Leave demo* goes back
  to the front page. The data is rebuilt automatically once a day so the dates look fresh

Build it by hand with `python demo_data.py`.

## Files

| File | Purpose |
|---|---|
| `server.py` | The website's server: sign-in, permissions and the JSON API (`python server.py`) |
| `web/index.html`, `web/style.css`, `web/app.js` | The website itself: every page, the design and colours |
| `app.py` | The old Streamlit version (still works, not needed) |
| `face_engine.py` | Detection, embeddings, matching, proxy check, drawing |
| `auth.py` | Signing in: teachers (email + teacher ID + PIN) and students (password) |
| `teachers_list.py` | Admin tool: allowed teachers, their classes, PIN reset |
| `emailer.py` | Email alerts to students below 75% |
| `demo_data.py` | Builds `demo.db`, the sample data for demo mode |
| `database.py` | Saving and loading with SQLite |
| `accuracy_test.py` | Measures accuracy on a real class photo |
| `benchmark_lfw.py` | Accuracy test on the public LFW dataset |
| `requirements.txt` | Packages to install |
| `.streamlit/config.toml` | App settings: colours, and only this laptop can open the app |
| `attendance.db` | Your data, created on first run. Do not share or upload it |
| `demo.db` | Sample data for demo mode (made up, rebuilt daily) |
| `backups/` | Copies of the data made before a restore. Do not share or upload it |

## Known limits

- One learned look helps but does not cover every change: in a test, a new photo of a person
  whose look had changed came much closer after learning (0.68 to 0.43) but was still just
  outside the 0.40 limit. Each confirmed class teaches SnapRoll a little more.

- OD proof files (certificates etc.) are kept in the database so the advisor can check them,
  and are deleted automatically 30 days after the decision (the letter and file names stay).
  Until then they are also inside backups. Each file is checked by its content, not its name,
  so only real PDF, JPG and PNG files are accepted (5 MB each, 3 per request).
- Sign-ins are kept in the server's memory: restarting `server.py` signs everybody out, and
  a visit with no click for 8 hours is signed out too.
- The login protects the web page, not the files. Anyone who can open this folder can copy
  or change `attendance.db`, so keep your Windows account locked.
- A teacher's PIN is made at their first sign-in. Until then (and right after a
  `reset-pin`), someone who knows that teacher's email and ID could make the PIN first.
  Tell new teachers to sign in soon after being added.
- Sections and subjects cannot be renamed (add a new one and move the students).
- Moving a student to another section keeps their old attendance in the old section.
- Student emails are not verified. A classmate who knows a student's roll number and
  registered name could create that student's account first (they could only see that
  student's attendance). The teacher can remove a wrong login in **Manage Students**.
- The proxy check needs a face at least 60 pixels wide, so it skips small back-row faces.
  It can also be wrong, which is why the teacher makes the final decision.
- One attendance record per student, per subject, per day.
- Every student in a section belongs to every subject of that section.

## Problems

| Message | Fix |
|---|---|
| `An Application Control policy has blocked this file` | Windows Smart App Control blocked a package. Install the exact versions in `requirements.txt` |
| `No module named ...` | The venv is not active. Run `.\venv\Scripts\Activate.ps1` |
| `Activate.ps1 cannot be loaded` | Run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once |
