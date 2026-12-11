"""Modular movie news & chart adapters inspired by maoyan-movie-api-cf, DailyHotApi, and RSSHub."""

from __future__ import annotations

import html
import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from http_client import HttpClient, build_douban_headers, build_generic_headers, build_maoyan_headers
from storage import make_item_id, now_iso

FILM_HOT_KEYWORDS = (
    "电影", "票房", "定档", "撤档", "首映", "点映", "预告", "影评", "导演", "主演",
    "奥斯卡", "戛纳", "威尼斯", "柏林", "金鸡", "金像", "金马", "豆瓣开分", "院线",
    "档期", "春节档", "暑期档", "国庆档", "贺岁档", "imax", "纪录片", "动画电影",
    "票房破", "重映", "排片", "剧组", "杀青", "开机",
)

XML_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


@dataclass
class AdapterResult:
    source_id: str
    source_name: str
    items: List[Dict[str, Any]] = field(default_factory=list)
    snapshots: List[Dict[str, Any]] = field(default_factory=list)
    extra_meta: Dict[str, Any] = field(default_factory=dict)
    from_cache: bool = False


def parse_box_wan(text_or_unit: Any, unit: str = "") -> float:
    """Convert Maoyan box office values like '154.31亿' or ('29.15', '万') to numeric 万."""
    if text_or_unit is None:
        return 0.0
    s = str(text_or_unit).strip()
    if not s or s in ("--", "暂无"):
        return 0.0
    m = re.search(r"([\d.]+)\s*([万亿]?)", s)
    if not m:
        return 0.0
    val = float(m.group(1))
    u = m.group(2) or unit
    if "亿" in u:
        return round(val * 10000.0, 2)
    return round(val, 2)


