"""
teachers_list.py - the admin's tool for the ALLOWED TEACHERS list.

Only teachers on this list can sign in (with their email + teacher ID + PIN), take
attendance or edit it. The list can only be changed here, from PowerShell, never
from the web page.

Run these in the project folder with the venv active:

    python teachers_list.py show
    python teachers_list.py add T1001 anita@college.edu "Anita Sharma"
    python teachers_list.py remove T1001
    python teachers_list.py import teachers.csv

Which classes a teacher may see and change (section + subject, * = all):

    python teachers_list.py assign T1001 "CSE-A 2nd year" Java
    python teachers_list.py assign T1001 "CSE-A 2nd year" "*"    (class advisor of CSE-A)
    python teachers_list.py assign T1001 "*" "*"                 (full access: admin)
    python teachers_list.py unassign T1001 "CSE-A 2nd year" Java
    python teachers_list.py classes

If a teacher forgets their PIN:

    python teachers_list.py reset-pin T1001

The CSV file needs the columns: staff_id,email,full_name   (full_name may be empty)

Removing a teacher signs them out on their next click. The attendance they took
is kept, so adding them again lets them back in.
"""

import argparse
import csv
import sys

import auth
import database as db


def clean(staff_id, email):
    """Same clean-up and rules as the sign-in page, so the two always match."""
    staff_id = staff_id.strip().upper()
    email = email.strip().lower()
    if not auth.STAFF_ID_PATTERN.fullmatch(staff_id):
        raise ValueError(f"'{staff_id}' is not a valid staff ID "
                         "(2-20 characters: letters, numbers, / or -).")
    if not auth.EMAIL_PATTERN.fullmatch(email):
        raise ValueError(f"'{email}' is not a valid email.")
    return staff_id, email


def describe(section, subject):
    if section == db.ALL and subject == db.ALL:
        return "FULL ACCESS (all sections, all subjects)"
    where = "all sections" if section == db.ALL else section
    what = "all subjects" if subject == db.ALL else subject
    return f"{where}: {what}"


def show():
    table = db.get_allowed_teachers()
    if table.empty:
        print("The allowed teachers list is empty. Nobody can sign in.")
        return
    table["added_at"] = table["added_at"].str[:10]
    table["has_pin"] = table["has_pin"].map({1: "yes", 0: "not yet"})
    classes = db.get_teacher_classes()
    table["classes"] = [len(classes[classes["staff_id"] == s]) for s in table["staff_id"]]
    table = table.fillna("")
    print(table.rename(columns={"staff_id": "Teacher ID", "email": "Email", "full_name": "Name",
                                "added_at": "Added", "has_pin": "PIN",
                                "classes": "Classes"})
          .to_string(index=False))
    print(f"\n{len(table)} teacher(s) allowed. See their classes with: "
          "python teachers_list.py classes")


def add(staff_id, email, full_name):
    staff_id, email = clean(staff_id, email)
    db.allow_teacher(staff_id, email, full_name.strip())
    print(f"Allowed: {staff_id}  {email}  {full_name}".rstrip())
    if db.get_teacher_classes(staff_id).empty:
        print(f"  Now give them classes, e.g.: python teachers_list.py assign {staff_id} "
              "\"CSE-A 2nd year\" Java")


def remove(staff_id):
    staff_id = staff_id.strip().upper()
    if db.remove_allowed_teacher(staff_id):
        print(f"Removed {staff_id}. They can no longer sign in.")
    else:
        print(f"{staff_id} was not on the list.")


def import_csv(path):
    added, problems = 0, 0
    # utf-8-sig also reads files saved by Excel.
    with open(path, newline="", encoding="utf-8-sig") as file:
        rows = list(csv.DictReader(file))
    if rows and not {"staff_id", "email"} <= set(rows[0]):
        sys.exit("The CSV needs the columns: staff_id,email,full_name")
    for line, row in enumerate(rows, start=2):   # line 1 is the header
        try:
            add(row["staff_id"] or "", row["email"] or "", row.get("full_name") or "")
            added += 1
        except ValueError as error:
            print(f"Line {line} skipped: {error}")
            problems += 1
    print(f"\nDone: {added} added or updated, {problems} skipped.")


def assign(staff_id, section, subject):
    staff_id = staff_id.strip().upper()
    db.assign_class(staff_id, section.strip(), subject.strip())
    print(f"{staff_id} can now use {describe(section.strip(), subject.strip())}.")


def unassign(staff_id, section, subject):
    staff_id = staff_id.strip().upper()
    if db.unassign_class(staff_id, section.strip(), subject.strip()):
        print(f"{staff_id} can no longer use {describe(section.strip(), subject.strip())}.")
    else:
        print(f"{staff_id} did not have exactly that (check the spelling, or run 'classes').")


def classes():
    table = db.get_teacher_classes()
    if table.empty:
        print("No teacher has any classes yet.")
    for staff_id, rows in table.groupby("staff_id"):
        print(staff_id)
        for row in rows.itertuples():
            print(f"   {describe(row.section, row.subject)}")
    print("\nSections:", ", ".join(db.get_sections()))
    print("Subjects:", ", ".join(db.get_subjects()))


def reset_pin(staff_id):
    staff_id = staff_id.strip().upper()
    if db.set_teacher_pin(staff_id, None, None):
        print(f"PIN of {staff_id} removed. They will make a new PIN at their next sign-in.")
    else:
        print(f"{staff_id} is not on the list.")


def main():
    parser = argparse.ArgumentParser(description="Manage the allowed teachers list.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("show", help="show the list")
    adding = commands.add_parser("add", help="allow a teacher")
    adding.add_argument("staff_id")
    adding.add_argument("email")
    adding.add_argument("full_name", nargs="?", default="")
    removing = commands.add_parser("remove", help="stop a teacher from signing in")
    removing.add_argument("staff_id")
    importing = commands.add_parser("import", help="add many teachers from a CSV file")
    importing.add_argument("csv_file")
    for name, text in (("assign", "let a teacher use a section + subject (* = all)"),
                       ("unassign", "take a section + subject away from a teacher")):
        command = commands.add_parser(name, help=text)
        command.add_argument("staff_id")
        command.add_argument("section")
        command.add_argument("subject")
    commands.add_parser("classes", help="show which classes each teacher has")
    resetting = commands.add_parser("reset-pin", help="remove a forgotten PIN")
    resetting.add_argument("staff_id")
    args = parser.parse_args()

    db.init_db()
    try:
        if args.command == "show":
            show()
        elif args.command == "add":
            add(args.staff_id, args.email, args.full_name)
        elif args.command == "remove":
            remove(args.staff_id)
        elif args.command == "import":
            import_csv(args.csv_file)
        elif args.command == "assign":
            assign(args.staff_id, args.section, args.subject)
        elif args.command == "unassign":
            unassign(args.staff_id, args.section, args.subject)
        elif args.command == "classes":
            classes()
        else:
            reset_pin(args.staff_id)
    except (ValueError, OSError) as error:
        sys.exit(f"Error: {error}")


if __name__ == "__main__":
    main()
