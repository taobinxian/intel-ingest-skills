"""TikHub public search and scoring. Response schemas follow the legacy FDE feed."""

import datetime as dt
import email.utils
import html
import re
import urllib.parse

from ..config import environment
from ..http_client import RequestError, request_json

TZ_CN = dt.timezone(dt.timedelta(hours=8))



def clean_text(text: str) -> str:
    if not text:
        return ""
    s = re.sub(r"<br\s*/?>", " ", str(text), flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def ts_to_str(ts) -> str:
    if ts is None or ts == "":
        return ""
    try:
        val = int(float(ts))
        if val > 10**12:
            val //= 1000
        return dt.datetime.fromtimestamp(val, tz=TZ_CN).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""


def parse_any_date(val) -> str:
    if val is None or val == "":
        return ""
    if isinstance(val, (int, float)) or (isinstance(val, str) and val.strip().isdigit()):
        return ts_to_str(val)
    s = str(val).strip()
    try:
        d = email.utils.parsedate_to_datetime(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d.astimezone(TZ_CN).strftime("%Y-%m-%d %H:%M")
    except Exception:
        pass
    try:
        iso = s.replace("Z", "+00:00")
        d = dt.datetime.fromisoformat(iso)
        if d.tzinfo is None:
            d = d.replace(tzinfo=TZ_CN)
        return d.astimezone(TZ_CN).strftime("%Y-%m-%d %H:%M")
    except Exception:
        pass
    return s[:19]


def parse_relative_time(rel: str, now_dt: dt.datetime | None = None) -> str:
    if not rel:
        return ""
    now_dt = now_dt or dt.datetime.now(TZ_CN)
    s = rel.lower().strip()
    m = re.search(r"(\d+)\s*(minute|hour|day|week|month|分钟|小时|天|周)", s)
    if not m:
        return rel
    n = int(m.group(1))
    unit = m.group(2)
    if unit in ("minute", "分钟"):
        d = now_dt - dt.timedelta(minutes=n)
    elif unit in ("hour", "小时"):
        d = now_dt - dt.timedelta(hours=n)
    elif unit in ("day", "天"):
        d = now_dt - dt.timedelta(days=n)
    elif unit in ("week", "周"):
        d = now_dt - dt.timedelta(weeks=n)
    else:
        d = now_dt - dt.timedelta(days=30 * n)
    return d.strftime("%Y-%m-%d %H:%M")


def parse_wechat(d: dict) -> list[dict]:
    data = d.get("data") or {}
    items = data.get("items") or []
    if not items and isinstance(data.get("results"), dict):
        for box in data["results"].get("data") or []:
            items.extend(box.get("items") or [])
            for sb in box.get("subBoxes") or []:
                items.extend(sb.get("items") or [])
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        title = clean_text(it.get("title") or it.get("docTitle") or "")
        desc = clean_text(it.get("desc") or it.get("abstract") or it.get("content") or "")
        if not title and not desc:
            continue
        jump = it.get("jumpInfo") or {}
        src = it.get("source") if isinstance(it.get("source"), dict) else {}
        author = clean_text(
            src.get("title")
            or jump.get("nickName")
            or it.get("sourceName")
            or it.get("accountName")
            or it.get("author")
            or ""
        )
        doc_id = str(it.get("docID") or it.get("docId") or title[:40])
        url = it.get("doc_url") or it.get("url") or it.get("docUrl") or jump.get("url") or ""
        pub = parse_any_date(it.get("timestamp") or it.get("publishTime") or it.get("date") or it.get("createTime") or "")
        if not pub and src.get("dateTime"):
            pub = clean_text(src.get("dateTime"))
        out.append({
            "platform": "微信公众号",
            "id": f"wechat:{doc_id}",
            "title": title or desc[:60],
            "snippet": desc[:320],
            "author": author or "公众号",
            "publish_date": pub,
            "metrics": {},
            "score": 1000,
            "url": url,
        })
    return out


def parse_xiaohongshu(d: dict) -> list[dict]:
    out = []
    data = d.get("data")
    items = []
    if isinstance(data, dict):
        items = data.get("items") or data.get("notes") or (data.get("data") or {}).get("items") or []
    elif isinstance(data, list):
        items = data
    for it in items:
        if not isinstance(it, dict):
            continue
        note = it.get("note") or it.get("note_card") or it
        if not isinstance(note, dict):
            continue
        nid = str(note.get("id") or note.get("note_id") or "")
        title = clean_text(note.get("title") or note.get("display_title") or "")
        desc = clean_text(note.get("desc") or note.get("content") or "")
        if not nid and not title and not desc:
            continue
        user = note.get("user") or {}
        author = clean_text(user.get("nickname") or user.get("nick_name") or note.get("nickname") or "")
        likes = metric_int(note.get("liked_count") or (note.get("interact_info") or {}).get("liked_count") or 0)
        comments = metric_int(note.get("comments_count") or (note.get("interact_info") or {}).get("comment_count") or 0)
        collects = metric_int(note.get("collected_count") or (note.get("interact_info") or {}).get("collected_count") or 0)
        pub = parse_any_date(note.get("time") or note.get("create_time") or note.get("last_update_time") or "")
        if not pub:
            for tag in note.get("corner_tag_info") or []:
                if isinstance(tag, dict) and tag.get("type") == "publish_time":
                    pub = clean_text(tag.get("text") or "")
        xsec = note.get("xsec_token") or it.get("xsec_token") or ""
        url = f"https://www.xiaohongshu.com/explore/{nid}" if nid else ""
        if url and xsec:
            url += f"?xsec_token={urllib.parse.quote(str(xsec))}"
        out.append({
            "platform": "小红书",
            "id": f"xhs:{nid or title[:40]}",
            "title": title or desc[:60],
            "snippet": desc[:320] or title,
            "author": author,
            "publish_date": pub,
            "metrics": {"like": likes, "comment": comments, "collect": collects},
            "score": likes * 3 + collects * 4 + comments * 2,
            "url": url,
        })
    return out


def parse_douyin(d: dict) -> list[dict]:
    data = d.get("data") or {}
    items = data.get("business_data") or data.get("data") or data.get("aweme_list") or []
    if not items:
        items = [row for row in nested_objects(data) if row.get("aweme_id") and row.get("desc")]
    out = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        inner = entry.get("data") if isinstance(entry.get("data"), dict) else entry
        aw = inner.get("aweme_info") or inner
        if not isinstance(aw, dict) or not aw.get("aweme_id"):
            continue
        aid = str(aw.get("aweme_id"))
        desc = clean_text(aw.get("desc") or "")
        author = clean_text((aw.get("author") or {}).get("nickname") or "")
        st = aw.get("statistics") or {}
        likes = metric_int(st.get("digg_count") or 0)
        comments = metric_int(st.get("comment_count") or 0)
        collects = metric_int(st.get("collect_count") or 0)
        shares = metric_int(st.get("share_count") or 0)
        pub = ts_to_str(aw.get("create_time"))
        out.append({
            "platform": "抖音",
            "id": f"douyin:{aid}",
            "title": desc[:80],
            "snippet": desc[:320],
            "author": author,
            "publish_date": pub,
            "metrics": {"like": likes, "comment": comments, "collect": collects, "share": shares},
            "score": likes * 2 + collects * 3 + comments * 2 + shares * 2,
            "url": f"https://www.douyin.com/video/{aid}",
        })
    return out


def parse_bilibili(d: dict) -> list[dict]:
    out = []
    results = ((d.get("data") or {}).get("data") or {}).get("result") or []
    if not results:
        results = [row for row in nested_objects(d["data"]) if row.get("bvid") and row.get("title")]
    for it in results:
        if not isinstance(it, dict):
            continue
        bvid = it.get("bvid") or str(it.get("aid") or "")
        title = clean_text(it.get("title") or "")
        desc = clean_text(it.get("description") or "")
        tags = clean_text(it.get("tag") or "")
        play = metric_int(it.get("play") or 0)
        like = metric_int(it.get("like") or 0)
        fav = metric_int(it.get("favorites") or 0)
        url = it.get("arcurl") or (f"https://www.bilibili.com/video/{bvid}" if bvid else "")
        out.append({
            "platform": "B站",
            "id": f"bili:{bvid or title[:40]}",
            "title": title,
            "snippet": f"{desc} {tags}".strip()[:320],
            "author": clean_text(it.get("author") or ""),
            "publish_date": ts_to_str(it.get("pubdate")),
            "metrics": {"play": play, "like": like, "collect": fav},
            "score": play + like * 10 + fav * 10,
            "url": url,
        })
    return out


def parse_weibo(d: dict) -> list[dict]:
    data = d.get("data") or {}
    out = []
    raw_posts = []
    if isinstance(data, dict):
        if isinstance(data.get("items"), list):
            for it in data["items"]:
                sub = (it.get("data") or {}) if isinstance(it, dict) else {}
                mb = sub.get("mblog") or sub
                if isinstance(mb, dict) and mb.get("text"):
                    raw_posts.append(mb)
        for key in ("statuses", "list", "cards", "data"):
            val = data.get(key)
            if isinstance(val, list):
                for entry in val:
                    if not isinstance(entry, dict):
                        continue
                    if entry.get("mblog"):
                        raw_posts.append(entry["mblog"])
                    elif entry.get("card_group") and isinstance(entry["card_group"], list):
                        for cg in entry["card_group"]:
                            if isinstance(cg, dict) and cg.get("mblog"):
                                raw_posts.append(cg["mblog"])
                    elif entry.get("text") or entry.get("text_raw"):
                        raw_posts.append(entry)

    for mb in raw_posts:
        text = clean_text(mb.get("text_raw") or mb.get("text") or "")
        if not text:
            continue
        mid = str(mb.get("mid") or mb.get("idstr") or mb.get("id") or "")
        user = mb.get("user") or {}
        author = clean_text(user.get("screen_name") or mb.get("author") or "")
        likes = metric_int(mb.get("attitudes_count") or mb.get("likes_count") or 0)
        comments = metric_int(mb.get("comments_count") or 0)
        reposts = metric_int(mb.get("reposts_count") or 0)
        pub = parse_any_date(mb.get("created_at") or "")
        url = mb.get("url") or (f"https://m.weibo.cn/detail/{mid}" if mid else "")
        out.append({
            "platform": "微博",
            "id": f"weibo:{mid or text[:40]}",
            "title": text[:80],
            "snippet": text[:340],
            "author": author,
            "publish_date": pub,
            "metrics": {"like": likes, "comment": comments, "repost": reposts},
            "score": likes + comments * 3 + reposts * 3,
            "url": url,
        })
    return out


def _walk_twitter_entries(obj, collected: list):
    if isinstance(obj, dict):
        if "tweet_results" in obj and isinstance(obj["tweet_results"], dict):
            res = obj["tweet_results"].get("result")
            if isinstance(res, dict):
                collected.append(res)
        for v in obj.values():
            _walk_twitter_entries(v, collected)
    elif isinstance(obj, list):
        for x in obj:
            _walk_twitter_entries(x, collected)


def parse_twitter(d: dict) -> list[dict]:
    tweets: list[dict] = []
    _walk_twitter_entries(d.get("data"), tweets)
    out = []
    for tw in tweets:
        if tw.get("__typename") == "TweetWithVisibilityResults" and isinstance(tw.get("tweet"), dict):
            tw = tw["tweet"]
        legacy = tw.get("legacy") or {}
        if not legacy:
            continue
        text = clean_text(
            ((tw.get("note_tweet") or {}).get("note_tweet_results") or {}).get("result", {}).get("text")
            or legacy.get("full_text")
            or ""
        )
        if not text:
            continue
        tid = str(tw.get("rest_id") or legacy.get("id_str") or "")
        u_res = ((tw.get("core") or {}).get("user_results") or {}).get("result") or {}
        u_leg = u_res.get("legacy") or {}
        u_core = u_res.get("core") or {}
        handle = u_leg.get("screen_name") or u_core.get("screen_name") or ""
        name = clean_text(u_leg.get("name") or u_core.get("name") or handle)
        likes = metric_int(legacy.get("favorite_count") or 0)
        rts = metric_int(legacy.get("retweet_count") or 0)
        replies = metric_int(legacy.get("reply_count") or 0)
        views = metric_int((tw.get("views") or {}).get("count") or 0)
        pub = parse_any_date(legacy.get("created_at") or "")
        url = f"https://x.com/{handle}/status/{tid}" if handle and tid else (f"https://x.com/i/web/status/{tid}" if tid else "")
        out.append({
            "platform": "X / Twitter",
            "id": f"x:{tid or text[:40]}",
            "title": text[:90],
            "snippet": text[:360],
            "author": f"{name} (@{handle})" if handle else name,
            "publish_date": pub,
            "metrics": {"view": views, "like": likes, "repost": rts, "reply": replies},
            "score": likes * 5 + rts * 8 + replies * 3 + views // 50,
            "url": url,
        })
    return out


def parse_reddit(d: dict) -> list[dict]:
    data = d.get("data") or {}
    children = data.get("children") or ((data.get("data") or {}).get("children")) or []
    if not children:
        children = [row for row in nested_objects(data) if row.get("title")
                    and any(row.get(key) for key in ("subreddit", "subredditName", "permalink"))]
    out = []
    for ch in children:
        if not isinstance(ch, dict):
            continue
        node = ch.get("post") or ch.get("data") or ch
        if not isinstance(node, dict):
            continue
        pid = str(node.get("id") or node.get("name") or "")
        title = clean_text(node.get("postTitle") or node.get("title") or "")
        content_obj = node.get("content")
        if isinstance(content_obj, dict):
            raw_body = content_obj.get("markdown") or content_obj.get("text") or ""
        else:
            raw_body = node.get("selftext") or node.get("body") or node.get("snippet") or ""
        body = clean_text(raw_body)
        if not title and not body:
            continue
        sub_obj = node.get("subreddit")
        if isinstance(sub_obj, dict):
            sub = sub_obj.get("prefixedName") or sub_obj.get("name") or ""
        else:
            sub = node.get("subreddit_name_prefixed") or node.get("subredditName") or str(sub_obj or "")
        if sub and not sub.startswith("r/"):
            sub = f"r/{sub}"
        author_obj = node.get("authorInfo")
        if isinstance(author_obj, dict):
            author = clean_text(author_obj.get("name") or "")
        else:
            author = clean_text(node.get("author") or "")
        score_val = metric_int(node.get("score") or node.get("ups") or node.get("upvotes") or 0)
        comments = metric_int(node.get("commentCount") or node.get("num_comments") or 0)
        permalink = node.get("permalink") or node.get("url") or ""
        if permalink and permalink.startswith("/"):
            permalink = "https://www.reddit.com" + permalink
        pub = parse_any_date(node.get("createdAt") or node.get("created_utc") or node.get("created") or "")
        out.append({
            "platform": "Reddit",
            "id": f"reddit:{pid or title[:40]}",
            "subreddit": sub,
            "title": f"[{sub}] {title}".strip() if sub else title,
            "snippet": body[:340] or title,
            "author": f"{author} ({sub})" if sub and author else (author or sub),
            "publish_date": pub,
            "metrics": {"upvote": score_val, "comment": comments},
            "score": score_val * 5 + comments * 4,
            "url": permalink,
        })
    return out


def parse_youtube(d: dict, now: dt.datetime) -> list[dict]:
    data = d.get("data") or {}
    videos = data.get("videos") or data.get("items") or data.get("results") or []
    if not videos and isinstance(data.get("data"), dict):
        videos = data["data"].get("videos") or data["data"].get("items") or []
    if not videos:
        videos = [row for row in nested_objects(data) if (row.get("video_id") or row.get("videoId"))
                  and row.get("title")]
    out = []
    for v in videos:
        if not isinstance(v, dict):
            continue
        vid = str(v.get("video_id") or v.get("videoId") or v.get("id") or "")
        title = clean_text(v.get("title") or "")
        desc = clean_text(v.get("description") or v.get("description_snippet") or "")
        if not title and not vid:
            continue
        author = clean_text(v.get("author") or (v.get("channel") or {}).get("name") or v.get("channel_name") or "")
        views_raw = v.get("number_of_views") or v.get("views") or v.get("view_count") or 0
        if isinstance(views_raw, str):
            views = view_count(views_raw)
        else:
            views = metric_int(views_raw or 0)
        pub_raw = clean_text(str(v.get("published_time") or v.get("published_at") or ""))
        pub = parse_relative_time(pub_raw, now)
        url = v.get("url") or (f"https://www.youtube.com/watch?v={vid}" if vid else "")
        out.append({
            "platform": "YouTube",
            "id": f"yt:{vid or title[:40]}",
            "title": title,
            "snippet": desc[:320] or title,
            "author": author,
            "publish_date": pub,
            "metrics": {"view": views},
            "score": views,
            "url": url,
        })
    return out


def parse_tiktok(d: dict) -> list[dict]:
    items = (d.get("data") or {}).get("search_item_list") or []
    out = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        aw = entry.get("aweme_info") or {}
        if not isinstance(aw, dict) or not aw.get("aweme_id"):
            continue
        aid = str(aw.get("aweme_id"))
        desc = clean_text(aw.get("desc") or "")
        author_obj = aw.get("author") or {}
        uid = author_obj.get("unique_id") or ""
        nick = clean_text(author_obj.get("nickname") or "")
        st = aw.get("statistics") or {}
        plays = metric_int(st.get("play_count") or 0)
        likes = metric_int(st.get("digg_count") or 0)
        collects = metric_int(st.get("collect_count") or 0)
        comments = metric_int(st.get("comment_count") or 0)
        url = aw.get("share_url") or (f"https://www.tiktok.com/@{uid}/video/{aid}" if uid else "")
        url = url.split("?")[0] if url else ""
        out.append({
            "platform": "TikTok",
            "id": f"tiktok:{aid}",
            "title": desc[:90],
            "snippet": desc[:340],
            "author": f"{nick} (@{uid})" if uid else nick,
            "publish_date": ts_to_str(aw.get("create_time")),
            "metrics": {"play": plays, "like": likes, "collect": collects, "comment": comments},
            "score": plays + likes * 10 + collects * 12,
            "url": url,
        })
    return out


def format_tikhub_credit(user_credit: dict) -> str:
    bal = user_credit.get("balance")
    fc = user_credit.get("free_credit")
    parts = []
    if bal is not None:
        parts.append(f"付费余额 {bal} USD")
    if fc is not None:
        parts.append(f"免费额度 {fc} USD")
    return "，".join(parts) if parts else "未知"


def nested_objects(value):
    stack = [value]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            yield node
            stack.extend(reversed(tuple(node.values())))
        elif isinstance(node, list):
            stack.extend(reversed(node))


def metric_int(value):
    try:
        return int(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return 0


def view_count(value):
    match = re.search(r"(\d+(?:\.\d+)?)\s*([kmb])?\b", value.replace(",", ""), re.I)
    if not match:
        return 0
    scale = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}
    return int(float(match[1]) * scale.get((match[2] or "").lower(), 1))


PARSERS = {
    "wechat": parse_wechat, "xiaohongshu": parse_xiaohongshu, "douyin": parse_douyin,
    "bilibili": parse_bilibili, "weibo": parse_weibo, "twitter": parse_twitter,
    "reddit": parse_reddit, "youtube": parse_youtube, "tiktok": parse_tiktok,
}

SEARCH = {
    "wechat": ("wechat_search/v2/fetch_search", "POST",
               {"business_type": "article", "sort": "latest", "publish_time": "week", "offset": 0, "raw": False}),
    "xiaohongshu": ("xiaohongshu/app_v2/search_notes", "GET",
                    {"page": 1, "sort_type": "general", "note_type": "不限", "time_filter": "一周内"}),
    "douyin": ("douyin/search/fetch_general_search_v2", "POST",
               {"cursor": 0, "sort_type": "0", "publish_time": "7", "filter_duration": "0", "content_type": "0"}),
    "bilibili": ("bilibili/web/fetch_general_search", "GET", {"order": "totalrank", "page": 1}),
    "weibo": ("weibo/app/fetch_search_all", "GET", {"page": 1, "search_type": 61}),
    "twitter": ("twitter/web_v2/fetch_search_timeline", "GET", {"search_type": "Top"}),
    "reddit": ("reddit/app/fetch_dynamic_search", "GET",
               {"search_type": "post", "sort": "TOP", "time_range": "week", "need_format": "true"}),
    "youtube": ("youtube/web_v2/get_general_search_v2", "GET",
                {"upload_date": "this_week", "type": "video", "sort_by": "relevance"}),
    "tiktok": ("tiktok/app/v3/fetch_video_search_result", "GET",
               {"offset": 0, "sort_type": 1, "publish_time": 7, "region": "US"}),
}


def signal_score(base_score, text, subreddit, filters):
    low = text.lower()

    def hits(key):
        return sum(term.lower() in low for term in filters.get(key, []))

    blocked = {value.lower().removeprefix("r/") for value in filters.get("blocked_subreddits", [])}
    if not low.strip() or subreddit.lower().removeprefix("r/") in blocked:
        return None
    if hits("negative_terms") or hits("spam_patterns"):
        return None
    if hits("recruit_terms") and not hits("client_override_terms"):
        return None
    patterns = filters.get("require_regex_any", [])
    if patterns and not any(re.search(pattern, text, re.I) for pattern in patterns):
        return None
    if filters.get("ai_context_terms") and not hits("ai_context_terms"):
        return None
    score = max(base_score, 10)
    boost = hits("boost_terms")
    if boost:
        score = int(score * (1 + 0.35 * min(boost, 6))) + boost * 500
    hype = hits("hype_penalty_terms")
    return max(1, int(score * 0.4 ** min(hype, 2)))


def normalized(item, label, filters):
    content = " ".join((item["title"], item["snippet"], item["author"]))
    score = signal_score(item["score"], content, item.get("subreddit", ""), filters)
    if score is None:
        return None
    url = item["url"]
    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
        url = ""
    return {
        "id": item["id"], "platform": item["platform"], "channel_label": label,
        "title": item["title"], "author": item["author"], "url": url,
        "published_at": item["publish_date"], "summary": item["snippet"],
        "metrics": item["metrics"], "score": score, "tags": [],
        "extra": {"subreddit": item["subreddit"]} if item.get("subreddit") else {},
    }


def fetch(cfg, now, http=request_json):
    base_url = cfg.get("base_url", "https://api.tikhub.io").rstrip("/")
    origin = urllib.parse.urlsplit(base_url)
    if origin.scheme != "https" or not origin.hostname or origin.username or origin.password or origin.query or origin.fragment:
        raise ValueError("TikHub base_url must be an HTTPS endpoint without credentials")
    token = environment(cfg, "token_env", "TIKHUB_API_KEY")
    if not token:
        return [], [], ["TikHub: API credential missing"], "未知"
    headers = {
        "Authorization": f"Bearer {token}",
        "User-Agent": "intel-ingest-skills/1.0",
    }
    items, ok, failed = [], [], []
    filters = cfg.get("filters", {})
    since = now - dt.timedelta(days=7)
    for query in cfg["queries"]:
        platform, label, keyword = (query[key] for key in ("platform", "label", "keyword"))
        path, method, defaults = SEARCH[platform]
        key = "query" if platform in ("weibo", "reddit") else "keyword"
        args = {**defaults, key: keyword}
        limit = query.get("limit", 20)
        if platform == "douyin":
            args["sort_type"] = query.get("sort_type", args["sort_type"])
        if platform == "bilibili":
            args.update(order=query.get("order", args["order"]), page_size=min(limit, 50),
                        pubtime_begin_s=int(since.timestamp()), pubtime_end_s=int(now.timestamp()))
        if platform == "twitter":
            args[key] += f" since:{since.date()}"
        if platform == "tiktok":
            args["count"] = min(limit, 50)
        try:
            data = http(f"{base_url}/api/v1/{path}", headers=headers,
                        **({"body": args} if method == "POST" else {"query": args}))
            if not isinstance(data, dict) or data.get("code") != 200 or not isinstance(data.get("data"), (dict, list)):
                raise RequestError("TikHub rejected the query or omitted data")
            parsed = parse_youtube(data, now) if platform == "youtube" else PARSERS[platform](data)
            candidates = [item for row in parsed if (item := normalized(row, label, filters)) is not None]
            ranked = sorted(candidates, key=lambda item: item["score"], reverse=True)
            unique = {}
            for item in ranked:
                unique.setdefault(item["id"], item)
            batch = list(unique.values())[:limit]
            items.extend(batch)
            ok.append(f"{label}({len(batch)})")
        except RequestError as exc:
            failed.append(f"{label}: {exc}")
        except (TypeError, AttributeError, KeyError, ValueError, OverflowError, RecursionError):
            failed.append(f"{label}: invalid TikHub response")
    credit = "未知"
    if cfg.get("check_credit"):
        try:
            data = http(f"{base_url}/api/v1/tikhub/user/get_user_info", headers=headers, timeout=20)
            if isinstance(data, dict) and isinstance(data.get("user_data"), dict):
                credit = format_tikhub_credit(data["user_data"])
            if credit == "未知":
                failed.append("TikHub credit: balance unavailable")
        except RequestError as exc:
            failed.append(f"TikHub credit: {exc}")
    return items, ok, failed, credit
