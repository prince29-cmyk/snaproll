"""
Automatic tests for the SnapRoll website (server.py).

They run on GitHub after every push (.github/workflows/tests.yml) and on your
laptop with:   python -m unittest discover tests -v

Only demo data is used (made-up students, random face numbers), so no real
faces or photos are needed, and your own attendance.db is never touched: every
test run uses its own folder that is deleted afterwards.
"""

import asyncio
import hashlib
import http.cookiejar
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = Path(tempfile.mkdtemp(prefix="snaproll_test_"))
os.environ.update(SNAPROLL_DB=str(WORK / "real.db"), SNAPROLL_DEMO_DB=str(WORK / "demo.db"),
                  SNAPROLL_BACKUPS=str(WORK / "backups"))
sys.path.insert(0, str(ROOT))

import demo_data  # noqa: E402  (after the environment is set)
import server     # noqa: E402

TODAY = date.today().isoformat()
SECTION = "CSE-A 2nd year"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    """Runs `python server.py` on a free port, with the test folder's databases."""

    def __init__(self, lan=False):
        self.port = free_port()
        env = dict(os.environ, SNAPROLL_PORT=str(self.port), SNAPROLL_BIND="127.0.0.1",
                   SNAPROLL_LAN="1" if lan else "0", PYTHONIOENCODING="utf-8")
        self.log = open(WORK / "server.log", "a")
        self.process = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env,
                                        stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(120):
            try:
                urllib.request.urlopen(self.url("/api/me"), timeout=2)
                return
            except OSError:
                time.sleep(0.5)
        self.stop()
        raise RuntimeError("server.py did not start; see " + str(WORK / "server.log"))

    def url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def stop(self):
        self.process.terminate()
        self.process.wait(15)
        self.log.close()


class Browser:
    """One visitor with their own cookies."""

    def __init__(self, server_):
        self.server = server_
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def call(self, method, path, body=None, header=True, **query):
        if query:
            path += "?" + urllib.parse.urlencode(query)
        headers = {"Content-Type": "application/json"}
        if header:
            headers["X-SnapRoll"] = "1"
        data = json.dumps(body or {}).encode() if method == "POST" else None
        request = urllib.request.Request(self.server.url(path), data=data, method=method,
                                         headers=headers)
        try:
            response = self.opener.open(request, timeout=120)
            raw, status, head = response.read(), response.status, response.headers
        except urllib.error.HTTPError as error:
            raw, status, head = error.read(), error.code, error.headers
        try:
            return status, json.loads(raw), head
        except ValueError:
            return status, raw, head

    def get(self, path, **query):
        status, data, _ = self.call("GET", path, **query)
        return status, data

    def post(self, path, body=None, header=True):
        status, data, _ = self.call("POST", path, body, header)
        return status, data


def setUpModule():
    demo_data.build()          # the demo database every test uses


def tearDownModule():
    shutil.rmtree(WORK, ignore_errors=True)


class WebsiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Server()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def teacher(self):
        b = Browser(self.server)
        self.assertEqual(b.post("/api/demo", {"role": "teacher"})[0], 200)
        return b

    def student(self):
        b = Browser(self.server)
        self.assertEqual(b.post("/api/demo", {"role": "student"})[0], 200)
        return b

    # ---------------------------------------------------------------- basics
    def test_front_page_and_security_headers(self):
        status, page, head = Browser(self.server).call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"SnapRoll", page)
        self.assertIn(b"theme.js", page)
        self.assertIn("default-src 'self'", head["Content-Security-Policy"])
        self.assertEqual(head["X-Frame-Options"], "DENY")

    def test_post_without_snaproll_header_is_refused(self):
        self.assertEqual(Browser(self.server).post("/api/demo", {"role": "teacher"},
                                                   header=False)[0], 400)

    def test_not_signed_in(self):
        status, data = Browser(self.server).get("/api/t/home")
        self.assertEqual(status, 401)
        self.assertTrue(data["signed_out"])

    # ---------------------------------------------------------------- teacher
    def test_teacher_pages(self):
        t = self.teacher()
        self.assertEqual(t.get("/api/me")[1]["role"], "teacher")
        for path, query in [("/api/t/home", {}), ("/api/t/classes", {}),
                            ("/api/t/timetable", {"section": SECTION}),
                            ("/api/t/history", {}), ("/api/t/od", {}),
                            ("/api/t/account", {})]:
            with self.subTest(path=path):
                self.assertEqual(t.get(path, **query)[0], 200)

    def test_dashboard_and_falling_warning(self):
        status, d = self.teacher().get("/api/t/dashboard", section=SECTION, subject="")
        self.assertEqual(status, 200)
        self.assertGreater(d["cards"]["students"], 0)
        rolls = [row["roll"] for row in d["falling"]]
        self.assertTrue({"CSE2306", "CSE2313"} & set(rolls), rolls)   # the demo's slipping students
        for row in d["falling"]:
            self.assertGreaterEqual(row["before"] - row["recent"], server.TREND_DROP)

    def test_student_cannot_use_teacher_pages(self):
        status, _ = self.student().get("/api/t/home")
        self.assertIn(status, (401, 403))

    # ---------------------------------------------------------------- student
    def test_student_pages(self):
        s = self.student()
        status, d = s.get("/api/s/attendance")
        self.assertEqual(status, 200)
        for path in ("/api/s/skip", "/api/s/upcoming", "/api/s/account", "/api/s/od"):
            with self.subTest(path=path):
                self.assertEqual(s.get(path)[0], 200)

    def test_teacher_cannot_use_student_pages(self):
        self.assertIn(self.teacher().get("/api/s/attendance")[0], (401, 403))

    # ---------------------------------------------------------------- QR without --lan
    def test_qr_checkin_needs_lan_mode(self):
        status, d = self.teacher().post("/api/t/checkin/start",
                                        {"section": SECTION, "subject": "Java", "date": TODAY})
        self.assertEqual(status, 400)
        self.assertIn("--lan", d["error"])


class SavedSignInTests(unittest.TestCase):
    def test_sign_in_survives_a_restart_and_sign_out_does_not(self):
        srv = Server()
        try:
            b = Browser(srv)
            b.post("/api/demo", {"role": "teacher"})
            token = next(c.value for c in b.jar if c.name == "snaproll")
        finally:
            srv.stop()
        rows = sqlite3.connect(WORK / "sessions.db").execute(
            "SELECT token_hash, data FROM sessions").fetchall()
        self.assertTrue(any(r[0] == hashlib.sha256(token.encode()).hexdigest() for r in rows))
        self.assertFalse(any(token in r[0] + r[1] for r in rows), "raw token must not be saved")

        srv = Server()                                  # restart
        try:
            b.server = srv
            self.assertEqual(b.get("/api/me")[1].get("role"), "teacher")
            b.post("/api/sign-out")
        finally:
            srv.stop()
        srv = Server()                                  # restart again
        try:
            b.server = srv
            self.assertFalse(b.get("/api/me")[1].get("role"))
        finally:
            srv.stop()


class QrCheckinTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Server(lan=True)

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def test_full_check_in(self):
        t = Browser(self.server)
        t.post("/api/demo", {"role": "teacher"})
        status, d = t.post("/api/t/checkin/start",
                           {"section": SECTION, "subject": "Java", "date": TODAY})
        self.assertEqual(status, 200)
        self.assertTrue(d["qr"].startswith("data:image/svg+xml;base64,"))
        code = d["link"].split("#/checkin/")[1]

        phone = Browser(self.server)
        self.assertEqual(phone.get("/api/checkin/info", code=code)[1]["subject"], "Java")
        wrong = phone.post("/api/checkin", {"code": code, "roll": "CSE2301", "password": "nope"})
        self.assertEqual(wrong[0], 400)
        ok = phone.post("/api/checkin", {"code": code, "roll": "CSE2301",
                                         "password": demo_data.DEMO_PASSWORD})
        self.assertEqual(ok[0], 200, ok[1])
        second = phone.post("/api/checkin", {"code": code, "roll": "CSE2302",
                                             "password": demo_data.DEMO_PASSWORD})
        self.assertIn("already checked in", second[1]["error"])
        other_section = Browser(self.server).post(
            "/api/checkin", {"code": code, "roll": "CSE2401", "password": demo_data.DEMO_PASSWORD})
        self.assertIn("not in", other_section[1]["error"])
        fake = Browser(self.server).post(
            "/api/checkin", {"code": d["id"] + "-0000000000", "roll": "CSE2301",
                             "password": demo_data.DEMO_PASSWORD})
        self.assertEqual(fake[0], 400)

        listed = t.get("/api/t/checkin", id=d["id"])[1]["students"]
        self.assertEqual([s["roll"] for s in listed], ["CSE2301"])
        t.post("/api/t/checkin/stop", {"id": d["id"]})
        closed = Browser(self.server).post("/api/checkin", {"code": code, "roll": "CSE2301",
                                                            "password": demo_data.DEMO_PASSWORD})
        self.assertIn("closed", closed[1]["error"])