def _strip_tags(raw: str) -> str:
    if not raw:
        return ""
    cleaned = re.sub(r"<[^>]+>", " ", raw)
    cleaned = html.unescape(cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


# -------------------- 1. Douban Rexxar API v2 (Android Headers) --------------------


def fetch_douban_collection(client: HttpClient, src: Dict[str, Any], bypass_cache: bool = False) -> AdapterResult:
    col_id = src["collection_id"]
    count = int(src.get("count", 15))
    ttl = int(src.get("ttl_seconds", 1800))
    url = f"https://m.douban.com/rexxar/api/v2/subject_collection/{col_id}/items?start=0&count={count}&for_mobile=1"
    referer = f"https://m.douban.com/subject_collection/{col_id}"
    headers = build_douban_headers(referer=referer)

    resp = client.get(url, headers=headers, ttl_seconds=ttl, source_id=src["id"], bypass_cache=bypass_cache, expect_json=True)
    data = resp.json()
    raw_list = data.get("subject_collection_items") or []

    items: List[Dict[str, Any]] = []
    snapshots: List[Dict[str, Any]] = []
    for idx, entry in enumerate(raw_list, start=1):
        sid = str(entry.get("id") or "")
        title = (entry.get("title") or "").strip()
        if not sid or not title:
            continue
        rating_obj = entry.get("rating") or {}
        rating_val = float(rating_obj.get("value") or 0)
        rating_cnt = int(rating_obj.get("count") or 0)
        info = (entry.get("info") or entry.get("card_subtitle") or "").strip()
        release_date = (entry.get("release_date") or "").strip()
        cover = ((entry.get("cover") or {}).get("url") or "").strip()
        web_url = f"https://movie.douban.com/subject/{sid}/"
        mobile_url = f"https://m.douban.com/movie/subject/{sid}/"

        score_badge = f"【豆瓣 {rating_val:.1f} / {rating_cnt}人】" if rating_val > 0 else "【暂无评分】"
        desc_parts = [score_badge]
        if release_date:
            desc_parts.append(f"上映：{release_date}")
        if info:
            desc_parts.append(info)

        items.append(
            {
                "id": make_item_id(web_url),
                "source_id": src["id"],
                "source_name": src["name"],
                "category": src.get("category", "chart"),
                "lang": "zh",
                "title": f"《{title}》{score_badge}" if src["id"] in ("douban_showing", "douban_weekly", "douban_realtime") else f"《{title}》",
                "url": web_url,
                "mobile_url": mobile_url,
                "desc": " | ".join(desc_parts),
                "hot_score": float(rating_cnt or (100 - idx)),
                "published_at": release_date,
                "cover": cover,
                "extra": {
                    "douban_id": sid,
                    "movie_title": title,
                    "rating": rating_val,
                    "rating_count": rating_cnt,
                    "rank": idx,
                    "collection_id": col_id,
                    "info": info,
                    "release_date": release_date,
                },
            }
        )
        snapshots.append(
            {
                "platform": "douban",
                "movie_id": sid,
                "title": title,
                "rating": rating_val,
                "rating_count": rating_cnt,
                "rank": idx,
                "chart_type": col_id,
                "extra": {"info": info, "release_date": release_date, "url": web_url},
            }
        )

    return AdapterResult(source_id=src["id"], source_name=src["name"], items=items, snapshots=snapshots, from_cache=resp.from_cache)


def fetch_douban_reviews(client: HttpClient, src: Dict[str, Any], seed_movies: List[Dict[str, Any]], bypass_cache: bool = False) -> AdapterResult:
    top_n = int(src.get("top_movies", 3))
    per_movie = int(src.get("reviews_per_movie", 2))
    ttl = int(src.get("ttl_seconds", 3600))
    items: List[Dict[str, Any]] = []
    any_cache = False

    candidates = [m for m in seed_movies if m.get("extra", {}).get("douban_id")][:top_n]
    for m in candidates:
        sid = m["extra"]["douban_id"]
        movie_title = m["extra"].get("movie_title") or m["title"]
        url = f"https://m.douban.com/rexxar/api/v2/movie/{sid}/reviews?start=0&count={per_movie}&order_by=hot&for_mobile=1"
        referer = f"https://m.douban.com/movie/subject/{sid}/"
        resp = client.get(url, headers=build_douban_headers(referer), ttl_seconds=ttl, source_id=src["id"], bypass_cache=bypass_cache, expect_json=True)
        any_cache = any_cache or resp.from_cache
        for rev in (resp.json().get("reviews") or [])[:per_movie]:
            rev_title = (rev.get("title") or "").strip()
            rev_url = (rev.get("url") or rev.get("sharing_url") or "").strip()
            abstract = (rev.get("abstract") or "").strip()
            if not rev_title or not rev_url:
                continue
            useful = int(rev.get("useful_count") or 0)
            author = ((rev.get("user") or {}).get("name") or "").strip()
            items.append(
                {
                    "id": make_item_id(rev_url),
                    "source_id": src["id"],
                    "source_name": src["name"],
                    "category": "review",
                    "lang": "zh",
                    "title": f"《{movie_title}》影评：{rev_title}",
                    "url": rev_url,
                    "mobile_url": rev_url.replace("https://movie.douban.com/", "https://m.douban.com/movie/"),
                    "desc": f"作者：{author} | 有用：{useful} | {abstract}",
                    "hot_score": float(useful),
                    "published_at": rev.get("create_time") or "",
                    "extra": {
                        "douban_id": sid,
                        "movie_title": movie_title,
                        "useful_count": useful,
                        "author": author,
                        "review_id": str(rev.get("id") or ""),
                    },
                }
            )
    return AdapterResult(source_id=src["id"], source_name=src["name"], items=items, from_cache=any_cache)


def fetch_douban_movie_detail(client: HttpClient, douban_id: str, bypass_cache: bool = False) -> Dict[str, Any]:
    url = f"https://m.douban.com/rexxar/api/v2/movie/{douban_id}?for_mobile=1"
    referer = f"https://m.douban.com/movie/subject/{douban_id}/"
    resp = client.get(url, headers=build_douban_headers(referer), ttl_seconds=3600, source_id="douban_detail", bypass_cache=bypass_cache, expect_json=True)
    return resp.json()


def search_douban_subject(client: HttpClient, query: str) -> List[Dict[str, Any]]:
    q = urllib.parse.quote(query)
    url = f"https://m.douban.com/rexxar/api/v2/search?q={q}&type=movie&start=0&count=5"
    resp = client.get(url, headers=build_douban_headers("https://m.douban.com/search/"), ttl_seconds=900, source_id="douban_search", expect_json=True)
    data = resp.json()
    subjects = data.get("subjects") or {}
    items = subjects.get("items") if isinstance(subjects, dict) else []
    results = []
    for entry in items or []:
        target = entry.get("target") or entry
        sid = str(target.get("id") or "")
        if not sid:
            continue
        results.append(
            {
                "douban_id": sid,
                "title": target.get("title") or "",
                "year": target.get("year") or "",
                "rating": (target.get("rating") or {}).get("value") or 0,
                "rating_count": (target.get("rating") or {}).get("count") or 0,
                "card_subtitle": target.get("card_subtitle") or "",
                "url": f"https://movie.douban.com/subject/{sid}/",
            }
        )
    return results


# -------------------- 2. Maoyan Adapters (maoyan-movie-api-cf pattern) --------------------


def fetch_maoyan_boxoffice(client: HttpClient, src: Dict[str, Any], bypass_cache: bool = False) -> AdapterResult:
    ttl = int(src.get("ttl_seconds", 900))
    url = "https://piaofang.maoyan.com/dashboard-ajax/movie?orderType=0&uuid=1a2b3c4d&riskLevel=71&optimusCode=10"
    headers = build_maoyan_headers(referer="https://piaofang.maoyan.com/dashboard/movie", ajax=True)
    resp = client.get(url, headers=headers, ttl_seconds=ttl, source_id=src["id"], bypass_cache=bypass_cache, expect_json=True)
    data = resp.json()
    ml = data.get("movieList") or {}
    nation = ml.get("nationBoxInfo") or {}
    raw_list = ml.get("list") or []

    nation_num = ((nation.get("nationBoxSplitUnit") or {}).get("num") or "").strip()
    nation_unit = ((nation.get("nationBoxSplitUnit") or {}).get("unit") or "").strip()
    overview = {
        "nation_box": f"{nation_num}{nation_unit}".strip(),
        "show_count_desc": nation.get("showCountDesc") or "",
        "view_count_desc": nation.get("viewCountDesc") or "",
        "updated_at": now_iso(),
    }

    items: List[Dict[str, Any]] = []
    snapshots: List[Dict[str, Any]] = []
    for idx, row in enumerate(raw_list[:15], start=1):
        mi = row.get("movieInfo") or {}
        mid = str(mi.get("movieId") or "")
        mname = (mi.get("movieName") or "").strip()
        if not mid or not mname:
            continue
        box_unit = row.get("boxSplitUnit") or {}
        today_str = f"{box_unit.get('num', '')}{box_unit.get('unit', '')}".strip()
        today_wan = parse_box_wan(box_unit.get("num"), str(box_unit.get("unit") or "万"))
        sum_desc = (row.get("sumBoxDesc") or "").strip()
        total_wan = parse_box_wan(sum_desc)
        box_rate = (row.get("boxRate") or "").strip()
        show_rate = (row.get("showCountRate") or "").strip()
        release_info = (mi.get("releaseInfo") or "").strip()
        url_movie = f"https://piaofang.maoyan.com/movie/{mid}"

        if idx <= 8:
            items.append(
                {
                    "id": make_item_id(f"maoyan_bo_{mid}_{overview['updated_at'][:10]}"),
                    "source_id": src["id"],
                    "source_name": src["name"],
                    "category": "boxoffice",
                    "lang": "zh",
                    "title": f"《{mname}》实时票房 {today_str}（累计 {sum_desc or '未知'}）",
                    "url": url_movie,
                    "mobile_url": url_movie,
                    "desc": f"{release_info} | 票房占比 {box_rate} | 排片占比 {show_rate} | 场均人次 {row.get('avgShowView', '')}",
                    "hot_score": today_wan,
                    "published_at": overview["updated_at"],
                    "extra": {
                        "maoyan_id": mid,
                        "movie_title": mname,
                        "today_box": today_str,
                        "today_wan": today_wan,
                        "sum_box_desc": sum_desc,
                        "total_wan": total_wan,
                        "box_rate": box_rate,
                        "show_rate": show_rate,
                        "release_info": release_info,
                        "rank": idx,
                    },
                }
            )
        snapshots.append(
            {
                "platform": "maoyan",
                "movie_id": mid,
                "title": mname,
                "box_today_wan": today_wan,
                "box_total_wan": total_wan,
                "box_total_desc": sum_desc,
                "box_rate": box_rate,
                "show_rate": show_rate,
                "rank": idx,
                "chart_type": "maoyan_boxoffice",
                "extra": {"today_box": today_str, "release_info": release_info, "avg_seat_view": row.get("avgSeatView", "")},
            }
        )

    return AdapterResult(
        source_id=src["id"],
        source_name=src["name"],
        items=items,
        snapshots=snapshots,
        extra_meta={"nation_box_overview": overview},
        from_cache=resp.from_cache,
    )


def fetch_maoyan_showing(client: HttpClient, src: Dict[str, Any], bypass_cache: bool = False) -> AdapterResult:
    ttl = int(src.get("ttl_seconds", 1800))
    url = "https://m.maoyan.com/ajax/movieOnInfoList"
    resp = client.get(url, headers=build_maoyan_headers(ajax=True), ttl_seconds=ttl, source_id=src["id"], bypass_cache=bypass_cache, expect_json=True)
    mlist = resp.json().get("movieList") or []
    items: List[Dict[str, Any]] = []
    for idx, m in enumerate(mlist[:15], start=1):
        mid = str(m.get("id") or "")
        nm = (m.get("nm") or "").strip()
        if not mid or not nm:
            continue
        sc = float(m.get("sc") or 0)
        wish = int(m.get("wish") or 0)
        rt = (m.get("rt") or "").strip()
        star = (m.get("star") or "").strip()
        show_info = (m.get("showInfo") or "").strip()
        items.append(
            {
                "id": make_item_id(f"https://maoyan.com/films/{mid}"),
                "source_id": src["id"],
                "source_name": src["name"],
                "category": "chart",
                "lang": "zh",
                "title": f"《{nm}》猫眼评分 {sc if sc > 0 else '暂无'} | {rt}",
                "url": f"https://www.maoyan.com/films/{mid}",
                "mobile_url": f"https://m.maoyan.com/asgard/movie/{mid}",
                "desc": f"主演：{star} | {show_info} | 想看：{wish}",
                "hot_score": float(wish or (100 - idx)),
                "published_at": rt,
                "cover": (m.get("img") or "").replace("w.h/", ""),
                "extra": {"maoyan_id": mid, "movie_title": nm, "maoyan_score": sc, "wish": wish},
            }
        )
    return AdapterResult(source_id=src["id"], source_name=src["name"], items=items, from_cache=resp.from_cache)


def fetch_maoyan_coming(client: HttpClient, src: Dict[str, Any], bypass_cache: bool = False) -> AdapterResult:
    ttl = int(src.get("ttl_seconds", 3600))
    url = "https://m.maoyan.com/ajax/comingList?ci=1&token=&limit=20"
    resp = client.get(url, headers=build_maoyan_headers(ajax=True), ttl_seconds=ttl, source_id=src["id"], bypass_cache=bypass_cache, expect_json=True)
    coming = resp.json().get("coming") or []
    items: List[Dict[str, Any]] = []
    for m in coming[:15]:
        mid = str(m.get("id") or "")
        nm = (m.get("nm") or "").strip()
        if not mid or not nm:
            continue
        wish = int(m.get("wish") or 0)
        rt = (m.get("rt") or m.get("comingTitle") or "").strip()
        star = (m.get("star") or "").strip()
        items.append(
            {
                "id": make_item_id(f"https://www.maoyan.com/films/{mid}#coming"),
                "source_id": src["id"],
                "source_name": src["name"],
                "category": "release",
                "lang": "zh",
                "title": f"新片定档/待映：《{nm}》({rt} | {wish}人想看)",
                "url": f"https://www.maoyan.com/films/{mid}",
                "mobile_url": f"https://m.maoyan.com/asgard/movie/{mid}",
                "desc": f"主演：{star} | {m.get('showInfo') or ''}",
                "hot_score": float(wish),
                "published_at": rt,
                "cover": (m.get("img") or "").replace("w.h/", ""),
                "extra": {"maoyan_id": mid, "movie_title": nm, "wish": wish, "release_date": rt},
            }
        )
    return AdapterResult(source_id=src["id"], source_name=src["name"], items=items, from_cache=resp.from_cache)


def fetch_maoyan_expected(client: HttpClient, src: Dict[str, Any], bypass_cache: bool = False) -> AdapterResult:
    ttl = int(src.get("ttl_seconds", 3600))
    url = "https://m.maoyan.com/ajax/mostExpected?ci=1&limit=15&offset=0&token="
    resp = client.get(url, headers=build_maoyan_headers(ajax=True), ttl_seconds=ttl, source_id=src["id"], bypass_cache=bypass_cache, expect_json=True)
    coming = resp.json().get("coming") or []
    items: List[Dict[str, Any]] = []
    snapshots: List[Dict[str, Any]] = []
    for idx, m in enumerate(coming[:10], start=1):
        mid = str(m.get("id") or "")
        nm = (m.get("nm") or "").strip()
        if not mid or not nm:
            continue
        wish = int(m.get("wish") or 0)
        ct = (m.get("comingTitle") or "").strip()
        items.append(
            {
                "id": make_item_id(f"https://www.maoyan.com/films/{mid}#expected"),
                "source_id": src["id"],
                "source_name": src["name"],
                "category": "release",
                "lang": "zh",
                "title": f"最受期待榜 #{idx}：《{nm}》({wish:,}人想看 · {ct})",
                "url": f"https://www.maoyan.com/films/{mid}",
                "mobile_url": f"https://m.maoyan.com/asgard/movie/{mid}",
                "desc": f"上映时间：{ct} | 猫眼想看数：{wish:,}",
                "hot_score": float(wish),
                "published_at": ct,
                "extra": {"maoyan_id": mid, "movie_title": nm, "wish": wish, "rank": idx},
            }
        )
        snapshots.append(
            {
                "platform": "maoyan",
                "movie_id": mid,
                "title": nm,
                "rating_count": wish,
                "rank": idx,
                "chart_type": "maoyan_expected",
                "extra": {"coming_title": ct},
            }
        )
    return AdapterResult(source_id=src["id"], source_name=src["name"], items=items, snapshots=snapshots, from_cache=resp.from_cache)


def fetch_maoyan_movie_detail(client: HttpClient, movie_id: str, bypass_cache: bool = False) -> Dict[str, Any]:
    """Dual-endpoint detail lookup modeled on 2120805145/maoyan-movie-api-cf."""
    api_url = f"https://api.maoyan.com/mmdb/movie/v3/{movie_id}.json"
    headers = build_maoyan_headers(referer="https://www.maoyan.com/", ajax=True)
    resp = client.get(api_url, headers=headers, ttl_seconds=3600, source_id="maoyan_detail", bypass_cache=bypass_cache, expect_json=True)
    movie = (resp.json().get("data") or {}).get("movie") or {}

    bo_info: Dict[str, Any] = {}
    try:
        bo_res = fetch_maoyan_boxoffice(client, {"id": "maoyan_boxoffice", "name": "猫眼实时票房", "ttl_seconds": 900}, bypass_cache=bypass_cache)
        for snap in bo_res.snapshots:
            if snap["movie_id"] == str(movie_id):
                bo_info = {
                    "today_box": snap["extra"].get("today_box"),
                    "total_box": snap.get("box_total_desc"),
                    "box_rate": snap.get("box_rate"),
                    "show_rate": snap.get("show_rate"),
                }
                break
    except Exception:
        pass

    return {
        "movieId": str(movie.get("id") or movie_id),
        "basic": {
            "movieName": movie.get("nm") or "",
            "movieEnName": movie.get("enm") or "",
            "director": movie.get("dir") or "",
            "stars": movie.get("star") or "",
            "category": movie.get("cat") or "",
            "releaseDate": movie.get("rt") or "",
            "duration": f"{movie['dur']}分钟" if movie.get("dur") else "",
            "region": movie.get("src") or "",
            "poster": (movie.get("img") or "").replace("w.h/", ""),
        },
        "rating": {
            "MaoYanRating": movie.get("sc") or 0,
            "wish": movie.get("wish") or 0,
        },
        "boxOffice": bo_info,
        "plot": {"summary": (movie.get("dra") or "").strip()},
        "_meta": {
            "fromCache": resp.from_cache,
            "dataSources": ["api.maoyan.com", "piaofang.maoyan.com"],
            "requestTime": now_iso(),
        },
    }


# -------------------- 3. RSS / Atom & RSSHub Universal Adapter --------------------


def _extract_tag_regex(block: str, tag: str) -> str:
    m = re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", block, re.S | re.I)
    if not m:
        return ""
    val = m.group(1).strip()
    cdata = re.match(r"^\s*<!\[CDATA\[(.*?)\]\]>\s*$", val, re.S)
    if cdata:
        val = cdata.group(1)
    return html.unescape(val).strip()


def parse_rss_or_atom(xml_text: str, limit: int = 15) -> List[Dict[str, Any]]:
    """Parse RSS 2.0 or Atom 1.0 with resilient regex fallback for malformed feeds."""
    cleaned = XML_CTRL_RE.sub("", xml_text or "")
    entries: List[Dict[str, Any]] = []
    try:
        root = ET.fromstring(cleaned.encode("utf-8"))
        # RSS 2.0
        items = root.findall(".//item")
        if items:
            for it in items[:limit]:
                title = html.unescape((it.findtext("title") or "").strip())
                link = (it.findtext("link") or "").strip()
                desc_raw = it.findtext("description") or ""
                content_enc = ""
                for child in it:
                    if child.tag.endswith("}encoded") or child.tag == "encoded":
                        content_enc = child.text or ""
                        break
                pub = (it.findtext("pubDate") or "").strip()
                if not pub:
                    for child in it:
                        if child.tag.endswith("}date"):
                            pub = (child.text or "").strip()
                            break
                cover = ""
                enc = it.find("enclosure")
                if enc is not None and enc.attrib.get("url"):
                    cover = enc.attrib["url"]
                if title and link:
                    entries.append(
                        {
                            "title": title,
                            "url": link,
                            "desc": _strip_tags(desc_raw)[:400],
                            "content_encoded": _strip_tags(content_enc),
                            "published_at": pub,
                            "cover": cover,
                        }
                    )
            return entries

        # Atom 1.0
        atom_ns = "{http://www.w3.org/2005/Atom}"
        atom_entries = root.findall(f".//{atom_ns}entry") or root.findall(".//entry")
        for ent in atom_entries[:limit]:
            title_el = ent.find(f"{atom_ns}title")
            if title_el is None:
                title_el = ent.find("title")
            title = html.unescape((title_el.text or "").strip()) if title_el is not None else ""
            link = ""
            for lel in ent.findall(f"{atom_ns}link") + ent.findall("link"):
                href = lel.attrib.get("href")
                rel = lel.attrib.get("rel", "alternate")
                if href and rel in ("alternate", ""):
                    link = href.strip()
                    break
            sum_el = ent.find(f"{atom_ns}summary")
            if sum_el is None:
                sum_el = ent.find("summary")
            cont_el = ent.find(f"{atom_ns}content")
            if cont_el is None:
                cont_el = ent.find("content")
            upd_el = ent.find(f"{atom_ns}updated")
            if upd_el is None:
                upd_el = ent.find("published") or ent.find("updated")
            if title and link:
                entries.append(
                    {
                        "title": title,
                        "url": link,
                        "desc": _strip_tags((sum_el.text if sum_el is not None else "") or "")[:400],
                        "content_encoded": _strip_tags((cont_el.text if cont_el is not None else "") or ""),
                        "published_at": (upd_el.text.strip() if upd_el is not None and upd_el.text else ""),
                        "cover": "",
                    }
                )
        return entries
    except ET.ParseError:
        # Regex fallback for feeds with unclosed CDATA / stray entities
        blocks = re.findall(r"<item\b[^>]*>(.*?)</item>", cleaned, re.S | re.I)
        if not blocks:
            blocks = re.findall(r"<entry\b[^>]*>(.*?)</entry>", cleaned, re.S | re.I)
        for blk in blocks[:limit]:
            title = _strip_tags(_extract_tag_regex(blk, "title"))
            link = _extract_tag_regex(blk, "link")
            if not link:
                m_href = re.search(r'<link[^>]+href=["\']([^"\']+)["\']', blk, re.I)
                if m_href:
                    link = m_href.group(1).strip()
            desc = _strip_tags(_extract_tag_regex(blk, "description") or _extract_tag_regex(blk, "summary"))
            content_enc = _strip_tags(_extract_tag_regex(blk, "content:encoded") or _extract_tag_regex(blk, "content"))
            pub = _extract_tag_regex(blk, "pubDate") or _extract_tag_regex(blk, "updated")
            if title and link:
                entries.append(
                    {
                        "title": title,
                        "url": link,
                        "desc": desc[:400],
                        "content_encoded": content_enc,
                        "published_at": pub,
                        "cover": "",
                    }
                )
        return entries


def fetch_rss_source(client: HttpClient, src: Dict[str, Any], bypass_cache: bool = False) -> AdapterResult:
    ttl = int(src.get("ttl_seconds", 1200))
    resp = client.get(src["url"], headers=build_generic_headers(), ttl_seconds=ttl, source_id=src["id"], bypass_cache=bypass_cache)
    parsed = parse_rss_or_atom(resp.text, limit=int(src.get("limit", 12)))
    items: List[Dict[str, Any]] = []
    for entry in parsed:
        items.append(
            {
                "id": make_item_id(entry["url"]),
                "source_id": src["id"],
                "source_name": src["name"],
                "category": src.get("category", "news"),
                "lang": src.get("lang", "en"),
                "title": entry["title"],
                "url": entry["url"],
                "mobile_url": entry["url"],
                "desc": entry["desc"],
                "hot_score": 0.0,
                "published_at": entry["published_at"],
                "cover": entry["cover"],
                "extra": {"content_encoded": entry.get("content_encoded", "")},
            }
        )
    return AdapterResult(source_id=src["id"], source_name=src["name"], items=items, from_cache=resp.from_cache)


# -------------------- 4. Chinese Vertical Media & Hot Boards (DailyHotApi style) --------------------


def fetch_1905_news(client: HttpClient, src: Dict[str, Any], bypass_cache: bool = False) -> AdapterResult:
    ttl = int(src.get("ttl_seconds", 1200))
    url = src.get("url") or "https://www.1905.com/list-p-catid-220.html"
    resp = client.get(url, headers=build_generic_headers(referer="https://www.1905.com/"), ttl_seconds=ttl, source_id=src["id"], bypass_cache=bypass_cache)
    matches = re.findall(r'<a[^>]+href="(https?://www\.1905\.com/news/(\d{8})/\d+\.shtml)"[^>]*>(.*?)</a>', resp.text, re.S)
    seen = set()
    items: List[Dict[str, Any]] = []
    for art_url, ymd, raw_title in matches:
        title = _strip_tags(raw_title)
        if not title or len(title) < 6 or art_url in seen:
            continue
        seen.add(art_url)
        pub_date = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}"
        items.append(
            {
                "id": make_item_id(art_url),
                "source_id": src["id"],
                "source_name": src["name"],
                "category": src.get("category", "news"),
                "lang": "zh",
                "title": title,
                "url": art_url,
                "mobile_url": art_url,
                "desc": f"1905电影网快讯（{pub_date}）",
                "hot_score": 0.0,
                "published_at": pub_date,
                "extra": {"pub_date": pub_date},
            }
        )
        if len(items) >= 15:
            break
    return AdapterResult(source_id=src["id"], source_name=src["name"], items=items, from_cache=resp.from_cache)


