"""
emailer.py - email alerts to students whose attendance is below the minimum.

SnapRoll sends the emails from a Gmail account, using a Gmail "App Password"
(NOT the normal Gmail password). Put the settings in .streamlit/secrets.toml,
which is in .gitignore, so it is never uploaded to GitHub:

    [email]
    address = "snaproll.alerts@gmail.com"
    app_password = "abcd efgh ijkl mnop"

How to get an App Password: Google Account -> Security -> turn on 2-Step
Verification -> search "App passwords" -> create one called SnapRoll.

Only Python's built-in modules are used (smtplib, tomllib), so nothing new to install.
"""

import smtplib
import ssl
import tomllib
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path

SECRETS_FILE = Path(__file__).parent / ".streamlit" / "secrets.toml"

SETUP_HELP = """Email alerts are not set up yet. To send them from a Gmail account:

1. In that Google account: **Security → 2-Step Verification** (turn it on), then search
   **App passwords** and create one called *SnapRoll*. Copy the 16 letters.
2. In the project folder, create the file **.streamlit\\secrets.toml** with:

```toml
[email]
address = "your.alerts.account@gmail.com"
app_password = "abcd efgh ijkl mnop"
```

3. Restart the app. The file is in .gitignore, so the password is never uploaded."""


def load_settings(path=None):
    """
    Return the email settings, or None if they are not filled in.
    Raises ValueError if secrets.toml has a typing mistake.
    """
    try:
        data = tomllib.loads(Path(path or SECRETS_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except tomllib.TOMLDecodeError as error:
        raise ValueError(f"There is a mistake in .streamlit/secrets.toml: {error}") from None
    email = data.get("email") or {}
    if not email.get("address") or not email.get("app_password"):
        return None
    return {
        "address": str(email["address"]).strip(),
        # Google shows the App Password in groups of 4 letters. The spaces are not part of it.
        "app_password": str(email["app_password"]).replace(" ", ""),
        "sender_name": str(email.get("sender_name", "SnapRoll Attendance")),
        "host": str(email.get("host", "smtp.gmail.com")),
        "port": int(email.get("port", 465)),
        # ssl (Gmail, port 465), starttls (port 587), or none (ONLY for a test
        # server on this laptop).
        "security": str(email.get("security", "ssl")),
    }


def alert_letter(name, percentage, advice, scope, teacher, minimum):
    """The subject line and text of one alert email."""
    subject = f"Attendance alert: {percentage:.1f}% in {scope}"
    body = (
        f"Dear {name},\n\n"
        f"Your attendance in {scope} is {percentage:.1f}%, which is below the required "
        f"{minimum}%.\n"
        f"{advice}\n\n"
        "If you were away for a college event or sports, please ask your class advisor "
        "about OD.\n\n"
        f"Regards,\n{teacher}\n\n"
        "-- \nThis email was sent by SnapRoll, the college attendance system.\n"
    )
    return subject, body


def _open(settings):
    host, port, security = settings["host"], settings["port"], settings["security"]
    if security == "ssl":
        server = smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=20)
    elif security == "starttls":
        server = smtplib.SMTP(host, port, timeout=20)
        server.starttls(context=ssl.create_default_context())
    elif security == "none" and host in ("localhost", "127.0.0.1"):
        # Unencrypted, so only allowed to a test server on this same laptop,
        # and the password is never sent.
        return smtplib.SMTP(host, port, timeout=20)
    else:
        raise ValueError("In secrets.toml, security must be ssl or starttls.")
    server.login(settings["address"], settings["app_password"])
    return server


def send(settings, letters):
    """
    Send emails. `letters` is a list of (to, subject, body).
    Returns (list of addresses sent to, {address: problem}).
    Raises ValueError if the email account cannot be reached at all.
    """
    sent, failed = [], {}
    try:
        server = _open(settings)
    except smtplib.SMTPAuthenticationError:
        raise ValueError("Gmail refused the sign-in. Check the address and the App Password "
                         "in .streamlit/secrets.toml.") from None
    except (OSError, smtplib.SMTPException) as error:
        raise ValueError(f"Could not reach the email server: {error}") from None
    with server:
        for to, subject, body in letters:
            message = EmailMessage()
            message["From"] = formataddr((settings["sender_name"], settings["address"]))
            message["To"] = to
            message["Subject"] = subject
            message.set_content(body)
            try:
                server.send_message(message)
                sent.append(to)
            except smtplib.SMTPException as error:
                failed[to] = str(error)
    return sent, failed
