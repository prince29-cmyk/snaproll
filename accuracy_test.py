"""
accuracy_test.py - measure how well SnapRoll recognises a real class photo.

Example (PowerShell, with the venv active):
    python accuracy_test.py class.jpg --present 101,102,105

--present is the list of roll numbers of the students who are REALLY in the photo.
Use a photo that was NOT used for registration, or the score will look too good.

This script only reads the registered students. It never changes attendance.
"""

import argparse
import sys
import time
from pathlib import Path

import cv2

import database as db
import face_engine as engine

RESULT_PHOTO = Path(__file__).with_name("accuracy_result.jpg")


def read_arguments():
    parser = argparse.ArgumentParser(description="Measure SnapRoll's accuracy on one photo.")
    parser.add_argument("photo", help="the class photo to test")
    parser.add_argument("--present", required=True,
                        help="roll numbers really in the photo, e.g. 101,102,105")
    parser.add_argument("--quick", action="store_true", help="use the quick scan")
    parser.add_argument("--no-proxy-check", action="store_true",
                        help="test face recognition only, without anti-spoofing")
    parser.add_argument("--threshold", type=float, default=engine.DEFAULT_THRESHOLD,
                        help="match strictness (default: %(default)s)")
    return parser.parse_args()


def percent(part, whole):
    return f"{100 * part / whole:.1f}%" if whole else "n/a"


def names(rolls):
    """Turn a set of roll numbers into text for the report."""
    return "  -> " + ", ".join(sorted(rolls)) if rolls else ""


def main():
    args = read_arguments()
    db.init_db()
    students = db.get_students()
    if not students:
        sys.exit("No students are registered yet. Register them in the app first.")

    # Roll numbers are saved in capitals by the app, so compare in capitals.
    present = {roll.strip().upper() for roll in args.present.split(",") if roll.strip()}
    registered = {s["roll"] for s in students}
    not_registered = present - registered
    if not_registered:
        # A typing mistake here would make the score wrong, so stop.
        sys.exit("These roll numbers are not registered: " + ", ".join(sorted(not_registered)))
    if not present:
        sys.exit("--present is empty. Give at least one roll number.")

    try:
        image = engine.load_image(args.photo)
    except OSError:
        sys.exit(f"Could not open the photo: {args.photo}")

    print("Scanning the photo. This can take up to a minute...")
    start = time.time()
    results = engine.recognise(image, students, args.threshold,
                               anti_spoofing=not args.no_proxy_check,
                               thorough=not args.quick)
    seconds = time.time() - start

    # Compare SnapRoll's answer with the truth.
    marked = {r["student"]["roll"] for r in results if r["status"] == "recognised"}
    flagged = {r["student"]["roll"] for r in results
               if r["status"] == "spoof" and r["student"]}
    correct = marked & present
    missed = present - marked
    wrong = marked - present
    absent = registered - present

    print()
    print("=============== SnapRoll accuracy report ===============")
    print(f"Photo                        : {Path(args.photo).name}")
    print(f"Scan                         : {'quick' if args.quick else 'thorough'}, "
          f"{seconds:.0f} seconds, threshold {args.threshold}")
    print(f"Proxy check                  : {'off' if args.no_proxy_check else 'on'}")
    print(f"Registered students          : {len(registered)}")
    print(f"Faces found                  : {len(results)}")
    print()
    print(f"Students really in the photo : {len(present)}")
    print(f"Correctly marked present     : {len(correct)}  ({percent(len(correct), len(present))})")
    print(f"Missed                       : {len(missed)}{names(missed)}")
    print()
    print(f"Students really absent       : {len(absent)}")
    print(f"Wrongly marked present       : {len(wrong)}{names(wrong)}")
    if flagged & present:
        print(f"Missed due to proxy warning  : {len(flagged & present)}{names(flagged & present)}")
    print("========================================================")

    cv2.imwrite(str(RESULT_PHOTO), engine.draw_results(image, results))
    print(f"Marked photo saved as {RESULT_PHOTO.name}. Check that each name is on the right face.")


if __name__ == "__main__":
    main()
