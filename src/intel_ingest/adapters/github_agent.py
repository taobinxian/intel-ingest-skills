"""Public GitHub AI Agent discovery and tracked repository activity."""

import base64
import binascii
import datetime as dt
import re
from dataclasses import dataclass
from typing import Any

from ..config import REPO_NAME, environment
from ..http_client import RequestError, request_json

API = "https://api.github.com"



ADVANTAGE_PATTERNS = [
    (r"multi[- ]agent|multiagent", "支持多 Agent 协作/编排"),
    (r"workflow|graph|orchestrat", "适合工作流编排和复杂任务拆解"),
    (r"tool|function calling|mcp", "工具调用/外部系统集成能力较强"),
    (r"rag|retrieval|knowledge", "具备知识检索/RAG 能力"),
    (r"browser|web", "可处理浏览器或 Web 自动化任务"),
    (r"memory|long[- ]term", "有记忆/上下文管理设计"),
    (r"evaluation|eval|benchmark|test", "重视评测、测试或可观测性"),
    (r"python", "Python 生态友好，便于二次开发"),
    (r"typescript|javascript|node", "TypeScript/Node 生态友好，适合 Web/服务端集成"),
    (r"enterprise|production|scalable|deploy", "强调生产化、部署或可扩展性"),
]


STOPWORDS = {
    "the", "and", "for", "with", "from", "this", "that", "your", "you", "are", "can", "into", "using",
    "agent", "agents", "ai", "llm", "open", "source", "framework", "build", "based", "powered",
}


@dataclass
class Repo:
    full_name: str
    html_url: str
    description: str
    stars: int
    forks: int
    language: str
    pushed_at: str
    updated_at: str
    topics: list[str]
    readme: str = ""
    score: float = 0.0


def clean_markdown(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[#>*_`|]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def recency_score(pushed_at: str, now: dt.datetime) -> float:
    try:
        pushed = dt.datetime.fromisoformat(pushed_at.replace("Z", "+00:00"))
        age_days = max((now - pushed).total_seconds() / 86400, 0.0)
        return max(0.0, 1.0 - min(age_days, 60.0) / 60.0)
    except (AttributeError, TypeError, ValueError):
        return 0.0


def build_repo(item: dict[str, Any], now: dt.datetime) -> Repo:
    stars = int(item.get("stargazers_count") or 0)
    forks = int(item.get("forks_count") or 0)
    pushed_at = item.get("pushed_at") or item.get("updated_at") or ""
    # Stars dominate, but recent activity matters so abandoned famous repos don't always win.
    score = stars + forks * 0.25 + recency_score(pushed_at, now) * 250
    return Repo(
        full_name=item.get("full_name", ""),
        html_url=item.get("html_url", ""),
        description=item.get("description") or "",
        stars=stars,
        forks=forks,
        language=item.get("language") or "Unknown",
        pushed_at=pushed_at,
        updated_at=item.get("updated_at") or "",
        topics=item.get("topics") or [],
        score=score,
    )


def first_sentence(text: str, fallback: str) -> str:
    source = text or fallback
    if not source:
        return "暂无清晰描述；需进一步查看 README/代码结构。"
    m = re.search(r"(.{30,260}?[。.!?])\s", source + " ")
    sentence = m.group(1) if m else source[:220]
    return sentence.strip()


def keywords(text: str, n: int = 6) -> list[str]:
    words = re.findall(r"[A-Za-z][A-Za-z0-9_+-]{2,}", text.lower())
    freq: dict[str, int] = {}
    for w in words:
        if w in STOPWORDS or len(w) < 3:
            continue
        freq[w] = freq.get(w, 0) + 1
    return [w for w, _ in sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))[:n]]


def infer_advantages(repo: Repo, now: dt.datetime) -> list[str]:
    text = " ".join([repo.description, " ".join(repo.topics), repo.readme]).lower()
    adv: list[str] = []
    for pattern, label in ADVANTAGE_PATTERNS:
        if re.search(pattern, text) and label not in adv:
            adv.append(label)
    if repo.stars >= 10000:
        adv.insert(0, "社区关注度高，生态/资料更容易找到")
    elif repo.stars >= 3000:
        adv.insert(0, "已有较强社区关注度")
    if recency_score(repo.pushed_at, now) > 0.8:
        adv.append("近期仍活跃维护")
    return adv[:4] or ["方向相关，但优势需要结合 README 与实际代码进一步验证"]


def candidate(repo, now):
    return {
        "id": f"github:{repo.full_name.lower()}", "platform": "GitHub", "channel_label": "GitHub AI Agent",
        "title": repo.full_name, "author": repo.full_name.split("/")[0], "url": repo.html_url,
        "published_at": repo.pushed_at, "summary": first_sentence(repo.readme, repo.description),
        "metrics": {"stars": repo.stars, "forks": repo.forks}, "score": round(repo.score, 2),
        "tags": keywords(repo.readme or repo.description),
        "extra": {"language": repo.language, "topics": repo.topics, "updated_at": repo.updated_at,
                  "description": repo.description, "inferred_advantages": infer_advantages(repo, now)},
    }


