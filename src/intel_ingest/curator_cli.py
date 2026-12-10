"""Merge daily reports into approved documents or scan an inbox read-only."""

import argparse
import datetime as dt
import json
import re
import shutil
import tempfile
import unicodedata
from collections import Counter, defaultdict
from contextlib import nullcontext
from pathlib import Path

from . import config, dedup, delivery
from .radar_cli import profile_date

WEEKLY_HEADING = "## 周度增量沉淀"
DATE_PREFIX = re.compile(r"^(\d{4}-\d{2}-\d{2})[ _-]?")
CATEGORIES = ("日报", "整理稿", "方案稿", "草案", "调研稿", "其他")
PROTECTED = ("10-原始素材", "99-隐私与敏感隔离区", "密钥与访问凭证")


def safe_location(path):
    resolved = path.resolve()
    for candidate in (path.absolute(), resolved):
        if any(part.startswith(PROTECTED) for part in candidate.parts):
            raise ValueError("protected knowledge-base path")
        if candidate.name.casefold().startswith("clientsecret"):
            raise ValueError("protected credential file")
    return resolved


def target_paths(cfg):
    root = safe_location(Path(cfg["kb_root"]).expanduser())
    paths = {}
    for name in cfg["target_files"]:
        relative = Path(name)
        if relative.is_absolute() or name != relative.as_posix() or "\\" in name or ".." in relative.parts:
            raise ValueError("target whitelist must contain canonical relative paths")
        path = root / relative
        resolved = safe_location(path)
        if resolved != path or not resolved.is_relative_to(root) or path.suffix.lower() != ".md":
            raise ValueError("target whitelist contains an unsafe document path")
        if path.exists() and not path.is_file():
            raise ValueError("target document is not a regular file")
        paths[name] = path
    return root, paths


def dated_name(name):
    match = DATE_PREFIX.match(name)
    if match:
        try:
            return dt.date.fromisoformat(match[1])
        except ValueError:
            return None
    return None


def list_pending(cfg, today, state=None):
    root, paths = target_paths(cfg)
    daily = safe_location(Path(cfg["daily_dir"]).expanduser())
    state_dir = safe_location(Path(cfg["state_dir"]).expanduser())
    if not daily.is_dir():
        raise ValueError("daily_dir is not a directory")
    state_path = safe_location(state_dir / "merged_reports.json")
    state = dedup.read_state(state_path) if state is None else state
    dates = []
    pending = []
    for path in sorted(daily.rglob("*.md")):
        if path.is_symlink() or not path.is_file() or safe_location(path) != path:
            continue
        report_date = dated_name(path.name)
        if report_date and report_date > today:
            continue
        if path.relative_to(daily).as_posix() in state or str(path) in state:
            continue
        pending.append(str(path))
        if report_date:
            dates.append(report_date)
    span = f"{min(dates)} ~ {max(dates)}" if dates else ""
    output = safe_location(state_dir / "plans" / f"{today}.json")
    return {"ok": True, "today": str(today), "pending_count": len(pending), "span": span,
            "pending_files": pending, "kb_root": str(root), "target_files": list(paths),
            "plan_output_path": str(output)}


def validated_plan(path, targets):
    plan = config.object_value(config.read_json(safe_location(path)), "plan")
    summary = config.required_string(plan, "weekly_summary").strip()
    updates = plan.get("updates")
    if not isinstance(updates, list):
        raise ValueError("updates must be an array")
    checked = {}
    for row in updates:
        config.object_value(row, "update")
        name = config.required_string(row, "file")
        if name not in targets or name in checked:
            raise ValueError("plan target is outside the whitelist or repeated")
        bullets = config.strings(row.get("bullets"), "bullets")
        if not 1 <= len(bullets) <= 5:
            raise ValueError("each target must contain 1 to 5 bullets")
        clean = [" ".join(bullet.strip().removeprefix("- ").split()) for bullet in bullets]
        checked[name] = list(dict.fromkeys(clean))
    return summary, checked, plan.get("pending_files")


def weekly_update(text, today, span, bullets):
    level_two = list(re.finditer(r"^##\s+[^\n]+", text, re.M))
    section = next((i for i, heading in enumerate(level_two) if heading[0].strip() == WEEKLY_HEADING), None)
    sub_title = f"### {today} 周度整理"
    if section is None:
        return text.rstrip() + f"\n\n{WEEKLY_HEADING}\n\n" + render_week(sub_title, span, bullets)
    start = level_two[section].end()
    end = level_two[section + 1].start() if section + 1 < len(level_two) else len(text)
    content = text[start:end]
    headings = list(re.finditer(r"^###\s+[^\n]+", content, re.M))
    index = next((i for i, heading in enumerate(headings)
                  if heading[0].strip() == sub_title or heading[0].startswith(sub_title + "（")), None)
    if index is None:
        addition = "\n\n" + render_week(sub_title, span, bullets)
        result = content.rstrip() + addition
    else:
        left = headings[index].start()
        right = headings[index + 1].start() if index + 1 < len(headings) else len(content)
        existing = content[left:right].rstrip()
        novel_bullets = [f"- {bullet}" for bullet in bullets if f"- {bullet}" not in existing.splitlines()]
        result = content[:left] + existing
        if novel_bullets:
            result += "\n" + "\n".join(novel_bullets)
        result += "\n\n" + content[right:]
    return text[:start] + result.rstrip() + ("\n\n" if end < len(text) else "\n") + text[end:]


def render_week(title, span, bullets):
    provenance = "外部参考" + (f" · 简报范围 {span}" if span else "")
    return f"{title}\n\n> {provenance}\n\n" + "\n".join(f"- {bullet}" for bullet in bullets) + "\n"


