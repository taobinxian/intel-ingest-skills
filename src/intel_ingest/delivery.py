"""Report delivery with explicit receipts and idempotent Feishu task creation."""

import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import unicodedata
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import enabled, environment
from .dedup import read_state, write_json
from .http_client import RequestError, direct_environment, request_json

FEISHU_ORIGINS = {"feishu": "https://open.feishu.cn", "lark": "https://open.larksuite.com"}


def format_template(template, today, profile):
    return template.format(date=today.isoformat(), month=today.strftime("%Y-%m"), profile=profile)


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def dingtalk_receipt(result):
    if not isinstance(result, dict) or result.get("success") is False or result.get("ok") is False:
        return False
    delivered = False
    for row in (result, result.get("data"), result.get("deliveryResult")):
        if not isinstance(row, dict):
            continue
        if any(row.get(key) for key in (
            "failedCount", "failures", "unknownCount", "error", "errors", "errorCode", "errorMessage",
        )):
            return False
        delivery_status = str(row.get("deliveryStatus", "")).lower()
        statuses = {str(row.get("status", "")).lower(), delivery_status}
        if statuses & {"pending", "unknown", "failed", "partial", "timeout"}:
            return False
        delivered = delivered or delivery_status == "delivered"
        if "succeededCount" in row and (not row["succeededCount"] or
                                        row["succeededCount"] != row.get("requestedCount", 1)):
            return False
    return (delivered or result.get("success") is True or result.get("ok") is True
            or result.get("succeededCount") == result.get("requestedCount") == 1)


def send_dingtalk(cfg, markdown, today, profile, *, report=None, run=subprocess.run):
    group = environment(cfg, "group_env")
    recipient = environment(cfg, "open_dingtalk_id_env")
    if not (group or recipient):
        return False, {"error": "DingTalk recipient environment value is missing"}
    title = format_template(cfg["title_template"], today, profile)
    target = ["--group", group] if group else ["--open-dingtalk-id", recipient]
    command = ["dws", "chat", "+messages-send", "--as", "user", *target,
               "--title", title.replace("$", "USD"), "--ai-tag=true", "--wait-delivery", "--format", "json", "--yes"]
    dws_profile = environment(cfg, "profile_env")
    if dws_profile:
        command.extend(["--profile", dws_profile])
    key = digest(f"{profile}:{today}:dingtalk:{group or recipient}")[:32]

    def send(args, suffix, **kwargs):
        try:
            result = run([*command, "--idempotency-key", f"intel-{key}{suffix}", *args],
                         capture_output=True, text=True, timeout=60,
                         env=direct_environment(os.environ), **kwargs)
            if result.returncode:
                return False, {"exit_code": result.returncode, "error": "DWS returned a nonzero exit code"}
            receipt = json.loads(result.stdout)
            ok = dingtalk_receipt(receipt)
            return ok, {"confirmed": ok} if ok else {"error": "DWS did not confirm delivery"}
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
            return False, {"error": "DWS unavailable, timed out or returned invalid JSON"}

    if cfg.get("attach_file") and report is None:
        return False, {"error": "DingTalk attachment requires a report file"}
    ok, detail = send(["--markdown", "-", "--body-stdin"], "", input=markdown.replace("$", "USD"))
    if ok and cfg.get("attach_file"):
        attached, attachment = send(["--file", f"./{report.name}"], "-file", cwd=report.parent)
        return attached, {**detail, "attachment": attachment}
    return ok, detail


def extract_action_items(markdown, heading, max_items):
    actions, active, level, fence = [], False, 0, None
    for line in markdown.splitlines():
        # Ignore headings and list examples inside fenced code.
        delimiter = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if delimiter:
            marker = delimiter[1]
            if fence is None:
                fence = marker
            elif marker[0] == fence[0] and len(marker) >= len(fence):
                fence = None
            continue
        if fence:
            continue
        heading_match = re.match(r"^(#{1,6})\s+\S", line)
        if not active:
            if heading_match and line.rstrip().rstrip("#").rstrip() == heading:
                active, level = True, len(heading_match[1])
            continue
        if (heading_match and len(heading_match[1]) <= level) or line.strip() == "---":
            break
        item = re.match(r"^(?:\d+[.、)]|[-*+])\s*(\S.*)$", line.strip())
        if item:
            action = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", item[1])
            action = action.replace("**", "").replace("`", "").strip()
            if len(action) >= 8:
                actions.append(action)
                if len(actions) >= max_items:
                    break
    return actions


def split_action(action):
    pieces = re.split(r"[:：]", action, maxsplit=1)
    title = pieces[0].strip()
    if len(pieces) == 2 and 6 <= len(title) <= 50 and pieces[1].strip():
        return title, pieces[1].strip()
    return action[:55], action


def feishu_call(http, url, body, token=None):
    response = http(url, body=body, timeout=25,
                    headers={"Authorization": f"Bearer {token}"} if token else None)
    if not isinstance(response, dict) or type(response.get("code")) is not int:
        raise RequestError("invalid Feishu receipt")
    if response["code"]:
        raise RequestError(f"Feishu API code {response['code']}")
    return response