def fetch_baidu_movie_hot(client: HttpClient, src: Dict[str, Any], bypass_cache: bool = False) -> AdapterResult:
    ttl = int(src.get("ttl_seconds", 1200))
    url = "https://top.baidu.com/api/board?platform=wise&tab=movie"
    resp = client.get(url, headers=build_generic_headers(referer="https://top.baidu.com/", accept="application/json"), ttl_seconds=ttl, source_id=src["id"], bypass_cache=bypass_cache, expect_json=True)
    cards = ((resp.json().get("data") or {}).get("cards") or [])
    raw_list = []
    if cards and cards[0].get("content"):
        raw_list = cards[0]["content"][0].get("content") or []
    items: List[Dict[str, Any]] = []
    for row in raw_list[:10]:
        title = (row.get("word") or row.get("query") or row.get("title") or "").strip()
        link = (row.get("url") or row.get("appUrl") or "").strip()
        if not title or not link:
            continue
        raw_desc = row.get("desc")
        if isinstance(raw_desc, list):
            desc = " | ".join(str(x).strip() for x in raw_desc if str(x).strip())
        else:
            desc = str(raw_desc or "").strip()
        raw_hot = row.get("hotScore")
        if isinstance(raw_hot, dict):
            hot_val = float(raw_hot.get("value") or 0)
        else:
            hot_val = float(raw_hot or 0)
        idx = int(row.get("index") or 0)
        cover = ((row.get("imgInfo") or {}).get("src") or "").strip()
        items.append(
            {
                "id": make_item_id(f"baidu_movie_{title}"),
                "source_id": src["id"],
                "source_name": src["name"],
                "category": "hot",
                "lang": "zh",
                "title": f"百度电影热搜 #{idx}：《{title}》",
                "url": link,
                "mobile_url": link,
                "desc": desc or f"百度电影热搜指数 {int(hot_val)}",
                "hot_score": hot_val,
                "published_at": now_iso(),
                "cover": cover,
                "extra": {"movie_title": title, "rank": idx},
            }
        )
    return AdapterResult(source_id=src["id"], source_name=src["name"], items=items, from_cache=resp.from_cache)


