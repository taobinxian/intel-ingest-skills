"""JSON profiles and opt-in dotenv configuration."""

import json
import os
import re
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_HOME = Path.home() / ".config" / "intel-ingest-skills"
PLATFORMS = frozenset("wechat xiaohongshu douyin bilibili weibo twitter reddit youtube tiktok".split())
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
PROFILE_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]*")
REPO_NAME = re.compile(r"[a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+")
FILTER_KEYS = (
    "require_regex_any", "ai_context_terms", "negative_terms", "blocked_subreddits",
    "recruit_terms", "client_override_terms", "boost_terms", "hype_penalty_terms", "spam_patterns",
)


def settings_home():
    return Path(os.environ.get("INTEL_INGEST_HOME") or DEFAULT_HOME).expanduser()


def expand(value):
    if isinstance(value, str):
        defaults = {"INTEL_INGEST_HOME": str(settings_home()), "KB_ROOT": str(Path.home() / "个人知识库")}

        def substitute(match):
            name = match[1]
            if name in os.environ:
                return os.environ[name]
            if name not in defaults:
                raise ValueError(f"missing environment variable: {name}")
            return defaults[name]

        return VARIABLE.sub(substitute, value)
    if isinstance(value, list):
        return [expand(item) for item in value]
    if isinstance(value, dict):
        return {key: expand(item) for key, item in value.items()}
    return value


def load_env(path):
    with path.open(encoding="utf-8") as source:
        for line_no, line in enumerate(source, 1):
            line = line.strip().removeprefix("export ").strip()
            if not line or line.startswith("#"):
                continue
            key, separator, value = line.partition("=")
            key, value = key.strip(), value.strip()
            if not separator or not ENV_NAME.fullmatch(key):
                raise ValueError(f"invalid env assignment at line {line_no}")
            if key in os.environ:
                continue
            if value.startswith(("'", '"')):
                quote = value[0]
                closing = value.rfind(quote)
                if closing == 0 or value[closing + 1:].strip() and not value[closing + 1:].strip().startswith("#"):
                    raise ValueError(f"invalid env quoting at line {line_no}")
                value = value[1:closing]
                if quote == "'":
                    os.environ[key] = value
                    continue
            else:
                value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
            os.environ[key] = expand(value)


def resolve_profile(reference):
    path = Path(reference).expanduser()
    if path.is_file() or not PROFILE_NAME.fullmatch(reference):
        return path
    for root in (settings_home(), DEFAULT_HOME):
        candidate = root / "profiles" / f"{reference}.json"
        if candidate.is_file():
            return candidate
    raise ValueError(f"profile not found: {reference}")


def read_json(path):
    with path.open(encoding="utf-8") as source:
        return json.load(source)


def object_value(value, name):
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object")
    return value


def strings(value, name):
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ValueError(f"{name} must be a list of nonempty strings")
    return value


def required_string(cfg, name):
    value = cfg.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string")
    return value


def integer(cfg, key, default, minimum=1, maximum=None):
    value = cfg.get(key, default)
    if type(value) is not int or value < minimum or (maximum is not None and value > maximum):
        raise ValueError(f"invalid integer: {key}")
    return value


def enabled(cfg):
    value = cfg.get("enabled", False)
    if type(value) is not bool:
        raise ValueError("enabled must be a boolean")
    return value


def environment_names(cfg):
    for key, value in cfg.items():
        if key.endswith("_env") and (not isinstance(value, str) or not ENV_NAME.fullmatch(value)):
            raise ValueError(f"{key} must refer to an environment variable name")


def formatting(template):
    try:
        template.format(date="2026-01-01", month="2026-01", profile="example")
    except (KeyError, ValueError, IndexError, AttributeError) as exc:
        raise ValueError("invalid template; available fields: date, month, profile") from exc


