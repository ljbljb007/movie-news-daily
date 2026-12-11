"""Clean full-text article & movie detail extractor (pure stdlib, JS-safe)."""

from __future__ import annotations

import html
import json
import re
from typing import Any, Dict, List, Optional, Tuple

from http_client import HttpClient, build_douban_headers, build_generic_headers
from sources import fetch_douban_movie_detail, fetch_maoyan_movie_detail

JSON_LD_RE = re.compile(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.S | re.I)
STRIP_BLOCKS_RE = re.compile(
    r"<(script|style|noscript|svg|iframe|nav|header|footer|aside)\b[^>]*>.*?</\1>",
    re.S | re.I,
)
COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
ARTICLE_CONTAINER_RE = re.compile(r"<(article|main)\b[^>]*>(.*?)</\1>", re.S | re.I)
PARAGRAPH_RE = re.compile(r"<p\b[^>]*>(.*?)</p>", re.S | re.I)
TAG_RE = re.compile(r"<[^>]+>")

NOISE_SNIPPETS = (
    "subscribe",
    "newsletter",
    "cookie policy",
    "privacy policy",
    "terms of use",
    "all rights reserved",
    "sign up for",
    "follow us on",
    "read more:",
    "copyright ©",
    "广告",
    "免责声明",
    "责任编辑",
)


def _clean_text(raw: str) -> str:
    txt = TAG_RE.sub(" ", raw or "")
    txt = html.unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


def _extract_json_ld_body(raw_html: str) -> Optional[str]:
    for match in JSON_LD_RE.finditer(raw_html or ""):
        payload_str = match.group(1).strip()
        if not payload_str:
            continue
        try:
            obj = json.loads(payload_str)
        except Exception:
            continue
        candidates = obj if isinstance(obj, list) else [obj]
        for node in candidates:
            if not isinstance(node, dict):
                continue
            if "@graph" in node and isinstance(node["@graph"], list):
                candidates.extend(g for g in node["@graph"] if isinstance(g, dict))
            body = node.get("articleBody")
            if isinstance(body, str) and len(body.strip()) >= 120:
                return html.unescape(body.strip())
    return None


