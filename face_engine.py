"""
face_engine.py - everything to do with faces.

The steps for one class photo:
  1. detect_faces   : find every face (RetinaFace)
  2. embed_faces    : turn each face into 512 numbers (Facenet512)
  3. check_spoof    : is it a live face or a printed photo / phone screen?
  4. match_faces    : compare with registered students (cosine distance)
  5. draw_results   : draw the green / red / orange boxes

All images in this file are NumPy arrays in BGR order (the OpenCV convention).
"""

import os
import sys

# This must be set BEFORE deepface is imported.
# ONNX runs all three AI models without needing TensorFlow or PyTorch.
os.environ["DEEPFACE_BACKEND_ENGINE"] = "onnx"

# DeepFace prints emojis while downloading models. Some Windows consoles cannot
# show them and would crash, so print a "?" instead.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors="replace")

import cv2
import numpy as np
from deepface import DeepFace
from deepface.modules import modeling
from PIL import Image, ImageOps

MODEL_NAME = "Facenet512"

# Two faces closer than this are treated as the same person.
# Lower = stricter (fewer wrong names), higher = looser (fewer missed students).
# 0.40 was chosen from tests on the public LFW dataset (benchmark_lfw.py):
# - 1000 photo pairs: 82.0% of same-person pairs matched (0.35: 72.8%), 0.2% of strangers.
# - 400 simulated classes of 60 LFW people (48 present, 12 absent, 3 visitors):
#   45.6 of 48 recognised (0.35: 43.2) with about 1 wrong name per 50 classes.
#   0.45 recognised 47.3 but gave a wrong name about once every 9 classes, mostly
#   to faces of people whose own match failed (for example after a big change of look).
DEFAULT_THRESHOLD = 0.40

# In poor light, faces look more alike and wrong names appear. On a very dark
# test photo 0.40 gave 1 wrong name and 0.38 gave none, so dark faces get 0.38.
DARK_THRESHOLD = 0.38
DARK_FACE = 70        # average brightness (0-255) of a face below which it counts as dark

# Registering a new student is refused when their face is closer than this to a
# student already registered. Kept strict so look-alikes can still register.
LOOKALIKE_THRESHOLD = 0.35

# Learning new looks (beard, haircut, glasses) from confirmed class photos:
LEARN_FROM = 0.25     # recognised faces closer than this already look like the student
LEARN_MAX = 0.75      # a confirmed face further than this is probably the wrong student

MIN_FACE = 20         # ignore "faces" narrower than this many pixels
MIN_SPOOF_FACE = 60   # below this width the anti-spoofing result is not reliable
TILE_PHOTO_SIZE = 1400  # photos longer than this are scanned in 4 zoomed parts

# Box colours in BGR
GREEN, RED, ORANGE = (0, 170, 0), (0, 0, 220), (0, 140, 255)


# ------------------------------------------------------------------- loading

def load_image(file):
    """
    Open an uploaded file (or a path) as a BGR image.
    Phones save photos sideways plus a "rotate me" note. exif_transpose obeys
    that note; without it, portrait photos arrive rotated and faces are missed.
    """
    image = ImageOps.exif_transpose(Image.open(file)).convert("RGB")
    return cv2.cvtColor(np.array(image), cv2.COLOR_RGB2BGR)


# ----------------------------------------------------------------- detection

_detector = []


def _retinaface():
    """Load the RetinaFace model once (the same model DeepFace uses)."""
    if not _detector:
        from retinaface import RetinaFace
        _detector.append((RetinaFace, RetinaFace.build_model()))
    return _detector[0]


