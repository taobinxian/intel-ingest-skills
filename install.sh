#!/bin/sh
set -eu
repo_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
exec python3 - "$repo_dir" "$@" <<'PY'
import argparse
import os
import shutil
import sys
from pathlib import Path

repo = Path(sys.argv[1]).resolve()
parser = argparse.ArgumentParser(description="Install intel-ingest skills and CLI links.")
parser.add_argument("--skill-dir", action="append", type=Path)
parser.add_argument("--bin-dir", type=Path, default=Path.home() / ".local" / "bin")
parser.add_argument("--dry-run", action="store_true")
args = parser.parse_args(sys.argv[2:])

home = Path.home()
codex = Path(os.environ.get("CODEX_HOME") or home / ".codex")
roots = [home / ".agents", codex, home / ".claude", home / ".cursor",
         home / ".gemini" / "antigravity"]
destinations = args.skill_dir or [root / "skills" for root in roots if root.is_dir()]
destinations = list(dict.fromkeys(directory.expanduser().resolve()
                                  for directory in destinations or [home / ".agents" / "skills"]))
bin_dir = args.bin_dir.expanduser().resolve()
skills = sorted(path for path in (repo / "skills").iterdir() if (path / "SKILL.md").is_file())
copies = [(skill, directory / skill.name) for directory in destinations for skill in skills]
links = [(repo / "scripts" / name, bin_dir / name) for name in ("intel-radar", "intel-curator")]

for source, target in copies:
    if target.is_symlink() or (target.exists() and not target.is_dir()) or source == target:
        parser.error(f"cannot install into {target}")
    if target.is_dir() and any(path.is_symlink() for path in target.rglob("*")):
        parser.error(f"skill destination contains a symlink: {target}")
for source, target in links:
    if (target.exists() or target.is_symlink()) and (
        not target.is_symlink() or target.resolve() != source
    ):
        parser.error(f"CLI destination already in use: {target}")

for source, target in copies:
    print(f"{source.name} -> {target}")
    if not args.dry_run:
        shutil.copytree(source, target, dirs_exist_ok=True)
for source, target in links:
    print(f"{target} -> {source}")
    if not args.dry_run and not target.is_symlink():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(source)
PY