def validate_delivery(cfg):
    for name in ("dingtalk", "feishu"):
        channel = object_value(cfg.get(name, {}), name)
        if not enabled(channel):
            continue
        environment_names(channel)
        formatting(required_string(channel, "title_template"))
        if name == "dingtalk":
            if not (channel.get("open_dingtalk_id_env") or channel.get("group_env")):
                raise ValueError("DingTalk requires open_dingtalk_id_env or group_env")
            if channel.get("ai_tag", True) is not True:
                raise ValueError("DingTalk AI tag must remain enabled")
        else:
            for key in ("app_id_env", "app_secret_env"):
                required_string(channel, key)
            if not (channel.get("chat_id_env") or channel.get("open_id_env")):
                raise ValueError("Feishu requires chat_id_env or open_id_env")
            if channel.get("domain", "feishu") not in ("feishu", "lark"):
                raise ValueError("Feishu domain must be feishu or lark")
            todos = object_value(channel.get("todos", {}), "todos")
            if enabled(todos):
                environment_names(todos)
                required_string(todos, "section_heading")
                required_string(todos, "owner_open_id_env")
                integer(todos, "due_days", 3, minimum=0)
                integer(todos, "max_items", 2, maximum=10)


def validate_radar(cfg):
    formatting(required_string(cfg, "output_path_template"))
    required_string(cfg, "raw_dir")
    adapters = object_value(cfg.get("adapters"), "adapters")
    if set(adapters) - {"tikhub", "github_agent"}:
        raise ValueError("unknown adapter")
    active = set()
    for name, adapter in adapters.items():
        object_value(adapter, name)
        if not enabled(adapter):
            continue
        active.add(name)
        environment_names(adapter)
        if name == "tikhub":
            queries = adapter.get("queries")
            if not isinstance(queries, list) or not queries:
                raise ValueError("TikHub requires queries")
            for query in queries:
                object_value(query, "query")
                if required_string(query, "platform") not in PLATFORMS:
                    raise ValueError("unsupported TikHub platform")
                required_string(query, "keyword")
                required_string(query, "label")
                integer(query, "limit", 20, maximum=100)
            filters = object_value(adapter.get("filters", {}), "filters")
            for key in FILTER_KEYS:
                strings(filters.get(key, []), key)
            for pattern in filters.get("require_regex_any", []):
                try:
                    re.compile(pattern, re.I)
                except re.error as exc:
                    raise ValueError("invalid require_regex_any pattern") from exc
        else:
            integer(adapter, "days", 30)
            integer(adapter, "limit", 20, maximum=100)
            if not any(strings(adapter.get(key, []), key) for key in ("topic_terms", "keywords")):
                raise ValueError("GitHub requires topic_terms or keywords")
            strings(adapter.get("topic_terms", []), "topic_terms")
            strings(adapter.get("keywords", []), "keywords")
            strings(adapter.get("blacklist", []), "blacklist")
            watch = object_value(adapter.get("watchlist", {}), "watchlist")
            for category in ("tracking", "watching"):
                rows = watch.get(category, [])
                if not isinstance(rows, list):
                    raise ValueError(f"{category} must be an array")
                for row in rows:
                    object_value(row, category)
                    if not REPO_NAME.fullmatch(required_string(row, "repo")):
                        raise ValueError("invalid watchlist repository name")
                    strings(row.get("focus", []), "focus")
        integer(adapter, "max_new_items", adapter.get("limit", 30), minimum=0)
        integer(adapter, "max_seen_recent", 12, minimum=0)
    if not active:
        raise ValueError("at least one adapter must be enabled")
    integer(cfg, "seen_days", 90)


def load_profile(reference, env_file=None, *, curator=False):
    if env_file:
        load_env(Path(env_file).expanduser())
    cfg = object_value(read_json(resolve_profile(reference)), "profile")
    if not env_file:
        paths = [Path(expand(path)).expanduser() for path in strings(cfg.get("env_files", []), "env_files")]
        for path in dict.fromkeys([*paths, settings_home() / ".env", DEFAULT_HOME / ".env"]):
            if path.is_file():
                load_env(path)
    cfg = expand(cfg)
    required_string(cfg, "state_dir")
    if not PROFILE_NAME.fullmatch(required_string(cfg, "name")):
        raise ValueError("invalid profile name")
    try:
        ZoneInfo(cfg.get("timezone", "Asia/Shanghai"))
    except (ZoneInfoNotFoundError, TypeError, ValueError) as exc:
        raise ValueError("invalid timezone") from exc
    validate_delivery(object_value(cfg.get("delivery", {}), "delivery"))
    if curator:
        for field in ("kb_root", "daily_dir", "backup_dir"):
            required_string(cfg, field)
        if not strings(cfg.get("target_files"), "target_files"):
            raise ValueError("target_files must contain at least one document")
    else:
        validate_radar(cfg)
    return cfg


def environment(cfg, field, default=None):
    name = cfg.get(field, default)
    return os.environ.get(name, "").strip() if name else ""