def _detect_in(image, offset_x=0, offset_y=0, enlarge=True):
    """
    Run RetinaFace once. Offsets convert tile positions to photo positions.

    RetinaFace normally enlarges small photos to at least 1024 pixels first. That
    helps tiny faces, but costs about 4 times the time. enlarge=False skips it,
    which is fine when the face is big (registration photos).
    """
    retinaface, model = _retinaface()
    found = retinaface.detect_faces(image, model=model, threshold=0.9,
                                    allow_upscaling=enlarge)
    faces = []
    for item in (found.values() if isinstance(found, dict) else []):
        x1, y1, x2, y2 = (int(v) for v in item["facial_area"])
        x1, y1 = max(0, x1), max(0, y1)
        if x2 - x1 < MIN_FACE:
            continue

        def shift(point):
            return (int(point[0]) + offset_x, int(point[1]) + offset_y)

        faces.append({
            "box": (x1 + offset_x, y1 + offset_y, x2 - x1, y2 - y1),
            # RetinaFace names the eyes from the person's point of view.
            "left_eye": shift(item["landmarks"]["left_eye"]),
            "right_eye": shift(item["landmarks"]["right_eye"]),
            "confidence": float(item["score"]),
        })
    return faces


def _same_face(box_a, box_b):
    """True if two boxes cover the same face (large overlap)."""
    ax, ay, aw, ah = box_a
    bx, by, bw, bh = box_b
    overlap_w = min(ax + aw, bx + bw) - max(ax, bx)
    overlap_h = min(ay + ah, by + bh) - max(ay, by)
    if overlap_w <= 0 or overlap_h <= 0:
        return False
    # Dividing by the SMALLER box also catches half-faces cut by a tile edge.
    return overlap_w * overlap_h / min(aw * ah, bw * bh) > 0.5


def detect_faces(image, thorough=True, enlarge=True):
    """
    Find all faces, sorted left to right.

    RetinaFace shrinks big photos, so back-row faces can become too tiny to see.
    With thorough=True a large photo is scanned in 4 overlapping parts instead,
    each at a higher zoom. This is slower but finds more small faces.
    """
    height, width = image.shape[:2]
    if thorough and max(height, width) > TILE_PHOTO_SIZE:
        # Each part covers 60% of the width and height, so neighbouring parts
        # overlap by 20% of the photo. Any face smaller than that overlap is
        # complete in at least one part, so a whole-photo scan is not needed
        # (tested: same faces, about 20% faster).
        faces = []
        tile_h, tile_w = int(height * 0.6), int(width * 0.6)
        for top in (0, height - tile_h):
            for left in (0, width - tile_w):
                tile = image[top:top + tile_h, left:left + tile_w]
                faces += _detect_in(tile, left, top)
    else:
        faces = _detect_in(image, enlarge=enlarge)

    # The same face may be found several times. Keep the largest box of each.
    faces.sort(key=lambda f: f["box"][2] * f["box"][3], reverse=True)
    unique = []
    for face in faces:
        if not any(_same_face(face["box"], kept["box"]) for kept in unique):
            unique.append(face)
    return sorted(unique, key=lambda f: f["box"][0])


# ---------------------------------------------------------------- embeddings

def _crop_aligned(image, face):
    """Cut out one face, rotated so the eyes are level."""
    x, y, w, h = face["box"]
    left_eye, right_eye = face["left_eye"], face["right_eye"]
    angle = 0.0
    if left_eye and right_eye:
        # "left" is the person's own left, so it is on the right of the photo.
        angle = float(np.degrees(np.arctan2(left_eye[1] - right_eye[1],
                                            left_eye[0] - right_eye[0])))
    matrix = cv2.getRotationMatrix2D((x + w / 2, y + h / 2), angle, 1.0)
    # Move the face to the top-left corner so the output is exactly the face.
    matrix[0, 2] -= x
    matrix[1, 2] -= y
    return cv2.warpAffine(image, matrix, (w, h), flags=cv2.INTER_CUBIC)


def embed_faces(image, faces):
    """Return an array with one row of 512 numbers per face."""
    if not faces:
        return np.empty((0, 512), dtype=np.float32)
    rows = []
    for face in faces:
        result = DeepFace.represent(
            _crop_aligned(image, face),
            model_name=MODEL_NAME,
            detector_backend="skip",  # we have already found the face
        )
        rows.append(result[0]["embedding"])
    return np.array(rows, dtype=np.float32)


