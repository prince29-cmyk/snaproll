<div align="center">

<img src="web/favicon.svg" width="96" alt="SnapRoll logo">

# SnapRoll

### Attendance for the whole class, from one photo 📸

![Python](https://img.shields.io/badge/Python-3.11-8A2B0E?style=for-the-badge&logo=python&logoColor=FFD3AC)
![Face recognition](https://img.shields.io/badge/Face_AI-Facenet512-E35336?style=for-the-badge)
![Offline](https://img.shields.io/badge/Runs-100%25_offline-9988A1?style=for-the-badge)

**90.9%** accurate &nbsp;·&nbsp; **~13 s** per class photo &nbsp;·&nbsp; **0** photos stored

<img src="docs/screenshots/landing.png" alt="SnapRoll front page" width="100%">

</div>

## 🤔 What is it?

Calling out 60 names wastes class time. With SnapRoll, the teacher **takes one photo** of
the class, SnapRoll **finds every face and marks who is present**, and the teacher
**checks the list and saves**. That's it.

## 👀 Preview

<table>
<tr>
<td width="50%"><img src="docs/screenshots/teacher_dashboard.png" alt="Dashboard"><br><b>Teacher dashboard</b>: who is below 75%</td>
<td width="50%"><img src="docs/screenshots/teacher_take.png" alt="Take attendance"><br><b>Take attendance</b>: add class photos, check, save</td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/student_skip.png" alt="Can I skip"><br><b>Student: "Can I skip?"</b>: plan leave safely</td>
<td width="50%"><img src="docs/screenshots/student_od_request.png" alt="Request OD"><br><b>Student: Request OD</b>: a letter with proofs</td>
</tr>
</table>

<details>
<summary><b>More screenshots</b> (OD approval, timetable, student page, phone)</summary>
<br>
<img src="docs/screenshots/teacher_od.png" alt="OD requests" width="49%">
<img src="docs/screenshots/teacher_timetable.png" alt="Timetable" width="49%">
<img src="docs/screenshots/student_attendance.png" alt="My attendance" width="49%">
<p align="center">
<img src="docs/screenshots/mobile_landing.png" alt="Front page on a phone" width="220">
<img src="docs/screenshots/mobile_home.png" alt="Teacher home on a phone" width="220">
</p>
</details>

> Screenshots are from demo mode, with made-up students.

## ✨ Features

**For teachers**
- 📸 Attendance from up to 3 class photos or the webcam
- 🛡️ Warns about proxies (a face that is a printed photo or a phone screen)
- 📊 Dashboard, reports, CSV download and email alerts for students below 75%
- 🏅 Approve On Duty (OD) requests and give OD for events
- 🗓️ Timetable, edit history, backup and restore

**For students**
- 📈 See your attendance % in every subject
- 🤔 "Can I skip?": how many classes you can miss
- 📝 Request OD as a formal letter with proofs

**Privacy:** 🔒 only face *numbers* (embeddings) are saved, never photos. Everything runs on your own laptop.

## 🚀 Run it (Windows)

```powershell
py -3.11 -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python server.py
```

Open **http://localhost:8502** and click **Try the live demo**. No account is needed.

## 🧠 How it works

1. **Find faces:** RetinaFace finds every face in the photo.
2. **Turn each face into numbers:** Facenet512 gives each face 512 numbers.
3. **Match:** the numbers are compared with the registered students.
4. **Proxy check:** MiniFASNet checks that the face is real, not a photo of a photo.
5. **The teacher confirms**, and the attendance is saved.

**Built with:** Python · DeepFace + ONNX Runtime · Starlette · HTML/CSS/JavaScript · SQLite

## 📖 More

Setup details, the admin commands, email alerts, accuracy tests and known limits are in the
**[Full guide](docs/GUIDE.md)**.
