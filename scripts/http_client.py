"""Zero-dependency HTTP client with Android mobile headers, TTL cache, ETag, and circuit breaker."""

from __future__ import annotations

import gzip
import hashlib
import json
import random
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

TZ_UTC8 = timezone(timedelta(hours=8))

ANDROID_USER_AGENTS = [
    "Mozilla/5.0 (Linux; Android 14; Pixel 8 Pro Build/AP2A.240805.005) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.6533.103 Mobile Safari/537.36",
    "Mozilla/5.0 (Linux; Android 14; SM-S928B Build/UP1A.231005.007) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.6478.186 Mobile Safari/537.36",
    "Mozilla/5.0 (Linux; Android 13; 2304FPN6DC Build/TKQ1.221114.001) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.6422.165 Mobile Safari/537.36",
    "Mozilla/5.0 (Linux; Android 14; PGT-AN10 Build/HONORVERN) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.6367.179 Mobile Safari/537.36",
    "Mozilla/5.0 (Linux; Android 13; V2241A Build/TP1A.220624.014) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.6312.118 Mobile Safari/537.36",
    "Mozilla/5.0 (Linux; Android 14; PHB110 Build/UKQ1.230924.001) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.6613.88 Mobile Safari/537.36",
]

BLOCK_MARKERS = (
    "sec.douban.com",
    "verify.meituan.com",
    "访问过于频繁",
    "请完成安全验证",
    "captcha",
    "antispider",
)


class RateLimitedError(Exception):
    """Raised when an upstream source returns HTTP 403/429 or an anti-bot challenge."""


@dataclass
class FetchResponse:
    url: str
    status: int
    text: str
    from_cache: bool = False
    elapsed_ms: int = 0
    headers: Dict[str, str] = field(default_factory=dict)

    def json(self) -> Any:
        return json.loads(self.text)


def pick_android_ua(seed: Optional[str] = None) -> str:
    if seed:
        idx = int(hashlib.sha1(seed.encode("utf-8")).hexdigest(), 16) % len(ANDROID_USER_AGENTS)
        return ANDROID_USER_AGENTS[idx]
    return random.choice(ANDROID_USER_AGENTS)


def build_douban_headers(referer: str, ua: Optional[str] = None) -> Dict[str, str]:
    """Build Android mobile browser headers for m.douban.com/rexxar/api/v2/ endpoints."""
    return {
        "User-Agent": ua or pick_android_ua(),
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
        "Accept-Encoding": "gzip, deflate",
        "Referer": referer,
        "Origin": "https://m.douban.com",
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Dest": "empty",
        "Connection": "keep-alive",
    }


def build_maoyan_headers(referer: str = "https://m.maoyan.com/", ajax: bool = False, ua: Optional[str] = None) -> Dict[str, str]:
    headers = {
        "User-Agent": ua or pick_android_ua(),
        "Accept": "application/json, text/plain, */*" if ajax else "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Accept-Encoding": "gzip, deflate",
        "Referer": referer,
    }
    if ajax:
        headers["X-Requested-With"] = "XMLHttpRequest"
    return headers


def build_generic_headers(referer: Optional[str] = None, accept: Optional[str] = None, ua: Optional[str] = None) -> Dict[str, str]:
    headers = {
        "User-Agent": ua or pick_android_ua(),
        "Accept": accept or "application/rss+xml, application/atom+xml, application/xml, application/json, text/html, */*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip, deflate",
    }
    if referer:
        headers["Referer"] = referer
    return headers