def fetch_weibo_movie_hot(client: HttpClient, src: Dict[str, Any], live_movie_titles: List[str], bypass_cache: bool = False) -> AdapterResult:
    ttl = int(src.get("ttl_seconds", 900))
    url = "https://weibo.com/ajax/side/hotSearch"
    resp = client.get(url, headers=build_generic_headers(referer="https://weibo.com/", accept="application/json"), ttl_seconds=ttl, source_id=src["id"], bypass_cache=bypass_cache, expect_json=True)
    realtime = ((resp.json().get("data") or {}).get("realtime") or [])
    items: List[Dict[str, Any]] = []
    title_tokens = [t for t in live_movie_titles if len(t) >= 2]
    for row in realtime:
        word = (row.get("word") or row.get("note") or "").strip()
        if not word:
            continue
        cat = (row.get("category") or "").strip()
        low = word.lower()
        is_film_kw = any(kw in low for kw in FILM_HOT_KEYWORDS)
        is_live_movie = any(t in word for t in title_tokens)
        if not (is_film_kw or is_live_movie or "电影" in cat):
            continue
        q = urllib.parse.quote(f"#{word}#")
        link = f"https://s.weibo.com/weibo?q={q}"
        num = float(row.get("num") or 0)
        items.append(
            {
                "id": make_item_id(f"weibo_movie_{word}"),
                "source_id": src["id"],
                "source_name": src["name"],
                "category": "hot",
                "lang": "zh",
                "title": f"微博热议：{word}",
                "url": link,
                "mobile_url": link,
                "desc": f"分类：{cat or '影视'} | 热度：{int(num):,}",
                "hot_score": num,
                "published_at": now_iso(),
                "extra": {"category_tag": cat, "raw_hot": num},
            }
        )
        if len(items) >= 10:
            break
    return AdapterResult(source_id=src["id"], source_name=src["name"], items=items, from_cache=resp.from_cache)


