"""
benchmark_lfw.py - test SnapRoll's face matching on a famous public dataset.

LFW ("Labeled Faces in the Wild") has 13,000 photos of 5,700 public figures. Its
standard test is a list of photo PAIRS: half show the same person twice, half show
two different people. For every pair SnapRoll says "same" or "different", and we
count how often it is right. This is the test used in research papers, so the
result can be compared with them.

Run it in the project folder with the venv active:

    python benchmark_lfw.py                 # 300 pairs, about 10 minutes
    python benchmark_lfw.py --pairs 1000    # more pairs = more reliable, slower
    python benchmark_lfw.py --all           # all 6000 pairs (a few hours)

The first run downloads LFW (about 240 MB) into the datasets folder. Nothing is
added to attendance.db: these are not your students.

Note: LFW photos are of public figures in news photos. A real classroom (small,
far-away faces, mixed lighting) is harder, so also run accuracy_test.py on a
real class photo.
"""

import argparse
import hashlib
import random
import tarfile
import time
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

import face_engine as fe

DATA_DIR = Path(__file__).with_name("datasets") / "lfw"

# The same files scikit-learn uses, with checksums so a broken or changed
# download is noticed.
ARCHIVE = ("https://ndownloader.figshare.com/files/5976015", "lfw-funneled.tgz",
           "1b42dfed7d15c9b2dd63d5e5840c86ad")
PAIRS = ("https://ndownloader.figshare.com/files/5976006", "pairs.txt",
         "9f1ba174e4e1c508ff7cdf10ac338a7d")


# ------------------------------------------------------------------ download