def watch_repo(get, item, category, failures):
    name = item["repo"]
    path = f"/repos/{name}"
    try:
        meta = get(path)
        if not isinstance(meta, dict) or meta.get("private") or meta.get("visibility", "public") != "public":
            raise RequestError("repository is not public or metadata is unavailable")
    except RequestError as exc:
        failures.append(f"GitHub watchlist {name}: {exc}")
        return None

    def activity(endpoint, **query):
        try:
            rows = get(f"{path}/{endpoint}", query)
            if not isinstance(rows, list):
                raise RequestError("invalid activity response")
            return [row for row in rows if isinstance(row, dict)]
        except RequestError as exc:
            failures.append(f"GitHub watchlist {name}/{endpoint}: {exc}")
            return []

    commits = []
    for row in activity("commits", per_page=5)[:5]:
        commit = row.get("commit") or {}
        commits.append({
            "sha": str(row.get("sha", ""))[:7], "url": row.get("html_url", ""),
            "date": (commit.get("committer") or commit.get("author") or {}).get("date", ""),
            "message": str(commit.get("message", "")).partition("\n")[0],
        })

    def issue_summary(row):
        return {
            "number": row.get("number"), "title": row.get("title"), "url": row.get("html_url"),
            "created_at": row.get("created_at"), "updated_at": row.get("updated_at"),
            "labels": [label["name"] for label in row.get("labels", [])
                       if isinstance(label, dict) and "name" in label],
        }

    pulls = activity("pulls", state="open", sort="updated", direction="desc", per_page=5)
    issues = activity("issues", state="open", sort="updated", direction="desc", per_page=30)
    return {
        **item, "category": category, "url": meta.get("html_url", ""),
        "stars": meta.get("stargazers_count", 0), "forks": meta.get("forks_count", 0),
        "open_issues_count": meta.get("open_issues_count", 0), "pushed_at": meta.get("pushed_at", ""),
        "commits": commits, "open_prs": [issue_summary(row) for row in pulls[:5]],
        "open_issues": [issue_summary(row) for row in issues if "pull_request" not in row][:5],
    }


def fetch(cfg, today, http=request_json):
    token = environment(cfg, "token_env", "GITHUB_TOKEN")
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "intel-ingest-skills/1.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    def get(path, query=None):
        return http(API + path, headers=headers, query=query, timeout=25, same_origin_redirects=True)

    now = dt.datetime.combine(today, dt.time.max, dt.timezone.utc)
    since = today - dt.timedelta(days=cfg.get("days", 30))
    topics, terms = cfg.get("topic_terms", []), cfg.get("keywords", [])
    queries = [f"topic:{topic}" for topic in topics]
    queries.extend(f'"{term}" in:name,description,readme' for term in terms)
    blacklist = {name.casefold() for name in cfg.get("blacklist", [])}
    normalized_terms = [term.casefold().replace("-", " ") for term in topics + terms]
    repos, failures, ok = {}, [], []
    successful = 0
    for number, query in enumerate(queries, 1):
        try:
            payload = get("/search/repositories", {
                "q": f"{query} pushed:>={since} archived:false is:public",
                "sort": "stars", "order": "desc", "per_page": 20,
            })
            if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
                raise RequestError("invalid search response")
            successful += 1
            if payload.get("incomplete_results"):
                failures.append(f"GitHub search {number}: incomplete results")
            for row in payload["items"]:
                if (not isinstance(row, dict) or row.get("private") or row.get("archived")
                        or row.get("visibility", "public") != "public"):
                    continue
                repo = build_repo(row, now)
                key = repo.full_name.casefold()
                if key in blacklist or not REPO_NAME.fullmatch(repo.full_name):
                    continue
                text = " ".join((key, repo.description, " ".join(repo.topics))).casefold().replace("-", " ")
                if any(term in text for term in normalized_terms):
                    if key not in repos or repo.score > repos[key].score:
                        repos[key] = repo
        except RequestError as exc:
            failures.append(f"GitHub search {number}: {exc}")
            if exc.status == 429 or exc.status == 403:
                if number < len(queries):
                    failures.append(f"GitHub search: {len(queries) - number} queries skipped after HTTP {exc.status}")
                break

    ranked = sorted(repos.values(), key=lambda repo: (-repo.score, repo.full_name.casefold()))[:cfg.get("limit", 20)]
    for repo in ranked:
        try:
            payload = get(f"/repos/{repo.full_name}/readme")
            content = payload.get("content") if isinstance(payload, dict) else None
            if content and payload.get("encoding") == "base64":
                repo.readme = clean_markdown(base64.b64decode(content).decode("utf-8", errors="replace")[:9000])
        except RequestError as exc:
            if exc.status != 404:
                failures.append(f"GitHub README {repo.full_name}: {exc}")
        except (binascii.Error, ValueError, TypeError):
            failures.append(f"GitHub README {repo.full_name}: invalid content")
    if successful:
        ok.append(f"GitHub AI Agent search({len(ranked)})")

    watchlist = []
    for category in ("tracking", "watching"):
        for item in cfg.get("watchlist", {}).get(category, []):
            row = watch_repo(get, item, category, failures)
            if row is not None:
                watchlist.append(row)
    if watchlist:
        ok.append(f"GitHub Watchlist({len(watchlist)})")
    return [candidate(repo, now) for repo in ranked], watchlist, ok, failures