def fetch_bilibili_movie_rank(client: HttpClient, src: Dict[str, Any], bypass_cache: bool = False) -> AdapterResult:
    ttl = int(src.get("ttl_seconds", 1800))
    url = "https://api.bilibili.com/x/web-interface/ranking/v2?rid=181&type=all"
    resp = client.get(url, headers=build_generic_headers(referer="https://www.bilibili.com/", accept="application/json"), ttl_seconds=ttl, source_id=src["id"], bypass_cache=bypass_cache, expect_json=True)
    vlist = ((resp.json().get("data") or {}).get("list") or [])
    items: List[Dict[str, Any]] = []
    for v in vlist[:15]:
        tname = (v.get("tname") or "").strip()
        title = (v.get("title") or "").strip()
        bvid = (v.get("bvid") or "").strip()
        if not title or not bvid:
            continue
        # Prioritize film commentary/reviews/trailers over pure short edits
        if tname == "影视剪辑" and not any(k in title for k in ("解说", "影评", "深度", "解析", "拉片", "票房", "预告")):
            continue
        stat = v.get("stat") or {}
        view = float(stat.get("view") or 0)
        link = f"https://www.bilibili.com/video/{bvid}"
        items.append(
            {
                "id": make_item_id(link),
                "source_id": src["id"],
                "source_name": src["name"],
                "category": "review",
                "lang": "zh",
                "title": title,
                "url": link,
                "mobile_url": f"https://m.bilibili.com/video/{bvid}",
                "desc": f"UP主：{(v.get('owner') or {}).get('name', '')} | 分区：{tname} | 播放：{int(view):,}",
                "hot_score": view,
                "published_at": now_iso(),
                "cover": v.get("pic") or "",
                "extra": {"bvid": bvid, "tname": tname, "view": view},
            }
        )
        if len(items) >= 8:
            break
    return AdapterResult(source_id=src["id"], source_name=src["name"], items=items, from_cache=resp.from_cache)