def _find_in_small_copy(image, short_side=640):
    """Find faces in a copy whose shorter side is 640 pixels, in full-size positions."""
    scale = min(1.0, short_side / min(image.shape[:2]))
    small = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) \
        if scale < 1 else image
    faces = _detect_in(small, enlarge=False)
    for face in faces:
        face["box"] = tuple(int(v / scale) for v in face["box"])
        face["left_eye"] = tuple(int(v / scale) for v in face["left_eye"])
        face["right_eye"] = tuple(int(v / scale) for v in face["right_eye"])
    return faces


def embedding_for_registration(image):
    """Get the embedding from a photo that must contain exactly one face."""
    # The face in a registration photo is big, so search a small copy of the photo
    # without enlarging it (about 4 times faster). The face itself is still cut
    # from the full-size photo. Only if that finds nothing, try the slow way.
    faces = _find_in_small_copy(image) or detect_faces(image, thorough=False)
    if not faces:
        raise ValueError("No face found. Use a clear, well-lit, front-facing photo.")
    if len(faces) > 1:
        raise ValueError(f"{len(faces)} faces found. Only the student should be in the photo.")
    return embed_faces(image, faces)[0]


# ------------------------------------------------------------- anti-spoofing

def check_spoof(image, face):
    """Return "real", "fake", or "too small" when the face is too small to judge."""
    if face["box"][2] < MIN_SPOOF_FACE:
        return "too small"
    model = modeling.build_model(task="spoofing", model_name="Fasnet")
    is_real, _score = model.analyze(img=image, facial_area=face["box"])
    return "real" if is_real else "fake"


# ------------------------------------------------------------------ matching

def cosine_distances(embeddings_a, embeddings_b):
    """Distance between every row of A and every row of B (0 = identical)."""
    a = embeddings_a / np.linalg.norm(embeddings_a, axis=1, keepdims=True)
    b = embeddings_b / np.linalg.norm(embeddings_b, axis=1, keepdims=True)
    return 1 - a @ b.T


def match_faces(embeddings, students, threshold=DEFAULT_THRESHOLD):
    """
    Decide who each face is. Returns one (student or None, distance) per face.

    `threshold` is one number, or a list with one number per face (dark faces
    get a stricter one). A person appears only once in a class photo, so each
    student is given to at most one face. The closest pairs are decided first.
    """
    results = [(None, None)] * len(embeddings)
    if len(embeddings) == 0 or not students:
        return results
    limits = np.broadcast_to(np.asarray(threshold, dtype=float), (len(embeddings),))

    # table[face, student] = distance to that student's closest registered photo
    table = np.column_stack([
        cosine_distances(embeddings, s["embeddings"]).min(axis=1) for s in students
    ])
    # Unknown faces still report how far away the nearest student was.
    results = [(None, float(row.min())) for row in table]

    used_faces, used_students = set(), set()
    for flat_index in np.argsort(table, axis=None):
        f, s = np.unravel_index(flat_index, table.shape)
        if table[f, s] > limits.max():
            break  # everything after this is even further away
        if table[f, s] > limits[f]:
            continue  # too far for this face's limit (it is a dark face)
        if f not in used_faces and s not in used_students:
            results[f] = (students[s], float(table[f, s]))
            used_faces.add(f)
            used_students.add(s)
    return results


# -------------------------------------------------------------- full pipeline

def face_brightness(image, box):
    """Average brightness of a face, from 0 (black) to 255 (white)."""
    x, y, w, h = box
    face = image[max(0, y):y + h, max(0, x):x + w]
    return float(cv2.cvtColor(face, cv2.COLOR_BGR2GRAY).mean()) if face.size else 0.0