def _decode_body(raw: bytes, content_encoding: str, content_type: str) -> str:
    enc = (content_encoding or "").lower()
    if "gzip" in enc:
        try:
            raw = gzip.decompress(raw)
        except Exception:
            pass
    elif "deflate" in enc:
        try:
            raw = zlib.decompress(raw)
        except Exception:
            try:
                raw = zlib.decompress(raw, -zlib.MAX_WBITS)
            except Exception:
                pass

    charset = "utf-8"
    if content_type and "charset=" in content_type.lower():
        part = content_type.lower().split("charset=", 1)[1].split(";", 1)[0].strip().strip('"\'')
        if part:
            charset = part
    try:
        return raw.decode(charset, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def _detect_block(final_url: str, status: int, body: str) -> Optional[str]:
    if status in (403, 429):
        return f"HTTP {status}"
    lower_url = (final_url or "").lower()
    for marker in ("sec.douban.com", "verify.meituan.com"):
        if marker in lower_url:
            return f"Redirected to {marker}"
    head = (body or "")[:2000].lower()
    if head.lstrip().startswith("<") and ("sec.douban.com" in head or "verify.meituan.com" in head or "访问过于频繁" in head or "请完成安全验证" in head):
        return "Anti-bot challenge HTML returned"
    if len(head) < 1200 and any(m in head for m in BLOCK_MARKERS):
        return "Anti-bot block marker detected"
    return None


class HttpClient:
    """Rate-limited, cache-backed HTTP client with per-source circuit breaking."""

    def __init__(self, storage: Any = None, timeout: int = 12, min_delay_strict: Tuple[float, float] = (1.2, 2.6), min_delay_fast: Tuple[float, float] = (0.4, 1.0)) -> None:
        self.storage = storage
        self.timeout = timeout
        self.min_delay_strict = min_delay_strict
        self.min_delay_fast = min_delay_fast
        self._domain_last_ts: Dict[str, float] = {}
        self._ssl_ctx = ssl.create_default_context()

    def _throttle(self, domain: str) -> None:
        now = time.monotonic()
        last = self._domain_last_ts.get(domain)
        if last is not None:
            is_strict = any(d in domain for d in ("douban.com", "maoyan.com", "weibo.com"))
            low, high = self.min_delay_strict if is_strict else self.min_delay_fast
            target_gap = random.uniform(low, high)
            elapsed = now - last
            if elapsed < target_gap:
                time.sleep(target_gap - elapsed)
        self._domain_last_ts[domain] = time.monotonic()

    def get(
        self,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        ttl_seconds: int = 0,
        source_id: Optional[str] = None,
        bypass_cache: bool = False,
        expect_json: bool = False,
    ) -> FetchResponse:
        cache_key = hashlib.sha1(url.encode("utf-8")).hexdigest()
        etag = None
        last_modified = None
        cached_body = None

        if self.storage is not None and source_id:
            in_cooldown, reason = self.storage.is_source_in_cooldown(source_id)
            if in_cooldown:
                raise RateLimitedError(f"Source {source_id} in cooldown: {reason}")

        if self.storage is not None and ttl_seconds > 0 and not bypass_cache:
            cached = self.storage.get_http_cache(cache_key)
            if cached is not None:
                if cached["fresh"]:
                    return FetchResponse(url=url, status=200, text=cached["body"], from_cache=True, elapsed_ms=0)
                etag = cached.get("etag")
                last_modified = cached.get("last_modified")
                cached_body = cached.get("body")

        req_headers = dict(headers or build_generic_headers())
        if etag:
            req_headers["If-None-Match"] = etag
        if last_modified:
            req_headers["If-Modified-Since"] = last_modified

        domain = urllib.parse.urlparse(url).netloc.lower()
        self._throttle(domain)

        start = time.monotonic()
        req = urllib.request.Request(url, headers=req_headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self._ssl_ctx) as resp:
                elapsed_ms = int((time.monotonic() - start) * 1000)
                raw = resp.read()
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                body = _decode_body(raw, resp_headers.get("content-encoding", ""), resp_headers.get("content-type", ""))
                final_url = resp.geturl()
                status = getattr(resp, "status", 200)

                block_reason = _detect_block(final_url, status, body)
                if block_reason:
                    if self.storage is not None and source_id:
                        self.storage.record_source_failure(source_id, block_reason, is_rate_limit=True)
                    raise RateLimitedError(block_reason)

                if expect_json:
                    try:
                        parsed = json.loads(body)
                        if isinstance(parsed, dict) and parsed.get("msg") == "invalid_request":
                            raise RateLimitedError("Douban invalid_request (check Referer/UA)")
                    except RateLimitedError:
                        if self.storage is not None and source_id:
                            self.storage.record_source_failure(source_id, "invalid_request", is_rate_limit=True)
                        raise
                    except json.JSONDecodeError as exc:
                        raise ValueError(f"Expected JSON from {url}, got non-JSON: {body[:120]}") from exc

                if self.storage is not None and ttl_seconds > 0:
                    self.storage.set_http_cache(
                        cache_key=cache_key,
                        url=url,
                        etag=resp_headers.get("etag"),
                        last_modified=resp_headers.get("last-modified"),
                        body=body,
                        ttl_seconds=ttl_seconds,
                    )
                if self.storage is not None and source_id:
                    self.storage.record_source_success(source_id)

                return FetchResponse(
                    url=final_url or url,
                    status=status,
                    text=body,
                    from_cache=False,
                    elapsed_ms=elapsed_ms,
                    headers=resp_headers,
                )

        except urllib.error.HTTPError as err:
            elapsed_ms = int((time.monotonic() - start) * 1000)
            if err.code == 304 and cached_body is not None:
                if self.storage is not None and ttl_seconds > 0:
                    self.storage.touch_http_cache(cache_key, ttl_seconds)
                if self.storage is not None and source_id:
                    self.storage.record_source_success(source_id)
                return FetchResponse(url=url, status=304, text=cached_body, from_cache=True, elapsed_ms=elapsed_ms)

            is_rl = err.code in (403, 429)
            if self.storage is not None and source_id:
                self.storage.record_source_failure(source_id, f"HTTP {err.code}: {err.reason}", is_rate_limit=is_rl)
            if is_rl:
                raise RateLimitedError(f"HTTP {err.code} from {url}") from err
            raise
        except RateLimitedError:
            raise
        except Exception as exc:
            if self.storage is not None and source_id:
                self.storage.record_source_failure(source_id, str(exc), is_rate_limit=False)
            raise