class InProcessTests(unittest.TestCase):
    def test_qr_code_changes_and_old_codes_stop_working(self):
        server.CHECKINS["t1"] = {"id": "t1", "closed": False, "until": time.time() + 600}
        step = int(time.time() // server.CHECKIN_STEP)
        server._find_checkin("t1-" + server._checkin_code("t1"))
        server._find_checkin("t1-" + server._checkin_code("t1", step - 1))
        with self.assertRaises(ValueError):
            server._find_checkin("t1-" + server._checkin_code("t1", step - 3))

    def test_phones_only_reach_the_check_in(self):
        async def status_of(path, client, method="GET"):
            sent, first = [], [True]
            scope = {"type": "http", "method": method, "path": path, "raw_path": path.encode(),
                     "query_string": b"", "headers": [], "client": client,
                     "server": ("127.0.0.1", 8502), "scheme": "http", "http_version": "1.1",
                     "root_path": ""}

            async def receive():
                if first[0]:
                    first[0] = False
                    return {"type": "http.request", "body": b"", "more_body": False}
                await asyncio.sleep(3600)

            async def send(message):
                sent.append(message)
            await server.app(scope, receive, send)
            return next(m["status"] for m in sent if m["type"] == "http.response.start")

        phone = ("192.168.1.23", 50000)
        for path in ("/api/t/home", "/api/t/backup", "/api/s/attendance"):
            with self.subTest(path=path):
                self.assertEqual(asyncio.run(status_of(path, phone)), 403)
        self.assertEqual(asyncio.run(status_of("/api/sign-in/teacher", phone, "POST")), 403)
        self.assertEqual(asyncio.run(status_of("/static/app.js", phone)), 200)
        self.assertEqual(asyncio.run(status_of("/api/t/home", ("127.0.0.1", 1))), 401)

    def test_daily_backup_keeps_the_newest_seven(self):
        folder = WORK / "auto_backups"
        server.BACKUP_FOLDER = folder
        shutil.copy(WORK / "demo.db", server.db.DB_PATH)
        first = server.auto_backup()
        self.assertTrue(first.exists())
        self.assertIsNone(server.auto_backup(), "only one backup a day")
        for days in range(1, 12):
            server.auto_backup(date.today() + timedelta(days=days))
        self.assertEqual(len(list(folder.glob("auto_*.db"))), server.AUTO_BACKUP_KEEP)
        self.assertFalse(list(folder.glob("*.part")))

    def test_od_letter(self):
        student = {"roll": "CSE2301", "name": "Aarav Kumar", "section": SECTION,
                   "department": "CSE", "year": 2}
        letter = server.build_letter(student, "Hackathon", "Anna University", "Chennai",
                                     date(2026, 3, 2), date(2026, 3, 3),
                                     "Our team was selected for the final round.",
                                     ["selection.pdf"], today=date(2026, 3, 1))
        for words in ("Aarav Kumar", "CSE2301", "Hackathon", "selection.pdf"):
            self.assertIn(words, letter)


if __name__ == "__main__":
    unittest.main(verbosity=2)
