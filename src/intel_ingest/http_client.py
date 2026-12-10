"""Bounded JSON requests with sanitized transport errors."""

import json
import urllib.error
import urllib.parse
import urllib.request

PROXY_NAMES = frozenset(("http_proxy", "https_proxy", "all_proxy"))
MAX_RESPONSE_BYTES = 16 * 1024 * 1024


class RequestError(RuntimeError):
    def __init__(self, message, status=None, retry_after=None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class SameOriginRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed):
        self.allowed = allowed

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        origin = urllib.parse.urlsplit(req.full_url)
        destination = urllib.parse.urlsplit(newurl)
        if (self.allowed and req.get_method() == "GET" and origin.scheme == "https" and
                (origin.scheme, origin.netloc) == (destination.scheme, destination.netloc)):
            return super().redirect_request(req, fp, code, msg, headers, newurl)
        return None


def direct_environment(environ):
    return {key: value for key, value in environ.items() if key.lower() not in PROXY_NAMES}


def request_json(url, *, query=None, body=None, headers=None, timeout=35, direct=False, same_origin_redirects=False):
    if query:
        url += "?" + urllib.parse.urlencode(query, doseq=True)
    request = urllib.request.Request(url, headers={"Accept": "application/json", **(headers or {})})
    if body is not None:
        request.data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        request.add_header("Content-Type", "application/json; charset=utf-8")
    handlers = [SameOriginRedirect(same_origin_redirects)]
    if direct:
        handlers.append(urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise RequestError("HTTP response exceeds size limit")
        return json.loads(raw)
    except urllib.error.HTTPError as exc:
        with exc:
            retry_after = exc.headers.get("Retry-After")
            raise RequestError(f"HTTP {exc.code}", exc.code, retry_after) from None
    except (OSError, urllib.error.URLError):
        raise RequestError("HTTP connection failed") from None
    except (UnicodeError, json.JSONDecodeError):
        raise RequestError("HTTP response is not valid JSON") from None
