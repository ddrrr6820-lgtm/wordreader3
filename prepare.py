#!/usr/bin/env python3
"""Validate WordReader assets and prepare a GitHub Pages artifact."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import PurePosixPath
from pathlib import Path

REPO = Path(__file__).resolve().parent
ROOT = REPO / "_wr_source"
SITE = REPO / "_site"
MANIFEST = ROOT / "offline-files.json"


def fail(message: str) -> None:
    raise SystemExit("ERROR: " + message)


def validate() -> list[str]:
    if not (ROOT / "index.html").is_file():
        fail("index.html is missing")
    if not (ROOT / "sw.js").is_file():
        fail("sw.js is missing")
    if not MANIFEST.is_file():
        fail("offline-files.json is missing")
    try:
        files = json.loads(MANIFEST.read_text(encoding="utf-8"))
    except Exception as exc:
        fail(f"offline-files.json is invalid: {exc}")
    if not isinstance(files, list) or not files:
        fail("offline-files.json must be a non-empty array")

    missing = []
    for item in files:
        if not isinstance(item, str) or not item.startswith("./"):
            fail(f"invalid offline resource entry: {item!r}")
        relative = item[2:]
        if item == "./":
            continue
        path = ROOT / relative
        if not path.is_file():
            missing.append(item)
    if missing:
        fail("missing offline resources:\n" + "\n".join(missing))

    for path in ROOT.glob("*.js"):
        result = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
        if result.returncode:
            fail(f"JavaScript syntax error in {path.name}:\n{result.stderr}")

    html = (ROOT / "index.html").read_text(encoding="utf-8")
    ids = re.findall(r'\bid="([^"]+)"', html)
    duplicates = sorted({value for value in ids if ids.count(value) > 1})
    if duplicates:
        fail("duplicate HTML IDs: " + ", ".join(duplicates))

    # Verify that the Service Worker cache list and offline manifest stay aligned.
    sw = (ROOT / "sw.js").read_text(encoding="utf-8")
    match = re.search(r"const FILES=(\[.*?\]);", sw, flags=re.S)
    if not match:
        fail("could not locate FILES array in sw.js")
    worker_files = json.loads(match.group(1))
    if worker_files != files:
        fail("sw.js FILES array differs from offline-files.json")
    return files


def build(files: list[str]) -> str:
    digest = hashlib.sha256()
    digest.update((REPO / "wordreader.zip").read_bytes())
    digest.update((REPO / "prepare.py").read_bytes())
    version = "rc32-" + digest.hexdigest()[:12]

    sw = (ROOT / "sw.js").read_text(encoding="utf-8")
    sw = re.sub(r"const VERSION='[^']+';", f"const VERSION='{version}';", sw, count=1)
    (ROOT / "sw.js").write_text(sw, encoding="utf-8")

    update = (ROOT / "update-manager.js").read_text(encoding="utf-8")
    update = re.sub(r"const VERSION = '[^']+';", f"const VERSION = '{version}';", update, count=1)
    (ROOT / "update-manager.js").write_text(update, encoding="utf-8")

    version_data = {"version": version, "build": digest.hexdigest(), "channel": "stable"}
    (ROOT / "version.json").write_text(json.dumps(version_data, indent=2) + "\n", encoding="utf-8")

    if SITE.exists():
        shutil.rmtree(SITE)
    ignore = shutil.ignore_patterns(".git", ".github", "_site", "tests", "prepare.py", "*.md", "*.zip")
    shutil.copytree(ROOT, SITE, ignore=ignore)
    return version


if __name__ == "__main__":
    if ROOT.exists():
        shutil.rmtree(ROOT)
    ROOT.mkdir()
    with zipfile.ZipFile(REPO / "wordreader.zip") as archive:
        seen = set()
        for entry in archive.infolist():
            name = PurePosixPath(entry.filename)
            if name.is_absolute() or ".." in name.parts or "\\" in entry.filename or not name.parts or ":" in name.parts[0]:
                fail("unsafe ZIP path: " + entry.filename)
            if name in seen:
                fail("duplicate ZIP path: " + entry.filename)
            seen.add(name)
            if (entry.external_attr >> 16) & 0o170000 == 0o120000:
                fail("ZIP symlink not allowed")
        archive.extractall(ROOT)
    files = validate()
    if "--check" in sys.argv:
        print(f"OK: {len(files)} offline resources, JavaScript syntax, HTML IDs and Service Worker manifest")
    else:
        version = build(files)
        # Validate the generated artifact as well.
        for item in files:
            if item == "./":
                continue
            if not (SITE / item[2:]).is_file():
                fail("generated site is missing " + item)
        print(f"OK: built {version} with {len(files)} offline resources in _site/")