def fetch_dailyhot_route(client: HttpClient, base_url: str, route: str, bypass_cache: bool = False) -> AdapterResult:
    base = base_url.rstrip("/")
    url = f"{base}/{route.lstrip('/')}"
    src_id = f"dailyhot_{route.strip('/').replace('/', '_')}"
    resp = client.get(url, headers=build_generic_headers(accept="application/json"), ttl_seconds=1200, source_id=src_id, bypass_cache=bypass_cache, expect_json=True)
    payload = resp.json()
    title_prefix = payload.get("title") or route
    items: List[Dict[str, Any]] = []
    for row in (payload.get("data") or [])[:15]:
        t = (row.get("title") or "").strip()
        u = (row.get("url") or row.get("mobileUrl") or "").strip()
        if not t or not u:
            continue
        items.append(
            {
                "id": make_item_id(u),
                "source_id": src_id,
                "source_name": f"DailyHot:{title_prefix}",
                "category": "hot",
                "lang": "zh",
                "title": t,
                "url": u,
                "mobile_url": row.get("mobileUrl") or u,
                "desc": (row.get("desc") or "").strip(),
                "hot_score": float(row.get("hot") or 0),
                "published_at": str(row.get("timestamp") or ""),
                "cover": row.get("cover") or "",
                "extra": {"dailyhot_route": route},
            }
        )
    return AdapterResult(source_id=src_id, source_name=f"DailyHot:{title_prefix}", items=items, from_cache=resp.from_cache)