def create_todos(cfg, markdown, today, profile, timezone, path, post):
    result = {"created": 0, "skipped_duplicate": 0, "errors": []}
    actions = extract_action_items(markdown, cfg["section_heading"], cfg.get("max_items", 2))
    if not actions:
        return result
    owner = environment(cfg, "owner_open_id_env")
    if not owner:
        result["errors"].append("Feishu task owner environment value is missing")
        return result
    recorded = read_state(path)
    due = dt.datetime.combine(today + dt.timedelta(days=cfg.get("due_days", 3)),
                              dt.time(21), ZoneInfo(timezone))
    for action in actions:
        title, detail = split_action(action)
        normalized = " ".join(unicodedata.normalize("NFKC", title).casefold().split())
        key = digest(normalized)
        if key in recorded:
            result["skipped_duplicate"] += 1
            continue
        try:
            response = post("/task/v2/tasks?user_id_type=open_id", {
                "summary": f"[{profile}·{today:%m-%d}] {title}",
                "description": f"{detail}\n\n外部参考 · {today} 情报简报",
                "due": {"timestamp": str(int(due.timestamp() * 1000)), "is_all_day": False},
                "members": [{"id": owner, "type": "user", "role": "assignee"}],
                "client_token": digest(f"{owner}:{normalized}"),
            })
            guid = ((response.get("data") or {}).get("task") or {}).get("guid")
            if not guid:
                raise RequestError("Feishu task response omitted task GUID")
            recorded[key] = str(guid)
            write_json(path, recorded)
            result["created"] += 1
        except RequestError as exc:
            result["errors"].append(str(exc))
    return result


def send_feishu(cfg, markdown, today, profile, timezone, state_dir, *, http=request_json):
    origin = FEISHU_ORIGINS[cfg.get("domain", "feishu")] + "/open-apis"
    app_id = environment(cfg, "app_id_env")
    app_secret = environment(cfg, "app_secret_env")
    chat = environment(cfg, "chat_id_env")
    recipient = chat or environment(cfg, "open_id_env")
    receipt = {"created": 0, "skipped_duplicate": 0, "errors": []}
    if not all((app_id, app_secret, recipient)):
        return False, {"error": "Feishu credential or recipient environment value is missing"}, receipt
    try:
        auth = feishu_call(http, origin + "/auth/v3/tenant_access_token/internal",
                           {"app_id": app_id, "app_secret": app_secret})
        token = auth.get("tenant_access_token")
        if not token:
            raise RequestError("Feishu token response omitted tenant access token")

        def post(endpoint, body):
            return feishu_call(http, origin + endpoint, body, token)

        title = format_template(cfg["title_template"], today, profile)
        content = markdown
        if len(content) > 3800:
            content = content[:3750] + "\n\n（卡片仅展示前段，完整内容见归档简报。）"
        card = {"schema": "2.0", "config": {"wide_screen_mode": True},
                "header": {"title": {"tag": "plain_text", "content": title}, "template": "wathet"},
                "body": {"elements": [{"tag": "markdown", "content": content}]}}
        kind = "chat_id" if chat else "open_id"
        response = post(f"/im/v1/messages?receive_id_type={kind}", {
            "receive_id": recipient, "msg_type": "interactive",
            "content": json.dumps(card, ensure_ascii=False),
            "uuid": digest(f"{profile}:{today}:feishu:{recipient}")[:40],
        })
        if enabled(cfg.get("todos", {})):
            receipt = create_todos(cfg["todos"], markdown, today, profile, timezone,
                                   state_dir / "feishu_todos.json", post)
        return True, {"code": response["code"]}, receipt
    except RequestError as exc:
        return False, {"error": str(exc)}, receipt


def deliver(cfg, markdown, today, *, dry_run=False, report=None, allow_todos=True):
    channels = cfg.get("delivery", {})
    dingtalk = channels.get("dingtalk", {})
    feishu = channels.get("feishu", {})
    dt_enabled, fs_enabled = enabled(dingtalk), enabled(feishu)
    dt_ok, fs_ok = False, False
    dt_detail, fs_detail = {}, {}
    todos = {"created": 0, "skipped_duplicate": 0, "errors": []}
    if dry_run:
        dt_detail = {"simulated": True} if dt_enabled else {}
        fs_detail = {"simulated": True} if fs_enabled else {}
        if fs_enabled and allow_todos and enabled(feishu.get("todos", {})):
            todo_cfg = feishu["todos"]
            todos["would_create_up_to"] = len(extract_action_items(
                markdown, todo_cfg["section_heading"], todo_cfg.get("max_items", 2),
            ))
    else:
        profile = cfg["name"]
        if dt_enabled:
            dt_ok, dt_detail = send_dingtalk(dingtalk, markdown, today, profile, report=report)
        if fs_enabled:
            if not allow_todos:
                feishu = {**feishu, "todos": {"enabled": False}}
            fs_ok, fs_detail, todos = send_feishu(feishu, markdown, today, profile,
                                                  cfg.get("timezone", "Asia/Shanghai"),
                                                  Path(cfg["state_dir"]).expanduser())
    ok = (dry_run or ((not dt_enabled or dt_ok) and (not fs_enabled or fs_ok) and not todos["errors"]))
    return {"ok": ok, "delivered": bool(ok and not dry_run and (dt_enabled or fs_enabled)),
            "dingtalk_delivered": dt_ok, "dingtalk_detail": dt_detail,
            "feishu_delivered": fs_ok, "feishu_detail": fs_detail, "feishu_todos": todos}