def recognise(image, students, threshold=DEFAULT_THRESHOLD,
              anti_spoofing=True, thorough=True):
    """
    Process one class photo. Returns a list with one dict per face:
      box, status ("recognised" / "unknown" / "spoof"), student, distance, liveness,
      dark (True if the face was in poor light), embedding (used for learning)
    """
    faces = detect_faces(image, thorough)
    embeddings = embed_faces(image, faces)
    liveness = [check_spoof(image, f) if anti_spoofing else "not checked" for f in faces]
    # Dark faces get the stricter limit, unless the teacher chose an even stricter one.
    dark = [face_brightness(image, f["box"]) < DARK_FACE for f in faces]
    limits = np.array([min(threshold, DARK_THRESHOLD) if d else threshold for d in dark])

    # Match live and fake faces separately. Otherwise a printed photo could
    # "use up" a student who is really sitting in the class.
    results = [None] * len(faces)
    for is_fake in (False, True):
        group = [i for i, value in enumerate(liveness) if (value == "fake") == is_fake]
        matches = match_faces(embeddings[group], students, limits[group])
        for i, (student, distance) in zip(group, matches):
            status = "spoof" if is_fake else ("recognised" if student else "unknown")
            results[i] = {
                "box": faces[i]["box"],
                "status": status,
                "student": student,
                "distance": distance,
                "liveness": liveness[i],
                "dark": dark[i],
                "embedding": embeddings[i],
            }
    return results


# ------------------------------------------------------------------ learning

def learning_check(result, student, students):
    """
    May this confirmed face be saved as a new look of `student`?
    Returns (True, "") or (False, reason). Only safe faces are learned, so one
    wrong click can never teach SnapRoll the wrong person.
    """
    if result["liveness"] == "too small":
        return False, "the face is too small to learn from"
    if result["liveness"] != "real":
        return False, "the proxy check was off or not passed"
    face = np.asarray(result["embedding"])[None]
    own = float(cosine_distances(face, student["embeddings"]).min())
    if own > LEARN_MAX:
        return False, "the face looks very different, so please check it is the right student"
    # Refuse if SnapRoll would recognise this face as somebody else. A face that is
    # only a little closer to another student (but not a match) is fine: after a
    # big change of look, that is normal.
    for other in students:
        distance = float(cosine_distances(face, other["embeddings"]).min())
        if other["roll"] != student["roll"] and distance < min(own, DEFAULT_THRESHOLD):
            return False, f"the face looks like {other['name']} ({other['roll']})"
    return True, ""


# ------------------------------------------------------------------- drawing

def draw_results(image, results):
    """Return a copy of the photo with a coloured, labelled box on every face."""
    output = image.copy()
    # Scale line and text size with the photo so labels stay readable.
    scale = max(image.shape[:2]) / 1600
    line = max(1, round(3 * scale))
    font, font_size = cv2.FONT_HERSHEY_SIMPLEX, max(0.4, 0.7 * scale)

    for result in results:
        x, y, w, h = result["box"]
        student = result["student"]
        if result["status"] == "recognised":
            colour, label = GREEN, f"{student['roll']} {student['name']}"
        elif result["status"] == "spoof":
            colour = ORANGE
            label = f"PHOTO? {student['roll']}" if student else "PHOTO?"
        else:
            # The app numbers unknown faces so the teacher can say who they are.
            colour, label = RED, f"Unknown {result.get('number', '')}".strip()

        cv2.rectangle(output, (x, y), (x + w, y + h), colour, line)
        (text_w, text_h), _ = cv2.getTextSize(label, font, font_size, line)
        text_y = max(y, text_h + 2 * line)  # keep the label inside the photo
        cv2.rectangle(output, (x, text_y - text_h - 2 * line), (x + text_w, text_y), colour, -1)
        cv2.putText(output, label, (x, text_y - line), font, font_size,
                    (255, 255, 255), line, cv2.LINE_AA)
    return output