def md5(path):
    digest = hashlib.md5()
    with open(path, "rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def download(url, path, checksum):
    """Download a file once. Later runs reuse it."""
    if path.exists() and md5(path) == checksum:
        return
    print(f"Downloading {path.name} ...")
    part = path.with_suffix(".part")

    def progress(blocks, block_size, total):
        if total > 0 and blocks % 500 == 0:
            print(f"  {min(100, blocks * block_size * 100 // total)}%", flush=True)

    urllib.request.urlretrieve(url, part, progress)
    if md5(part) != checksum:
        part.unlink()
        raise SystemExit(f"{path.name} did not download correctly. Please run again.")
    part.replace(path)


def prepare(archive=None):
    """Make sure the photos and the pairs list are in datasets/lfw. Returns the photo folder."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    photos = DATA_DIR / "lfw_funneled"
    download(PAIRS[0], DATA_DIR / PAIRS[1], PAIRS[2])
    if not photos.is_dir():
        if archive is None:
            archive = DATA_DIR / ARCHIVE[1]
            download(ARCHIVE[0], archive, ARCHIVE[2])
        elif md5(archive) != ARCHIVE[2]:
            raise SystemExit(f"{archive} is not the official LFW archive.")
        print("Unpacking the photos (about a minute) ...")
        with tarfile.open(archive) as tar:
            # filter="data" refuses files that try to escape the target folder.
            tar.extractall(DATA_DIR, filter="data")
    return photos


def read_pairs():
    """Return a list of (photo_a, photo_b, same_person) from pairs.txt."""
    def photo(name, number):
        return f"{name}/{name}_{int(number):04d}.jpg"

    pairs = []
    lines = (DATA_DIR / PAIRS[1]).read_text().splitlines()[1:]   # line 1 is a header
    for line in lines:
        parts = line.split()
        if len(parts) == 3:      # same person: name, photo 1, photo 2
            pairs.append((photo(parts[0], parts[1]), photo(parts[0], parts[2]), True))
        elif len(parts) == 4:    # different people: name 1, photo, name 2, photo
            pairs.append((photo(parts[0], parts[1]), photo(parts[2], parts[3]), False))
    return pairs


# ------------------------------------------------------------------- testing

def embedding(path):
    """The embedding of the main face in an LFW photo, or None if no face is found."""
    image = fe.load_image(path)
    # If no face is found at normal size, try once more exactly like the app does.
    # LFW faces are big, so the photo does not need enlarging first (about 5 times
    # faster). The face boxes and eye positions are then used exactly as in the app.
    faces = fe.detect_faces(image, thorough=False, enlarge=False) or \
        fe.detect_faces(image, thorough=False)
    if not faces:
        return None
    # LFW photos are cropped around the named person, so take the face nearest
    # the middle (other people may be in the background).
    height, width = image.shape[:2]

    def distance_from_middle(face):
        x, y, w, h = face["box"]
        return (x + w / 2 - width / 2) ** 2 + (y + h / 2 - height / 2) ** 2

    return fe.embed_faces(image, [min(faces, key=distance_from_middle)])[0]


def main():
    parser = argparse.ArgumentParser(description="Accuracy test on the public LFW dataset.")
    parser.add_argument("--pairs", type=int, default=300,
                        help="how many pairs to test (half same, half different)")
    parser.add_argument("--all", action="store_true", help="test all 6000 pairs")
    parser.add_argument("--threshold", type=float, default=fe.DEFAULT_THRESHOLD,
                        help=f"match limit used by the app (default {fe.DEFAULT_THRESHOLD})")
    parser.add_argument("--archive", type=Path,
                        help="an lfw-funneled.tgz you already downloaded")
    args = parser.parse_args()

    photos = prepare(args.archive)
    pairs = read_pairs()
    if not args.all:
        # Same number of "same" and "different" pairs, always the same ones (seed 0),
        # so two runs can be compared.
        rng = random.Random(0)
        half = max(1, args.pairs // 2)
        pairs = (rng.sample([p for p in pairs if p[2]], half)
                 + rng.sample([p for p in pairs if not p[2]], half))

    cache, rows, started = {}, [], time.time()
    print(f"Testing {len(pairs)} pairs ...")
    for number, (a, b, same) in enumerate(pairs, start=1):
        for path in (a, b):
            if path not in cache:
                cache[path] = embedding(photos / path)
        if cache[a] is None or cache[b] is None:
            distance = None       # a face was not found: counted as a mistake
        else:
            distance = float(fe.cosine_distances(cache[a][None], cache[b][None])[0, 0])
        rows.append({"photo_a": a, "photo_b": b, "same_person": same, "distance": distance})
        if number % 25 == 0:
            print(f"  {number}/{len(pairs)} pairs, {time.time() - started:.0f} s", flush=True)

    results = pd.DataFrame(rows)
    results.to_csv(Path(__file__).with_name("lfw_results.csv"), index=False)
    report(results, args.threshold, time.time() - started)


def correct(results, threshold):
    """Which pairs were judged right at this threshold. No face found = wrong."""
    said_same = results["distance"] < threshold
    found = results["distance"].notna()
    return found & (said_same == results["same_person"])


def report(results, threshold, seconds):
    same = results[results["same_person"]]
    different = results[~results["same_person"]]
    right = correct(results, threshold)
    accepted = (same["distance"] < threshold).sum()
    wrong_match = (different["distance"] < threshold).sum()
    no_face = results["distance"].isna().sum()

    # Which threshold would have given the best result on these pairs?
    limits = np.round(np.arange(0.20, 0.61, 0.01), 2)
    scores = [correct(results, limit).mean() for limit in limits]
    best = limits[int(np.argmax(scores))]

    print("\n================ LFW benchmark ================")
    print(f"Pairs tested           : {len(results)} ({len(same)} same person, "
          f"{len(different)} different people)")
    print(f"Match limit (threshold): {threshold}")
    print(f"ACCURACY               : {right.mean() * 100:.1f}%")
    print(f"Same person recognised : {accepted}/{len(same)} "
          f"({accepted / len(same) * 100:.1f}%)")
    print(f"Strangers wrongly matched: {wrong_match}/{len(different)} "
          f"({wrong_match / len(different) * 100:.1f}%)")
    if no_face:
        print(f"Photos with no face found: {no_face} pair(s), counted as mistakes")
    print(f"Best threshold here    : {best} gives {max(scores) * 100:.1f}%")
    print(f"Time                   : {seconds / 60:.1f} minutes")
    print("Details saved to lfw_results.csv")
    print("===============================================")
    print("\nTo the judges: \"On the standard LFW face-verification benchmark "
          f"({len(results)} pairs), SnapRoll's matching was {right.mean() * 100:.1f}% accurate "
          f"and wrongly matched strangers in {wrong_match / len(different) * 100:.1f}% of pairs.\"")


if __name__ == "__main__":
    main()
