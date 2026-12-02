#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Assemble the Playground submission outputs directory for a skill.

Why this exists
---------------
`playground submit --outputs DIR` copies DIR verbatim to `outputs/` *and*
`results/` inside the ARM bundle. The platform precheck requires a top-level
`SKILL.md` in the submitted outputs directory (so both copies carry it) and
rejects any non-text file as an unsupported Skill resource.

This script merges the generated results with the skill manifest:

    package_outputs.py --results <results_dir> --skill <SKILL.md> --out <pack_dir>

It refuses to build a directory that would fail the documented limits
(<=50 UTF-8 text files, <=500KB each, <=2MB total).
"""
import argparse
import os
import shutil
import sys

TEXT_EXT = {
    ".md", ".markdown", ".json", ".jsonl", ".txt", ".py", ".yml", ".yaml",
    ".toml", ".cfg", ".ini", ".csv", ".tex", ".bib",
}
MAX_FILES = 50
MAX_FILE_BYTES = 500 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024
SKIP_NAMES = {"__pycache__", ".DS_Store", "Thumbs.db", ".git", "node_modules", ".venv", "venv"}


def fail(message):
    print("ERROR: " + message, file=sys.stderr)
    raise SystemExit(1)


def walk_files(root):
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_NAMES)
        for name in sorted(files):
            if name in SKIP_NAMES:
                continue
            path = os.path.join(base, name)
            yield path, os.path.relpath(path, root).replace(os.sep, "/")


def validate_skill(path):
    if not os.path.isfile(path):
        fail("SKILL.md not found: %s" % path)
    with open(path, "r", encoding="utf-8") as handle:
        text = handle.read()
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        fail("SKILL.md must start with YAML frontmatter ('---')")
    end = None
    for index in range(1, min(len(lines), 60)):
        if lines[index].strip() == "---":
            end = index
            break
    if end is None:
        fail("SKILL.md frontmatter is not closed with '---'")
    head = "\n".join(lines[1:end])
    for key in ("name:", "description:"):
        if key not in head:
            fail("SKILL.md frontmatter is missing %r" % key)
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--results", required=True,
                        help="directory with generated result files (result.json etc.)")
    parser.add_argument("--skill", required=True, help="path to the skill's SKILL.md")
    parser.add_argument("--out", required=True, help="outputs directory to build (recreated)")
    args = parser.parse_args()

    results = os.path.abspath(args.results)
    skill = os.path.abspath(args.skill)
    out = os.path.abspath(args.out)

    if not os.path.isdir(results):
        fail("results directory not found: %s" % results)
    if os.path.abspath(results) == out:
        fail("--results and --out must differ")

    validate_skill(skill)

    files = []
    total = 0
    for path, rel in walk_files(results):
        if not rel.lower().endswith(tuple(TEXT_EXT)):
            fail("non-text file in results: %s" % rel)
        size = os.path.getsize(path)
        if size > MAX_FILE_BYTES:
            fail("file exceeds %d bytes: %s (%d)" % (MAX_FILE_BYTES, rel, size))
        total += size
        files.append((path, rel))

    # skill manifest + GITHUB_URL.txt (if present) are added on top
    skill_size = os.path.getsize(skill)
    if skill_size > MAX_FILE_BYTES:
        fail("SKILL.md exceeds %d bytes" % MAX_FILE_BYTES)
    total += skill_size
    files.append((skill, "SKILL.md"))

    if total > MAX_TOTAL_BYTES:
        fail("total exceeds %d bytes: %d" % (MAX_TOTAL_BYTES, total))
    if len(files) > MAX_FILES:
        fail("file count exceeds %d: %d" % (MAX_FILES, len(files)))

    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(out)

    for src, rel in files:
        dst = os.path.join(out, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)

    print("OK: packaged %d files, %d bytes -> %s" % (len(files), total, out))
    for _, rel in files:
        print("  " + rel)


if __name__ == "__main__":
    main()