def _extract_meta_description(raw_html: str) -> str:
    for attr in ('property="og:description"', "property='og:description'", 'name="description"', "name='description'"):
        m = re.search(rf'<meta[^>]+{attr}[^>]+content=["\']([^"\']+)["\']', raw_html, re.I)
        if not m:
            m = re.search(rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+{attr}', raw_html, re.I)
        if m:
            return html.unescape(m.group(1)).strip()
    return ""


def extract_article_from_html(raw_html: str, max_chars: int = 3500) -> Tuple[str, str]:
    """Extract clean article text from HTML. Returns (text, extraction_method)."""
    if not raw_html:
        return "", "empty"

    # 1. Prefer JSON-LD articleBody BEFORE stripping scripts
    ld_body = _extract_json_ld_body(raw_html)
    if ld_body:
        return ld_body[:max_chars], "json_ld"

    # 2. Strip all script/style/nav/aside/footer/comments BEFORE looking for <p>
    cleaned = COMMENT_RE.sub("", raw_html)
    cleaned = STRIP_BLOCKS_RE.sub(" ", cleaned)

    container_match = ARTICLE_CONTAINER_RE.search(cleaned)
    region = container_match.group(2) if container_match else cleaned

    paragraphs: List[str] = []
    for p_raw in PARAGRAPH_RE.findall(region):
        p = _clean_text(p_raw)
        if len(p) < 28:
            continue
        low = p.lower()
        if any(noise in low for noise in NOISE_SNIPPETS) and len(p) < 160:
            continue
        paragraphs.append(p)

    if paragraphs:
        joined = "\n\n".join(paragraphs)
        return joined[:max_chars], "article_p"

    # 3. Meta fallback
    meta_desc = _extract_meta_description(raw_html)
    if meta_desc:
        return meta_desc[:max_chars], "meta_fallback"
    return "", "empty"


def fetch_full_content_for_item(client: HttpClient, item: Dict[str, Any], max_chars: int = 3500) -> Dict[str, Any]:
    """Fetch full article or structured movie detail for a single raw_item."""
    extra = item.get("extra_json")
    if isinstance(extra, str):
        try:
            extra = json.loads(extra)
        except Exception:
            extra = {}
    extra = extra or {}

    url = item.get("url") or ""
    src_id = item.get("source_id") or ""

    # 1. Signal radar items already contain full context
    if src_id == "signal_radar":
        text = f"{item.get('title', '')}\n{item.get('desc', '')}".strip()
        return {"id": item["id"], "method": "signal_inline", "text": text[:max_chars]}

    # 2. Douban subject items -> Rexxar movie detail + hot reviews
    if "movie.douban.com/subject/" in url and extra.get("douban_id"):
        did = str(extra["douban_id"])
        try:
            detail = fetch_douban_movie_detail(client, did)
            actors = ", ".join(a.get("name", "") for a in (detail.get("actors") or [])[:6] if a.get("name"))
            directors = ", ".join(d.get("name", "") for d in (detail.get("directors") or [])[:3] if d.get("name"))
            genres = "/".join(detail.get("genres") or [])
            intro = (detail.get("intro") or "").strip()
            rating = ((detail.get("rating") or {}).get("value") or 0)
            rcount = ((detail.get("rating") or {}).get("count") or 0)
            parts = [
                f"片名：{detail.get('title') or extra.get('movie_title', '')}（{detail.get('original_title') or ''}）",
                f"豆瓣评分：{rating}（{rcount}人评价）" if rating else "豆瓣评分：暂无",
                f"导演：{directors}" if directors else "",
                f"主演：{actors}" if actors else "",
                f"类型：{genres}" if genres else "",
                f"上映信息：{' / '.join(detail.get('pubdate') or [])}" if detail.get("pubdate") else "",
                f"简介：{intro}" if intro else "",
            ]
            text = "\n".join(p for p in parts if p)
            return {"id": item["id"], "method": "douban_rexxar_detail", "text": text[:max_chars]}
        except Exception as exc:
            return {"id": item["id"], "method": "douban_fallback", "text": item.get("desc", ""), "error": str(exc)}

    # 3. Douban review items -> fetch mobile review page / rexxar
    if "movie.douban.com/review/" in url and extra.get("review_id"):
        rid = str(extra["review_id"])
        try:
            rev_api = f"https://m.douban.com/rexxar/api/v2/review/{rid}?for_mobile=1"
            resp = client.get(
                rev_api,
                headers=build_douban_headers(f"https://m.douban.com/movie/review/{rid}/"),
                ttl_seconds=3600,
                source_id="douban_review_detail",
                expect_json=True,
            )
            rdata = resp.json()
            content = _clean_text(rdata.get("content") or rdata.get("abstract") or "")
            if content:
                return {"id": item["id"], "method": "douban_rexxar_review", "text": content[:max_chars]}
        except Exception:
            pass

    # 4. Maoyan movie items -> dual-endpoint detail
    if ("maoyan.com/films/" in url or "piaofang.maoyan.com/movie/" in url) and extra.get("maoyan_id"):
        mid = str(extra["maoyan_id"])
        try:
            d = fetch_maoyan_movie_detail(client, mid)
            b = d.get("basic") or {}
            bo = d.get("boxOffice") or {}
            lines = [
                f"片名：{b.get('movieName')}（{b.get('movieEnName')}）",
                f"类型：{b.get('category')} | 时长：{b.get('duration')} | 地区：{b.get('region')}",
                f"导演：{b.get('director')} | 主演：{b.get('stars')}",
                f"上映：{b.get('releaseDate')}",
                f"猫眼评分：{(d.get('rating') or {}).get('MaoYanRating')} | 想看：{(d.get('rating') or {}).get('wish')}",
            ]
            if bo:
                lines.append(f"今日票房：{bo.get('today_box')} | 累计票房：{bo.get('total_box')} | 票房占比：{bo.get('box_rate')} | 排片占比：{bo.get('show_rate')}")
            if (d.get("plot") or {}).get("summary"):
                lines.append(f"剧情简介：{d['plot']['summary']}")
            return {"id": item["id"], "method": "maoyan_detail", "text": "\n".join(lines)[:max_chars]}
        except Exception as exc:
            return {"id": item["id"], "method": "maoyan_fallback", "text": item.get("desc", ""), "error": str(exc)}

    # 5. RSS content:encoded already full
    rss_full = (extra.get("content_encoded") or "").strip()
    if len(rss_full) >= 600:
        return {"id": item["id"], "method": "rss_content", "text": rss_full[:max_chars]}

    # 6. Fetch HTML article and extract cleanly
    if url.startswith("http"):
        try:
            resp = client.get(url, headers=build_generic_headers(), ttl_seconds=3600, source_id="article_fetch")
            text, method = extract_article_from_html(resp.text, max_chars=max_chars)
            if text:
                return {"id": item["id"], "method": method, "text": text}
        except Exception as exc:
            fallback = rss_full or item.get("desc") or ""
            return {"id": item["id"], "method": "desc_fallback", "text": fallback[:max_chars], "error": str(exc)}

    fallback = rss_full or item.get("desc") or item.get("title") or ""
    return {"id": item["id"], "method": "desc_fallback", "text": fallback[:max_chars]}
