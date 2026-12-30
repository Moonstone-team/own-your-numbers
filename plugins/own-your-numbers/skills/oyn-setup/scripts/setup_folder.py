#!/usr/bin/env python3
"""Make the Own Your Numbers folder. It only adds what's missing: it never replaces, moves or deletes a file.

Usage: python3 setup_folder.py --folder FOLDER [--use-this-folder]

Exit 0: the folder is ready. Exit 2: it stopped before making anything, and says why. Exit 3: the computer refused part
way; it says what was made, and running it again finishes the rest.
--use-this-folder   only after the student said yes to using a folder that already has other files in it
"""
import argparse
import sys
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "assets"
FOLDERS = ("my-documents/reports", "my-documents/history", "my-documents/dashboards", "my-documents/practice", "knowledge")
FILES = {"CLAUDE.md": "folder-instructions.md", ".claude/settings.json": "folder-settings.json"}
OURS = {"my-documents", "knowledge", "CLAUDE.md", ".claude", "SETUP.md", "04-course-reference.md"}
IGNORE = {".DS_Store", "desktop.ini", "Thumbs.db", "Icon\r", ".git"}
MARK = "You are the Own Your Numbers Agent"


def stop(message):
    print(f"Stopped. Nothing was made. {message}")
    sys.exit(2)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--use-this-folder", action="store_true")
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):  # Windows would stop on an accented folder name otherwise
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    root = args.folder.expanduser().resolve()

    # Everything that could stop it we can know ahead is checked before the first write, so it doesn't leave half a folder.
    if not root.is_dir():
        stop(f"There's no folder at {root}.")
    if root == Path.home() or root == Path(root.anchor):
        stop("This is the computer's main folder, not a folder for Own Your Numbers. Make a new empty folder and open that one.")
    missing = [name for name in FILES.values() if not (ASSETS / name).is_file()]
    if missing:
        stop(f"The plugin is missing {', '.join(missing)}. Update the plugin, then try again.")
    if (root / ".claude/skills").is_dir() and any((root / ".claude/skills").glob("oyn-*")):
        stop("The first kit is here: its old skills are in .claude/skills. Take the first kit out before the plugin's version goes in.")
    others = sorted(p.name for p in root.iterdir() if p.name not in OURS | IGNORE)
    claude_md = root / "CLAUDE.md"
    if claude_md.exists() and MARK not in claude_md.read_text(encoding="utf-8", errors="replace"):
        others.append("CLAUDE.md (for something else)")
        if args.use_this_folder:
            stop("This folder's CLAUDE.md belongs to something else, and it would have to be replaced. Use a new empty folder.")
    if others and not args.use_this_folder:
        stop(f"The folder has other files in it: {', '.join(others[:8])}{' and more' if len(others) > 8 else ''}.")
    blocked = [rel for rel in (*FOLDERS, "my-documents", ".claude") if (root / rel).exists() and not (root / rel).is_dir()]
    if blocked:
        stop(f"There's a file where a folder should go: {', '.join(blocked)}.")

    made, kept = [], []
    try:
        for rel in FOLDERS:
            path = root / rel
            there = path.is_dir()
            path.mkdir(parents=True, exist_ok=True)
            (kept if there else made).append(rel + "/")
        for rel, asset in FILES.items():
            path = root / rel
            path.parent.mkdir(exist_ok=True)
            data = (ASSETS / asset).read_bytes()
            try:
                with open(path, "xb") as out:  # "x" refuses to open a file that's already there
                    out.write(data)
                made.append(rel)
            except FileExistsError:
                kept.append(rel)
    except OSError as error:
        print(f"It couldn't finish: {error.strerror or error} ({error.filename or root}).")
        print(f"Made so far: {', '.join(made) or 'nothing'}. Nothing was replaced. Once that's fixed, it's safe to run again.")
        sys.exit(3)
    print(f"Ready: {root}")
    print(f"Made: {', '.join(made) or 'nothing new'}")
    if kept:
        print(f"Already there, left as is: {', '.join(kept)}")
    if not (root / "knowledge/04-course-reference.md").exists():
        print("Still to add: knowledge/04-course-reference.md, from the course.")


if __name__ == "__main__":
    main()