def apply_plan(cfg, plan_path, today, dry_run=False):
    _, targets = target_paths(cfg)
    summary, updates, planned = validated_plan(plan_path, targets)
    state_dir = safe_location(Path(cfg["state_dir"]).expanduser())
    state_path = safe_location(state_dir / "merged_reports.json")
    backup_root = safe_location(Path(cfg["backup_dir"]).expanduser())
    daily = safe_location(Path(cfg["daily_dir"]).expanduser())
    if state_dir.is_relative_to(daily) or backup_root.is_relative_to(daily):
        raise ValueError("state_dir and backup_dir must be outside daily_dir")
    lock_path = safe_location(state_dir / ".curator.lock")
    with (nullcontext() if dry_run else dedup.state_lock(state_dir, lock_path.name)):
        state = dedup.read_state(state_path)
        pending = list_pending(cfg, today, state)
        files = pending["pending_files"]
        if planned is not None:
            planned = config.strings(planned, "pending_files")
            allowed = set(files) | {str(daily / name) for name in state}
            if set(planned) - allowed:
                raise ValueError("plan includes an unknown daily report")
            files = [name for name in planned if name in files]
        dates = [date for name in files if (date := dated_name(Path(name).name))]
        span = f"{min(dates)} ~ {max(dates)}" if dates else ""
        result = {"ok": True, "dry_run": dry_run, "merged_reports": 0,
                  "updated_files": [], "backup_dir": None, "dingtalk_delivered": False, "feishu_delivered": False}
        if not files or not updates:
            return result

        changes = {}
        for name, bullets in updates.items():
            target = targets[name]
            if target.exists():
                original = target.read_text(encoding="utf-8")
                text = re.sub(r"^- \*\*最近更新\*\*：[^\n]*$", f"- **最近更新**：{today}", original,
                              count=1, flags=re.M)
            else:
                original = ""
                text = f"# {target.stem}\n\n- **最近更新**：{today}\n"
            updated = weekly_update(text, today, span, bullets)
            if updated != original:
                changes[name] = updated

        if dry_run:
            return result | {"would_merge": len(files), "would_update": list(changes)}
        if changes:
            backup_root.mkdir(parents=True, exist_ok=True)
            snapshot = Path(tempfile.mkdtemp(prefix=f"{today}_{dt.datetime.now():%H%M%S}_", dir=backup_root))
            for name, path in targets.items():
                if path.is_file():
                    destination = snapshot / name
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, destination)
            for name, text in changes.items():
                dedup.write_text(targets[name], text)
            result["backup_dir"] = str(snapshot)
        keys = [Path(name).relative_to(daily).as_posix() for name in files]
        dedup.write_json(state_path, state | dict.fromkeys(keys, str(today)))
        result.update(merged_reports=len(keys), updated_files=list(changes))
        if cfg.get("delivery"):
            markdown = f"> 外部公开资料整理，仅作参考\n\n{summary}\n\n合并简报 {len(keys)} 份。"
            result.update(delivery.deliver(cfg, markdown, today, allow_todos=False))
        return result


def scan_inbox(inbox, today, stale_days):
    root = safe_location(inbox.expanduser())
    if not root.is_dir():
        raise ValueError("inbox is not a directory")
    records, topics = [], defaultdict(list)
    cutoff = today - dt.timedelta(days=stale_days)
    for path in sorted(root.iterdir()):
        if path.name.startswith(".") or path.is_symlink() or not path.is_file():
            continue
        if path.name.casefold().startswith("clientsecret"):
            continue
        title = DATE_PREFIX.sub("", path.stem)
        category = next((tag for tag in CATEGORIES[:-1] if tag in title), "其他")
        date = dated_name(path.name)
        date = date or dt.datetime.fromtimestamp(path.stat().st_mtime).date()
        topic = unicodedata.normalize("NFKC", title).casefold()
        topic = re.sub(r"(?:_?(?:" + "|".join(CATEGORIES[:-1]) + r")|[_\s-]+)+$", "", topic)
        record = {"file": path.name, "date": str(date), "category": category,
                  "suggestion": "按主题核对归档位置"}
        records.append((date, record))
        if topic:
            topics[topic].append(path.name)
    counts = Counter(record["category"] for _, record in records)
    return {"ok": True, "inbox_dir": str(root), "today": str(today), "stale_days": stale_days,
            "total": len(records), "category_counts": {tag: counts[tag] for tag in CATEGORIES},
            "stale_files": [record for date, record in records if date < cutoff],
            "duplicate_topics": [{"topic": topic, "files": files, "suggestion": "对照版本与增量信息"}
                                 for topic, files in sorted(topics.items()) if len(files) > 1],
            "files": [record for _, record in records]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile")
    parser.add_argument("--date")
    parser.add_argument("--env-file")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--stale-days", type=int, default=14)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--list-pending", action="store_true")
    mode.add_argument("--apply-plan", type=Path)
    mode.add_argument("--scan-inbox", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.scan_inbox:
            if args.stale_days < 0:
                raise ValueError("stale days must be nonnegative")
            today, _ = profile_date({}, args.date)
            result = scan_inbox(args.scan_inbox, today, args.stale_days)
        else:
            if not args.profile:
                raise ValueError("weekly mode requires --profile")
            cfg = config.load_profile(args.profile, args.env_file, curator=True)
            today, _ = profile_date(cfg, args.date)
            result = (apply_plan(cfg, args.apply_plan, today, args.dry_run)
                      if args.apply_plan else list_pending(cfg, today))
    except (OSError, ValueError, TypeError) as exc:
        result = {"ok": False, "error": str(exc)}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
