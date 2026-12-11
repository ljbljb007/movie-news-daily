"""Snapshot anomaly radar, rule-based pre-filtering, signal scoring, and pre-clustering hints."""

from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List, Set, Tuple

from storage import Storage, make_item_id, now_iso

BOX_MILESTONES_WAN = [10000, 20000, 30000, 50000, 100000, 150000, 200000, 300000, 500000]

HIGH_VALUE_TERMS = (
    "定档", "撤档", "破亿", "票房", "奥斯卡", "戛纳", "威尼斯", "柏林", "金鸡", "金像", "金马",
    "预告", "官宣", "开分", "口碑", "重映", "imax", "首映", "立项", "过审", "杀青",
    "box office", "oscar", "oscars", "cannes", "venice", "berlin", "sundance", "trailer",
    "cast", "director", "a24", "greenlit", "premiere", "exclusive", "sequel", "studio",
    "acquisition", "awards", "critics", "nomination",
)

LOW_VALUE_FLUFF = (
    "movies you forgot", "things you missed", "quiz:", "ranked from worst to best",
    "every movie ranked", "astrology", "zodiac", "穿搭", "生图", "恋情瓜", "绯闻",
    "机场街拍", "明星同款", "网红打卡",
)

EN_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "after", "over", "about",
    "new", "movie", "movies", "film", "films", "official", "first", "says", "reveals",
    "gets", "set", "are", "was", "were", "has", "have", "its", "his", "her", "their",
    "why", "how", "what", "when", "where", "will", "more", "than", "top", "best",
}


def _format_yi(wan: float) -> str:
    if wan >= 10000:
        return f"{wan / 10000:.2f}亿"
    return f"{wan:.0f}万"


