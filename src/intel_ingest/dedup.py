"""Atomic local state and cross-day candidate deduplication."""

import datetime as dt
import fcntl
import json
import os
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .config import object_value, read_json


def read_state(path):
    return object_value(read_json(path), "local state") if path.exists() else {}


def write_text(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            if path.is_file():
                os.fchmod(stream.fileno(), stat.S_IMODE(path.stat().st_mode))
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def write_json(path, data):
    write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


@contextmanager
def state_lock(directory, name):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / name).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def load_seen(path, today, retention_days=90):
    cutoff = (today - dt.timedelta(days=retention_days)).isoformat()
    return {key: value for key, value in read_state(path).items()
            if isinstance(value, str) and cutoff <= value}


def partition(items, seen):
    ranked = sorted(items, key=lambda row: (row["score"], row["published_at"]), reverse=True)
    unique = {}
    for item in ranked:
        unique.setdefault(item["id"], item)
    return ([item for key, item in unique.items() if key not in seen],
            [item for key, item in unique.items() if key in seen])
