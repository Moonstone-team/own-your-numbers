#!/usr/bin/env python3
"""The start of every chat: prints the opening message to begin the reply with, then whether the student's course
reference is current (one message to pass on, or nothing to say).

Usage (one of):
  python check_course_reference.py --file PATH/04-course-reference.md
  python check_course_reference.py --have 2        (the number on its "Course reference version" line)
  python check_course_reference.py --have none     (the file is there, with no version line)
  python check_course_reference.py --missing

The current number and the what's-new notes are in ../course-version.json. The check never blocks a review: it always
exits 0 unless the plugin's own version file can't be read.
"""
import argparse
import json
import re
import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
VERSION_FILE = Path(__file__).resolve().parent.parent / "course-version.json"
SKILL = Path(__file__).resolve().parent.parent / "SKILL.md"
LINE = re.compile(r"^\W*Course reference version:\W*(\d+)\b", re.I | re.M)


def opening():
    """The opening message from SKILL.md, so there's one copy. In practice runs the agent often skipped it when it only
    had to remember it; printed here, it's in front of it right before the first reply."""
    found = re.search(r"(?m)^## Opening .*\n\n((?:>.*\n)+)", SKILL.read_text(encoding="utf-8"))
    return re.sub(r"(?m)^> ?", "", found.group(1)).strip() if found else None


def read_version(text):
    """The number on the version line near the top, or None. Copies from the first kit have no line."""
    found = LINE.search(text[:3000])
    return int(found.group(1)) if found else None


def message(info, have, missing=False):
    current, name = info["current"], info["file"]
    if missing:
        return (f"One quick thing: I don't see your course reference here. Download {name} from your course and add it "
                "to this project's files, put it in the knowledge folder if you use the Code tab, or attach it here. Without it I can still run your "
                "review. I just can't look up the lessons.")
    if have is not None and have > current:
        return ("One quick thing: your course reference is newer than your plugin. In Claude, open Plugins and choose "
                "Check for updates. We can keep going for now.")
    if have == current:
        return None
    yours = f"version {have}" if have is not None else "a copy with no version number, from the first kit"
    news = " ".join(n["note"] for n in sorted(info["whats_new"], key=lambda n: n["version"])
                    if n["version"] > (have or 0))
    return (f"One quick thing: your course reference is out of date. You have {yours}, and the current one is version "
            f"{current}. What's new: {news} Download the new {name} from your course and swap it for your old copy. "
            "We can keep going with the one you have.")


def main():
    parser = argparse.ArgumentParser(description="Check the student's course reference version.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--file", type=Path)
    group.add_argument("--have")
    group.add_argument("--missing", action="store_true")
    args = parser.parse_args()
    info = json.loads(VERSION_FILE.read_text(encoding="utf-8"))
    missing, have = args.missing, None
    if args.file:
        if args.file.is_file():
            have = read_version(args.file.read_text(encoding="utf-8", errors="replace"))
        else:
            missing = True
    elif args.have:
        digits = re.search(r"\d+", args.have)
        have = int(digits.group(0)) if digits else None
    words = opening()
    if words:
        print("BEGIN YOUR FIRST REPLY WITH THIS OPENING, word for word, before anything else you say. Skip it only if you "
              "already said it in this chat. Leave out its last question if they already said what they want.\n\n"
              f"{words}\n\nTHEN THE COURSE REFERENCE:")
    print(message(info, have, missing) or f"Current: version {info['current']}. Nothing to tell the student.")


if __name__ == "__main__":
    main()