def dispatch_source(
    client: HttpClient,
    src: Dict[str, Any],
    seed_movies: List[Dict[str, Any]],
    live_movie_titles: List[str],
    bypass_cache: bool = False,
) -> AdapterResult:
    stype = src["type"]
    if stype == "douban_collection":
        return fetch_douban_collection(client, src, bypass_cache=bypass_cache)
    if stype == "douban_reviews":
        return fetch_douban_reviews(client, src, seed_movies=seed_movies, bypass_cache=bypass_cache)
    if stype == "maoyan_boxoffice":
        return fetch_maoyan_boxoffice(client, src, bypass_cache=bypass_cache)
    if stype == "maoyan_showing":
        return fetch_maoyan_showing(client, src, bypass_cache=bypass_cache)
    if stype == "maoyan_coming":
        return fetch_maoyan_coming(client, src, bypass_cache=bypass_cache)
    if stype == "maoyan_expected":
        return fetch_maoyan_expected(client, src, bypass_cache=bypass_cache)
    if stype == "rss":
        return fetch_rss_source(client, src, bypass_cache=bypass_cache)
    if stype == "cn_1905":
        return fetch_1905_news(client, src, bypass_cache=bypass_cache)
    if stype == "baidu_movie_hot":
        return fetch_baidu_movie_hot(client, src, bypass_cache=bypass_cache)
    if stype == "weibo_movie_hot":
        return fetch_weibo_movie_hot(client, src, live_movie_titles=live_movie_titles, bypass_cache=bypass_cache)
    if stype == "bilibili_movie_rank":
        return fetch_bilibili_movie_rank(client, src, bypass_cache=bypass_cache)
    raise ValueError(f"Unsupported source type: {stype}")
