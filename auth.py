"""
auth.py - signing in for teachers and students.

Teachers
--------
Teachers do not create accounts. The admin puts them on the allowed teachers list
(see teachers_list.py). They sign in with their college email + teacher ID, and then
their own 6-digit PIN. The PIN is made by the teacher at their first sign-in, so
knowing someone's email and teacher ID is not enough to get in.

Students
--------
A student creates their own account, but only after their teacher has registered
their face. Rules:
roll number : must already be registered by a teacher, one account per roll number
full name   : must match the name the teacher registered
email       : looks like name@college.edu, one account per email
department  : must be filled in
year        : 1 to 4
password    : at least 10 characters with an upper-case letter, a lower-case letter,
              a number and a symbol, and it must not contain the roll number

Passwords are never stored. We store a "hash": a scrambled version that cannot be
turned back into the password. At sign-in we scramble what was typed in the same
way and check whether the two results are equal.
"""

import hashlib
import hmac
import os
import re
import time

import database as db

MIN_PASSWORD = 10     # characters
PIN_LENGTH = 6        # digits
MAX_TRIES = 5         # wrong tries allowed before a short wait
WAIT_SECONDS = 60

PASSWORD_RULE = (f"At least {MIN_PASSWORD} characters, with an upper-case letter, "
                 "a lower-case letter, a number and a symbol (like @ # ! ?)")

PIN_RULE = (f"Exactly {PIN_LENGTH} digits. Not all the same digit (like 111111) and "
            "not a straight run (like 123456)")

EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
STAFF_ID_PATTERN = re.compile(r"[A-Z0-9/-]{2,20}")

# account -> (number of wrong tries, time of the last one). Cleared on restart.
_failed = {}


def _hash(password, salt):
    # scrypt is slow on purpose, which makes guessing many passwords impractical.
    # The salt is random, so two students with the same password get different hashes.
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)


def _same_name(a, b):
    """'anita  sharma' and 'Anita Sharma' are the same name."""
    return " ".join(a.split()).lower() == " ".join(b.split()).lower()


# -------------------------------------------------- too many wrong tries

def _check_not_locked(key):
    tries, last_try = _failed.get(key, (0, 0))
    wait = WAIT_SECONDS - (time.time() - last_try)
    if tries >= MAX_TRIES and wait > 0:
        raise ValueError(f"Too many wrong tries. Please wait {wait:.0f} seconds.")
    if tries >= MAX_TRIES:
        _failed.pop(key)       # the wait is over, start counting again


def _wrong_try(key, message):
    tries, _ = _failed.get(key, (0, 0))
    _failed[key] = (tries + 1, time.time())
    raise ValueError(message)


# --------------------------------------------------------------- teachers

def teacher_login(email, teacher_id):
    """Return the teacher ID if this email + teacher ID are on the allowed list."""
    email = (email or "").strip().lower()
    teacher_id = (teacher_id or "").strip().upper()
    key = "teacher:" + email
    _check_not_locked(key)
    if email and teacher_id and db.is_allowed(teacher_id, email):
        _failed.pop(key, None)
        return teacher_id
    _wrong_try(key, "This email and teacher ID are not on the allowed teachers list.")


def check_new_pin(pin):
    """Raise ValueError if the PIN breaks the rule or is too easy to guess."""
    if not re.fullmatch(rf"\d{{{PIN_LENGTH}}}", pin or ""):
        raise ValueError(f"The PIN must be exactly {PIN_LENGTH} digits.")
    if len(set(pin)) == 1 or pin in "0123456789" or pin in "9876543210":
        raise ValueError("This PIN is too easy to guess. Please choose another one.")


def teacher_has_pin(staff_id):
    return db.get_teacher_pin(staff_id) is not None


def set_teacher_pin(staff_id, pin):
    """Save a new PIN for a teacher (only its hash is stored)."""
    check_new_pin(pin)
    salt = os.urandom(16)
    db.set_teacher_pin(staff_id, salt, _hash(pin, salt))


def check_teacher_pin(staff_id, pin):
    """Return the teacher ID if the PIN is right. Otherwise raise ValueError."""
    key = "pin:" + staff_id
    _check_not_locked(key)
    stored = db.get_teacher_pin(staff_id)
    if stored and re.fullmatch(r"\d+", pin or "") and hmac.compare_digest(
            _hash(pin, stored[0]), stored[1]):
        _failed.pop(key, None)
        return staff_id
    _wrong_try(key, "Wrong PIN.")


# --------------------------------------------------------------- students

def check_new_password(password, roll=""):
    """Raise ValueError that lists everything the password is still missing."""
    missing = []
    if len(password) < MIN_PASSWORD:
        missing.append(f"at least {MIN_PASSWORD} characters")
    if not re.search(r"[A-Z]", password):
        missing.append("an upper-case letter")
    if not re.search(r"[a-z]", password):
        missing.append("a lower-case letter")
    if not re.search(r"[0-9]", password):
        missing.append("a number")
    if not re.search(r"[^A-Za-z0-9]", password):
        missing.append("a symbol (like @ # ! ?)")
    if missing:
        raise ValueError("The password needs " + ", ".join(missing) + ".")
    if roll and roll.lower() in password.lower():
        raise ValueError("The password must not contain your roll number.")


def create_student_account(roll, full_name, email, department, year, password):
    """Create a student's login. Returns the roll number, or raises ValueError."""
    roll = (roll or "").strip().upper()
    email = (email or "").strip().lower()
    department = (department or "").strip()

    student = db.get_student(roll) if roll else None
    if student is None:
        raise ValueError("This roll number is not registered yet. "
                         "Ask your teacher to register your face first.")
    if db.get_student_account(roll):
        raise ValueError("This roll number already has an account. Please sign in instead.")
    if not _same_name(full_name or "", student["name"]):
        raise ValueError("Your name does not match the name your teacher registered. "
                         "Type it exactly as in the college records.")
    if not EMAIL_PATTERN.fullmatch(email):
        raise ValueError("Please enter a valid email, like name@college.edu.")
    if not department or len(department) > 40:
        raise ValueError("Please choose or type your department.")
    if year not in (1, 2, 3, 4):
        raise ValueError("Please choose your year.")
    check_new_password(password, roll)

    salt = os.urandom(16)
    db.add_student_account(roll, email, department, year, salt, _hash(password, salt))
    return roll


def student_login(roll, password):
    """Return the roll number if the password is right. Otherwise raise ValueError."""
    roll = (roll or "").strip().upper()
    key = "student:" + roll
    _check_not_locked(key)
    account = db.get_student_account(roll)
    # compare_digest compares safely, without giving hints through timing.
    if account and hmac.compare_digest(_hash(password, account["salt"]),
                                       account["password_hash"]):
        _failed.pop(key, None)
        return roll
    # Same message for both cases, so nobody can find out which accounts exist.
    _wrong_try(key, "Wrong roll number or password.")


def set_student_password(roll, password):
    """Give a student a new password (used by My Account)."""
    roll = roll.strip().upper()
    check_new_password(password, roll)
    salt = os.urandom(16)
    db.update_student_password(roll, salt, _hash(password, salt))