def detect_snapshot_anomalies(storage: Storage, snapshots: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Compare incoming snapshots against previous snapshots in SQLite and emit signal items."""
    signals: List[Dict[str, Any]] = []
    ts = now_iso()

    for snap in snapshots:
        platform = snap["platform"]
        movie_id = str(snap["movie_id"])
        chart_type = snap["chart_type"]
        title = snap["title"]
        prev = storage.get_previous_snapshot(platform, movie_id, chart_type)

        if platform == "douban":
            curr_r = float(snap.get("rating") or 0)
            curr_cnt = int(snap.get("rating_count") or 0)
            url = (snap.get("extra") or {}).get("url") or f"https://movie.douban.com/subject/{movie_id}/"

            if prev is not None:
                prev_r = float(prev.get("rating") or 0)
                if prev_r == 0 and curr_r >= 6.0 and curr_cnt >= 500:
                    sig_title = f"【豆瓣开分】《{title}》豆瓣开分 {curr_r:.1f}（{curr_cnt:,}人评价）"
                    signals.append(
                        {
                            "id": make_item_id(f"sig_douban_open_{movie_id}_{curr_r:.1f}"),
                            "source_id": "signal_radar",
                            "source_name": "电影异动雷达",
                            "category": "signal",
                            "lang": "zh",
                            "title": sig_title,
                            "url": url,
                            "mobile_url": f"https://m.douban.com/movie/subject/{movie_id}/",
                            "desc": f"《{title}》首次开出豆瓣评分 {curr_r:.1f}，当前评价人数 {curr_cnt:,}。",
                            "hot_score": float(curr_cnt),
                            "published_at": ts,
                            "signal_score": 92.0,
                            "extra": {"signal_type": "douban_score_open", "movie_title": title, "rating": curr_r},
                        }
                    )
                elif prev_r > 0 and curr_r > 0 and abs(curr_r - prev_r) >= 0.3 and curr_cnt >= 1000:
                    direction = "上涨" if curr_r > prev_r else "下跌"
                    sig_title = f"【口碑异动】《{title}》豆瓣评分{direction}至 {curr_r:.1f}（原 {prev_r:.1f}）"
                    signals.append(
                        {
                            "id": make_item_id(f"sig_douban_shift_{movie_id}_{ts[:10]}_{curr_r:.1f}"),
                            "source_id": "signal_radar",
                            "source_name": "电影异动雷达",
                            "category": "signal",
                            "lang": "zh",
                            "title": sig_title,
                            "url": url,
                            "mobile_url": f"https://m.douban.com/movie/subject/{movie_id}/",
                            "desc": f"《{title}》豆瓣评分由 {prev_r:.1f} {direction}至 {curr_r:.1f}（{curr_cnt:,}人评价）。",
                            "hot_score": float(curr_cnt),
                            "published_at": ts,
                            "signal_score": 86.0,
                            "extra": {"signal_type": "douban_score_shift", "movie_title": title, "prev": prev_r, "curr": curr_r},
                        }
                    )
            elif chart_type == "movie_weekly_best" and int(snap.get("rank") or 99) <= 5 and curr_r >= 7.5:
                sig_title = f"【口碑新上榜】《{title}》登豆瓣一周口碑榜 #{snap['rank']}（{curr_r:.1f}分）"
                signals.append(
                    {
                        "id": make_item_id(f"sig_douban_weekly_{movie_id}_{ts[:10]}"),
                        "source_id": "signal_radar",
                        "source_name": "电影异动雷达",
                        "category": "signal",
                        "lang": "zh",
                        "title": sig_title,
                        "url": url,
                        "mobile_url": f"https://m.douban.com/movie/subject/{movie_id}/",
                        "desc": f"本周豆瓣口碑榜新进前五：《{title}》当前评分 {curr_r:.1f}（{curr_cnt:,}人评价）。",
                        "hot_score": float(curr_cnt),
                        "published_at": ts,
                        "signal_score": 82.0,
                        "extra": {"signal_type": "douban_weekly_debut", "movie_title": title},
                    }
                )

        elif platform == "maoyan" and chart_type == "maoyan_boxoffice":
            curr_wan = float(snap.get("box_total_wan") or 0)
            url = f"https://piaofang.maoyan.com/movie/{movie_id}"
            if prev is not None:
                prev_wan = float(prev.get("box_total_wan") or 0)
                crossed = [m for m in BOX_MILESTONES_WAN if prev_wan < m <= curr_wan]
                if crossed:
                    top_m = max(crossed)
                    sig_title = f"【票房破关】《{title}》累计票房突破 {_format_yi(top_m)}（当前 {snap.get('box_total_desc') or _format_yi(curr_wan)}）"
                    signals.append(
                        {
                            "id": make_item_id(f"sig_maoyan_milestone_{movie_id}_{top_m}"),
                            "source_id": "signal_radar",
                            "source_name": "电影异动雷达",
                            "category": "signal",
                            "lang": "zh",
                            "title": sig_title,
                            "url": url,
                            "mobile_url": url,
                            "desc": f"《{title}》累计总票房正式突破 {_format_yi(top_m)}，今日票房占比 {snap.get('box_rate', '')}，排片占比 {snap.get('show_rate', '')}。",
                            "hot_score": curr_wan,
                            "published_at": ts,
                            "signal_score": 95.0,
                            "extra": {"signal_type": "box_milestone", "movie_title": title, "milestone_wan": top_m},
                        }
                    )

    return signals


def score_and_prefilter(items: List[Dict[str, Any]], prefs: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Compute heuristic signal_score and mark obvious muted/fluff items as rejected."""
    watch_kws = [k.strip().lower() for k in (prefs.get("watch_keywords") or []) if k.strip()]
    mute_kws = [k.strip().lower() for k in (prefs.get("mute_keywords") or []) if k.strip()]

    for item in items:
        title = (item.get("title") or "").strip()
        desc = (item.get("desc") or "").strip()
        blob = f"{title} {desc}".lower()

        if mute_kws and any(mk in blob for mk in mute_kws):
            item["signal_score"] = -100.0
            item["status"] = "rejected"
            continue

        # Already assigned high score (e.g. signal radar)
        score = float(item.get("signal_score") or 0)
        if score == 0:
            src_id = item.get("source_id") or ""
            base_map = {
                "rss_variety": 48.0,
                "rss_deadline": 48.0,
                "rss_thr": 46.0,
                "rss_indiewire": 44.0,
                "cn_1905": 44.0,
                "maoyan_boxoffice": 42.0,
                "douban_weekly": 42.0,
                "douban_showing": 40.0,
                "douban_reviews": 40.0,
                "maoyan_expected": 38.0,
                "rss_collider": 34.0,
                "hot_baidu_movie": 32.0,
                "hot_weibo_movie": 30.0,
                "hot_bilibili_movie": 30.0,
            }
            score = base_map.get(src_id, 35.0)

        for term in HIGH_VALUE_TERMS:
            if term in blob:
                score += 6.0

        for fluff in LOW_VALUE_FLUFF:
            if fluff in blob:
                score -= 28.0

        if watch_kws and any(wk in blob for wk in watch_kws):
            score += 25.0

        if len(title) < 6:
            score -= 10.0

        item["signal_score"] = round(min(100.0, max(0.0, score)), 1)
        if item["signal_score"] < 12.0 and item.get("status", "pending") == "pending":
            item["status"] = "rejected"

    return items


def _extract_entities_and_tokens(title: str) -> Tuple[Set[str], Set[str]]:
    entities: Set[str] = set()
    # Chinese book title marks 《...》
    for m in re.findall(r"《([^》]{2,30})》", title):
        entities.add(m.strip().lower())
    # Single/smart quoted titles in English trade headlines
    for m in re.findall(r"[‘'\"“]([^’'\"”]{3,40})[’'\"”]", title):
        entities.add(m.strip().lower())
    # Multi-word capitalized proper nouns
    for m in re.findall(r"\b([A-Z][a-zA-Z0-9]+(?:\s+[A-Z][a-zA-Z0-9]+){1,3})\b", title):
        entities.add(m.strip().lower())

    tokens: Set[str] = set()
    for w in re.findall(r"[a-zA-Z0-9]{3,}", title.lower()):
        if w not in EN_STOPWORDS:
            tokens.add(w)
    # Chinese 2-grams
    zh_runs = re.findall(r"[\u4e00-\u9fff]{2,}", title)
    for run in zh_runs:
        for i in range(len(run) - 1):
            tokens.add(run[i : i + 2])

    return entities, tokens


def assign_pre_clusters(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Assign preliminary cluster keys to help AI merge same-event coverage."""
    sigs: List[Tuple[Set[str], Set[str], str]] = []
    for item in items:
        entities, tokens = _extract_entities_and_tokens(item.get("title") or "")
        assigned_key = ""
        for prev_ent, prev_tok, prev_key in sigs:
            if entities and (entities & prev_ent):
                assigned_key = prev_key
                break
            if tokens and prev_tok:
                union = len(tokens | prev_tok)
                if union > 0 and (len(tokens & prev_tok) / union) >= 0.42:
                    assigned_key = prev_key
                    break
        if not assigned_key:
            basis = ",".join(sorted(entities)) or ",".join(sorted(list(tokens)[:5])) or item.get("id", "")
            assigned_key = f"grp_{hashlib.sha1(basis.encode('utf-8')).hexdigest()[:8]}"
            sigs.append((entities, tokens, assigned_key))
        item["pre_cluster_key"] = assigned_key
    return items
