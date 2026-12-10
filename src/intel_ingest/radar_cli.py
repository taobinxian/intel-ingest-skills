"""Fetch public intelligence candidates or deliver a prepared report."""

import argparse
import datetime as dt
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from . import config, dedup, delivery
from .adapters import github_agent, tikhub


def candidates_path(cfg, today, dry_run=False):
    root = Path(cfg["raw_dir"]).expanduser()
    return (root / "dry-run" if dry_run else root) / str(today) / "candidates.json"


def collect(cfg, today, now, dry_run=False):
    state_path = Path(cfg["state_dir"]).expanduser() / "seen_items.json"
    seen = dedup.load_seen(state_path, today, cfg.get("seen_days", 90))
    fresh, recent, watchlist, ok, failed = [], [], [], [], []
    credit = "未知"
    for name, settings in cfg["adapters"].items():
        if not config.enabled(settings):
            continue
        if name == "tikhub":
            items, success, failure, credit = tikhub.fetch(settings, now)
        else:
            items, watchlist, success, failure = github_agent.fetch(settings, today)
        new, old = dedup.partition(items, seen)
        fresh.extend(new[:settings.get("max_new_items", settings.get("limit", 30))])
        recent.extend(old[:settings.get("max_seen_recent", 12)])
        ok.extend(success)
        failed.extend(failure)
    fresh.sort(key=lambda row: row["score"], reverse=True)
    recent.sort(key=lambda row: row["score"], reverse=True)
    path = candidates_path(cfg, today, dry_run)
    result = {
        "ok": bool(ok), "profile": cfg["name"], "today": str(today), "month": today.strftime("%Y-%m"),
        "generated_at": dt.datetime.now(now.tzinfo).strftime("%Y-%m-%d %H:%M:%S"),
        "candidates_path": str(path),
        "kb_output_path": str(Path(delivery.format_template(
            cfg["output_path_template"], today, cfg["name"])).expanduser()),
        "new_count": len(fresh), "seen_recent_count": len(recent), "watchlist_count": len(watchlist),
        "tikhub_credit_text": credit, "platforms_ok": ok, "platforms_failed": failed,
        "dry_run": dry_run,
    }
    if ok:
        dedup.write_json(path, {
            "meta": {key: result[key] for key in (
                "profile", "today", "generated_at", "tikhub_credit_text", "platforms_ok", "platforms_failed",
            )} | {"provenance": "外部公开资料，仅作参考", "dry_run": dry_run},
            "top_new_items": fresh, "top_seen_recent": recent, "watchlist_updates": watchlist,
        })
    else:
        result["candidates_path"] = None
    return result


def deliver_report(cfg, report, today, dry_run=False):
    report = report.expanduser().resolve(strict=True)
    markdown = report.read_text(encoding="utf-8").strip()
    if not markdown:
        raise ValueError("report is empty")
    markdown = "> 外部公开资料，仅作参考\n\n" + markdown
    base = {"profile": cfg["name"], "date": str(today), "report_path": str(report),
            "dry_run": dry_run, "seen_updated": 0}
    if dry_run or not any(config.enabled(channel) for channel in cfg.get("delivery", {}).values()):
        return base | delivery.deliver(cfg, markdown, today, dry_run=dry_run, report=report)
    state_dir = Path(cfg["state_dir"]).expanduser()
    path = state_dir / "seen_items.json"
    with dedup.state_lock(state_dir, ".radar.lock"):
        bundle = config.object_value(config.read_json(candidates_path(cfg, today)), "candidate bundle")
        meta = config.object_value(bundle.get("meta"), "candidate metadata")
        if meta.get("today") != str(today) or meta.get("profile") != cfg["name"]:
            raise ValueError("candidate bundle is for another date or profile")
        if meta.get("dry_run") is True:
            raise ValueError("fetch candidates without --dry-run before live delivery")
        rows = bundle.get("top_new_items")
        if not isinstance(rows, list):
            raise ValueError("candidate bundle lacks top_new_items")
        keys = {config.required_string(config.object_value(row, "candidate"), "id") for row in rows}
        seen = dedup.load_seen(path, today, cfg.get("seen_days", 90))
        receipt = delivery.deliver(cfg, markdown, today, report=report)
        if receipt["delivered"]:
            base["seen_updated"] = sum(seen.get(key) != str(today) for key in keys)
            dedup.write_json(path, seen | dict.fromkeys(keys, str(today)))
    return base | receipt


def profile_date(cfg, value):
    timezone = ZoneInfo(cfg.get("timezone", "Asia/Shanghai"))
    now = dt.datetime.now(timezone)
    today = dt.date.fromisoformat(value) if value else now.date()
    if value and str(today) != value:
        raise ValueError("date must use YYYY-MM-DD")
    return today, now if today == now.date() else dt.datetime.combine(today, dt.time.max, timezone)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--date")
    parser.add_argument("--env-file")
    parser.add_argument("--dry-run", action="store_true")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fetch-only", action="store_true")
    mode.add_argument("--deliver", type=Path)
    mode.add_argument("--validate", action="store_true")
    args = parser.parse_args(argv)
    try:
        cfg = config.load_profile(args.profile, args.env_file)
        today, now = profile_date(cfg, args.date)
        if args.validate:
            result = {"ok": True, "profile": cfg["name"], "validated": True}
        elif args.fetch_only:
            result = collect(cfg, today, now, args.dry_run)
        elif not args.date:
            raise ValueError("--deliver requires --date YYYY-MM-DD")
        else:
            result = deliver_report(cfg, args.deliver, today, args.dry_run)
    except (OSError, ValueError, TypeError) as exc:
        result = {"ok": False, "error": str(exc)}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
