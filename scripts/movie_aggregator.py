#!/usr/bin/env python3
"""Movie News Aggregator CLI (WorkBuddy + Desktop dual-mode, pure Python 3 stdlib)."""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.dont_write_bytecode = True
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from dedup import assign_pre_clusters, detect_snapshot_anomalies, score_and_prefilter
from extractor import fetch_full_content_for_item
from http_client import HttpClient
from llm_optional import is_llm_configured, llm_curate, llm_triage
from notifier import send_notifications
from renderer import render_html_digest, render_markdown_digest
from sources import (
    AdapterResult,
    dispatch_source,
    fetch_dailyhot_route,
    fetch_douban_movie_detail,
    fetch_maoyan_movie_detail,
    search_douban_subject,
)
from storage import Storage, make_item_id, now_iso, today_str


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _load_json_input(file_path: Optional[str], inline_json: Optional[str]) -> Any:
    if inline_json:
        return json.loads(inline_json)
    if file_path:
        if file_path == "-":
            return json.loads(sys.stdin.read())
        return json.loads(Path(file_path).read_text(encoding="utf-8"))
    raise ValueError("Must provide --file or --json.")


def _collect_all_sources(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    sources = [dict(s) for s in cfg.get("sources", [])]
    for c in cfg.get("custom_rss", []):
        sources.append(
            {
                "id": c.get("id") or f"custom_{make_item_id(c['url'])[:6]}",
                "name": c["name"],
                "type": "rss",
                "url": c["url"],
                "enabled": c.get("enabled", True),
                "lang": c.get("lang", "zh"),
                "category": c.get("category", "news"),
                "ttl_seconds": int(c.get("ttl_seconds", 1200)),
            }
        )
    return [s for s in sources if s.get("enabled", True)]


def cmd_fetch(args: argparse.Namespace, storage: Storage) -> Dict[str, Any]:
    if args.jitter_max > 0 and args.jitter_max >= args.jitter_min and not args.no_jitter:
        delay = random.uniform(args.jitter_min, args.jitter_max)
        time.sleep(delay)

    cfg = storage.load_config()
    prefs = cfg.get("preferences", {})
    client = HttpClient(storage=storage, timeout=12)
    enabled_sources = _collect_all_sources(cfg)
    if args.only_sources:
        wanted = {x.strip() for x in args.only_sources.split(",") if x.strip()}
        enabled_sources = [s for s in enabled_sources if s["id"] in wanted]

    # Order sources so douban_showing & maoyan_showing run before douban_reviews & weibo_movie_hot
    priority = {"douban_collection": 0, "maoyan_boxoffice": 1, "maoyan_showing": 1, "maoyan_coming": 1, "maoyan_expected": 1, "douban_reviews": 2, "weibo_movie_hot": 3}
    enabled_sources.sort(key=lambda s: priority.get(s.get("type", ""), 2))

    all_items: List[Dict[str, Any]] = []
    all_snapshots: List[Dict[str, Any]] = []
    seed_douban_movies: List[Dict[str, Any]] = []
    live_movie_titles: List[str] = []
    degraded: List[Dict[str, Any]] = []
    source_summary: List[Dict[str, Any]] = []

    for src in enabled_sources:
        try:
            res: AdapterResult = dispatch_source(
                client=client,
                src=src,
                seed_movies=seed_douban_movies,
                live_movie_titles=live_movie_titles,
                bypass_cache=args.no_cache,
            )
            all_items.extend(res.items)
            all_snapshots.extend(res.snapshots)
            if src["id"] in ("douban_showing", "douban_weekly"):
                seed_douban_movies.extend(res.items)
            for it in res.items:
                mt = (it.get("extra") or {}).get("movie_title")
                if mt:
                    live_movie_titles.append(mt)
            if "nation_box_overview" in res.extra_meta:
                storage.set_kv("latest_box_overview", res.extra_meta["nation_box_overview"])
            source_summary.append(
                {
                    "id": src["id"],
                    "name": src["name"],
                    "count": len(res.items),
                    "from_cache": res.from_cache,
                    "ok": True,
                }
            )
        except Exception as exc:
            degraded.append({"source_id": src["id"], "source_name": src["name"], "error": str(exc)})
            source_summary.append({"id": src["id"], "name": src["name"], "count": 0, "ok": False, "error": str(exc)})

    # Optional DailyHotApi custom base URL
    dh_base = (cfg.get("dailyhot_base_url") or "").strip()
    if dh_base and not args.only_sources:
        for route in cfg.get("dailyhot_routes", ["douban-movie"]):
            try:
                res = fetch_dailyhot_route(client, dh_base, route, bypass_cache=args.no_cache)
                all_items.extend(res.items)
                source_summary.append({"id": res.source_id, "name": res.source_name, "count": len(res.items), "ok": True})
            except Exception as exc:
                degraded.append({"source_id": f"dailyhot_{route}", "source_name": f"DailyHot:{route}", "error": str(exc)})

    # Snapshot anomaly radar BEFORE inserting current snapshots
    anomalies = detect_snapshot_anomalies(storage, all_snapshots)
    if all_snapshots:
        storage.insert_snapshots(all_snapshots)

    combined = anomalies + all_items
    score_and_prefilter(combined, prefs)
    assign_pre_clusters(combined)
    new_count, _ = storage.upsert_raw_items(combined)

    storage.record_run(
        mode="fetch",
        fetched_total=len(combined),
        new_items=new_count,
        anomalies=len(anomalies),
        degraded=degraded,
    )
    storage.set_kv("latest_degraded_sources", degraded)

    pending = storage.list_pending_items(limit=args.limit_pending)
    for p in pending:
        p["desc"] = (p.get("desc") or "")[:180]
        p.pop("extra_json", None)

    existing_clusters = [
        {
            "cluster_id": c["cluster_id"],
            "title_zh": c["title_zh"],
            "category": c["category"],
            "importance": c["importance"],
            "movie_entities": c.get("movie_entities", []),
            "source_count": c.get("source_count", 1),
        }
        for c in storage.list_clusters()
    ]

    return {
        "ok": True,
        "date": today_str(),
        "fetched_at": now_iso(),
        "fetched_total": len(combined),
        "new_items": new_count,
        "anomalies_detected": len(anomalies),
        "degraded_sources": degraded,
        "sources_summary": source_summary,
        "pending_triage": pending,
        "existing_today_clusters": existing_clusters,
    }


def cmd_fetch_articles(args: argparse.Namespace, storage: Storage) -> Dict[str, Any]:
    raw_ids = [x.strip() for x in args.ids.split(",") if x.strip()]
    items = storage.get_raw_items_by_ids(raw_ids)
    client = HttpClient(storage=storage, timeout=14)
    articles: List[Dict[str, Any]] = []
    for it in items:
        extracted = fetch_full_content_for_item(client, it, max_chars=args.max_chars)
        storage.save_article_text(it["id"], extracted.get("text") or "")
        articles.append(
            {
                "id": it["id"],
                "source_name": it["source_name"],
                "category": it["category"],
                "lang": it["lang"],
                "title": it["title"],
                "url": it["url"],
                "published_at": it["published_at"],
                "pre_cluster_key": it.get("pre_cluster_key", ""),
                "extraction_method": extracted.get("method"),
                "article_text": extracted.get("text") or it.get("desc") or "",
            }
        )
    return {"ok": True, "count": len(articles), "articles": articles}


def cmd_reject(args: argparse.Namespace, storage: Storage) -> Dict[str, Any]:
    raw_ids = [x.strip() for x in args.ids.split(",") if x.strip()]
    updated = storage.update_item_status(raw_ids, "rejected")
    return {"ok": True, "rejected_count": updated}


def cmd_save_curated(args: argparse.Namespace, storage: Storage) -> Dict[str, Any]:
    payload = _load_json_input(args.file, args.json)
    clusters = payload.get("clusters") if isinstance(payload, dict) else payload
    if not isinstance(clusters, list):
        raise ValueError("Expected JSON list or object with 'clusters' array.")

    results = []
    s_alerts = []
    for cl in clusters:
        res = storage.save_or_merge_cluster(cl, digest_date=args.date or today_str())
        results.append(res)
        if cl.get("importance") == "S":
            s_alerts.append({"cluster_id": res["cluster_id"], "title_zh": res.get("title_zh") or cl.get("title_zh"), "summary_zh": cl.get("summary_zh")})

    if args.reject_remaining:
        pending = storage.list_pending_items(date_str=args.date or today_str(), limit=500)
        if pending:
            storage.update_item_status([p["id"] for p in pending], "rejected")

    return {"ok": True, "saved_count": len(results), "results": results, "s_tier_alerts": s_alerts}


def _build_digest_payload(storage: Storage, date_str: str) -> Dict[str, Any]:
    return {
        "date": date_str,
        "generated_at": now_iso(),
        "clusters": storage.list_clusters(date_str),
        "box_overview": storage.get_kv("latest_box_overview", {}),
        "maoyan_top": storage.get_latest_chart_snapshots("maoyan", "maoyan_boxoffice", limit=10),
        "douban_showing": storage.get_latest_chart_snapshots("douban", "movie_showing", limit=8),
        "douban_weekly": storage.get_latest_chart_snapshots("douban", "movie_weekly_best", limit=8),
        "degraded_sources": storage.get_kv("latest_degraded_sources", []),
        "stats": storage.get_day_stats(date_str),
    }


def cmd_digest(args: argparse.Namespace, storage: Storage) -> Dict[str, Any]:
    date_str = args.date or today_str()
    payload = _build_digest_payload(storage, date_str)
    out: Dict[str, Any] = {
        "ok": True,
        "date": date_str,
        "clusters_count": len(payload["clusters"]),
        "degraded_sources": payload["degraded_sources"],
    }

    if args.format in ("markdown", "all"):
        md_text = render_markdown_digest(payload)
        md_path = storage.reports_dir / f"movie-digest-{date_str}.md"
        md_path.write_text(md_text, encoding="utf-8")
        out["markdown_path"] = str(md_path)
        out["markdown"] = md_text

    if args.format in ("json", "site", "all"):
        json_path = storage.reports_dir / f"movie-digest-{date_str}.json"
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        out["json_path"] = str(json_path)

    if args.format in ("html", "site", "all"):
        html_text = render_html_digest(payload)
        html_path = storage.reports_dir / f"movie-digest-{date_str}.html"
        html_path.write_text(html_text, encoding="utf-8")
        out["html_path"] = str(html_path)

    if args.notify:
        cfg = storage.load_config()
        md_for_push = out.get("markdown") or render_markdown_digest(payload)
        out["notifications"] = send_notifications(f"🎬 电影资讯日报 · {date_str}", md_for_push, cfg.get("preferences", {}).get("notify", {}))

    return out


def cmd_movie_info(args: argparse.Namespace, storage: Storage) -> Dict[str, Any]:
    client = HttpClient(storage=storage, timeout=12)
    result: Dict[str, Any] = {"ok": True, "query": args.query, "douban": None, "maoyan": None}

    if args.douban_id:
        result["douban"] = fetch_douban_movie_detail(client, args.douban_id)
    elif args.query:
        matches = search_douban_subject(client, args.query)
        result["douban_candidates"] = matches
        if matches:
            try:
                result["douban"] = fetch_douban_movie_detail(client, matches[0]["douban_id"])
            except Exception as exc:
                result["douban_error"] = str(exc)

    if args.maoyan_id:
        result["maoyan"] = fetch_maoyan_movie_detail(client, args.maoyan_id)
    elif args.query:
        # Match against latest Maoyan snapshots if available
        snaps = storage.get_latest_chart_snapshots("maoyan", "maoyan_boxoffice", limit=50)
        q_low = args.query.strip().lower()
        for s in snaps:
            if q_low in (s.get("title") or "").lower():
                try:
                    result["maoyan"] = fetch_maoyan_movie_detail(client, s["movie_id"])
                except Exception as exc:
                    result["maoyan_error"] = str(exc)
                break
    return result


def cmd_sources(args: argparse.Namespace, storage: Storage) -> Dict[str, Any]:
    cfg = storage.load_config()
    if args.action == "list":
        health = {h["source_id"]: h for h in storage.list_source_health()}
        return {
            "ok": True,
            "builtin_sources": [{**s, "health": health.get(s["id"], {})} for s in cfg.get("sources", [])],
            "custom_rss": cfg.get("custom_rss", []),
            "dailyhot_base_url": cfg.get("dailyhot_base_url", ""),
        }
    if args.action == "add-rss":
        if not args.name or not args.url:
            raise ValueError("add-rss requires --name and --url")
        custom = cfg.setdefault("custom_rss", [])
        sid = f"custom_{make_item_id(args.url)[:6]}"
        custom = [c for c in custom if c.get("url") != args.url]
        custom.append({"id": sid, "name": args.name, "url": args.url, "lang": args.lang or "zh", "category": args.category or "news", "enabled": True})
        cfg["custom_rss"] = custom
        storage.save_config(cfg)
        return {"ok": True, "added": sid, "total_custom_rss": len(custom)}
    if args.action == "remove":
        if not args.id:
            raise ValueError("remove requires --id")
        cfg["custom_rss"] = [c for c in cfg.get("custom_rss", []) if c.get("id") != args.id]
        storage.save_config(cfg)
        return {"ok": True, "removed": args.id}
    if args.action in ("enable", "disable"):
        if not args.id:
            raise ValueError(f"{args.action} requires --id")
        flag = args.action == "enable"
        for s in cfg.get("sources", []):
            if s["id"] == args.id:
                s["enabled"] = flag
        for s in cfg.get("custom_rss", []):
            if s.get("id") == args.id:
                s["enabled"] = flag
        storage.save_config(cfg)
        return {"ok": True, "id": args.id, "enabled": flag}
    if args.action == "set-dailyhot":
        cfg["dailyhot_base_url"] = args.url or ""
        if args.routes:
            cfg["dailyhot_routes"] = [r.strip() for r in args.routes.split(",") if r.strip()]
        storage.save_config(cfg)
        return {"ok": True, "dailyhot_base_url": cfg["dailyhot_base_url"], "dailyhot_routes": cfg.get("dailyhot_routes", [])}
    raise ValueError(f"Unknown sources action: {args.action}")


def cmd_config(args: argparse.Namespace, storage: Storage) -> Dict[str, Any]:
    cfg = storage.load_config()
    prefs = cfg.setdefault("preferences", {})
    if args.watch is not None:
        prefs["watch_keywords"] = [x.strip() for x in args.watch.split(",") if x.strip()]
    if args.mute is not None:
        prefs["mute_keywords"] = [x.strip() for x in args.mute.split(",") if x.strip()]
    if args.digest_time:
        prefs["digest_time"] = args.digest_time.strip()
    notify = prefs.setdefault("notify", {})
    if args.wecom_webhook is not None:
        notify["wecom_webhook"] = args.wecom_webhook.strip()
    if args.feishu_webhook is not None:
        notify["feishu_webhook"] = args.feishu_webhook.strip()
    if args.dingtalk_webhook is not None:
        notify["dingtalk_webhook"] = args.dingtalk_webhook.strip()
    if args.dingtalk_secret is not None:
        notify["dingtalk_secret"] = args.dingtalk_secret.strip()
    if args.bark_url is not None:
        notify["bark_url"] = args.bark_url.strip()
    if args.ntfy_topic is not None:
        notify["ntfy_topic"] = args.ntfy_topic.strip()
    storage.save_config(cfg)
    return {"ok": True, "preferences": prefs}


def cmd_status(args: argparse.Namespace, storage: Storage) -> Dict[str, Any]:
    return {
        "ok": True,
        "data_dir": str(storage.data_dir),
        "today_stats": storage.get_day_stats(),
        "last_run": storage.get_last_run(),
        "source_health": storage.list_source_health(),
    }


def cmd_auto_run(args: argparse.Namespace, storage: Storage) -> Dict[str, Any]:
    if not is_llm_configured():
        return {
            "ok": False,
            "error": "MOVIE_LLM_API_KEY / OPENAI_API_KEY is not set. In WorkBuddy mode, use fetch -> AI triage -> fetch-articles -> save-curated -> digest instead.",
        }
    fetch_res = cmd_fetch(args, storage)
    pending = fetch_res["pending_triage"]
    if not pending:
        return {"ok": True, "stage": "no_new_pending", "fetch": fetch_res}

    triage = llm_triage(pending)
    approve_ids = triage.get("approve_ids") or []
    reject_ids = triage.get("reject_ids") or []
    if reject_ids:
        storage.update_item_status(reject_ids, "rejected")

    if not approve_ids:
        return {"ok": True, "stage": "nothing_approved", "rejected": len(reject_ids)}

    art_ns = argparse.Namespace(ids=",".join(approve_ids[:16]), max_chars=3000)
    art_res = cmd_fetch_articles(art_ns, storage)
    curated = llm_curate(art_res["articles"], storage.list_clusters())
    save_ns = argparse.Namespace(file=None, json=json.dumps(curated, ensure_ascii=False), date=None, reject_remaining=False)
    save_res = cmd_save_curated(save_ns, storage)

    out: Dict[str, Any] = {"ok": True, "approved": len(approve_ids), "rejected": len(reject_ids), "saved": save_res}
    if save_res.get("s_tier_alerts") and args.notify:
        cfg = storage.load_config()
        alert_txt = "\n".join(f"🔥 **{a['title_zh']}**\n{a['summary_zh']}" for a in save_res["s_tier_alerts"])
        out["s_alert_notifications"] = send_notifications("🎬 电影重磅快讯", alert_txt, cfg.get("preferences", {}).get("notify", {}))
    if args.with_digest:
        dig_ns = argparse.Namespace(date=None, format="all", notify=args.notify)
        out["digest"] = cmd_digest(dig_ns, storage)
    return out


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="电影资讯聚合助手 CLI (Pure Python 3 stdlib)")
    parser.add_argument("--data-dir", default="~/.movie-news-aggregator", help="Persistent SQLite & reports directory")
    sub = parser.add_subparsers(dest="command", required=True)

    p_fetch = sub.add_parser("fetch", help="Poll sources, detect anomalies, prefilter, and output pending items")
    p_fetch.add_argument("--jitter-min", type=int, default=0)
    p_fetch.add_argument("--jitter-max", type=int, default=0)
    p_fetch.add_argument("--no-jitter", action="store_true")
    p_fetch.add_argument("--no-cache", action="store_true")
    p_fetch.add_argument("--limit-pending", type=int, default=35)
    p_fetch.add_argument("--only-sources", default="")

    p_art = sub.add_parser("fetch-articles", help="Fetch full article text for approved item IDs")
    p_art.add_argument("--ids", required=True, help="Comma-separated raw_item IDs")
    p_art.add_argument("--max-chars", type=int, default=3500)

    p_rej = sub.add_parser("reject", help="Mark low-value item IDs as rejected")
    p_rej.add_argument("--ids", required=True, help="Comma-separated raw_item IDs")

    p_save = sub.add_parser("save-curated", help="Save AI-curated Chinese summaries and merged event clusters")
    p_save.add_argument("--file", help="Path to JSON file (or '-' for stdin)")
    p_save.add_argument("--json", help="Inline JSON payload")
    p_save.add_argument("--date", default="")
    p_save.add_argument("--reject-remaining", action="store_true")

    p_dig = sub.add_parser("digest", help="Generate daily Markdown and/or interactive HTML movie newspaper")
    p_dig.add_argument("--date", default="")
    p_dig.add_argument("--format", choices=["markdown", "html", "json", "site", "all"], default="all")
    p_dig.add_argument("--notify", action="store_true")

    p_info = sub.add_parser("movie-info", help="Look up movie details via Douban Rexxar + Maoyan")
    p_info.add_argument("--query", default="")
    p_info.add_argument("--douban-id", default="")
    p_info.add_argument("--maoyan-id", default="")

    p_src = sub.add_parser("sources", help="Manage built-in and custom RSS / DailyHotApi sources")
    p_src.add_argument("action", choices=["list", "add-rss", "remove", "enable", "disable", "set-dailyhot"])
    p_src.add_argument("--id", default="")
    p_src.add_argument("--name", default="")
    p_src.add_argument("--url", default="")
    p_src.add_argument("--lang", default="zh")
    p_src.add_argument("--category", default="news")
    p_src.add_argument("--routes", default="")

    p_cfg = sub.add_parser("config", help="Configure watch/mute keywords, digest time, and webhooks")
    p_cfg.add_argument("--watch")
    p_cfg.add_argument("--mute")
    p_cfg.add_argument("--digest-time")
    p_cfg.add_argument("--wecom-webhook")
    p_cfg.add_argument("--feishu-webhook")
    p_cfg.add_argument("--dingtalk-webhook")
    p_cfg.add_argument("--dingtalk-secret")
    p_cfg.add_argument("--bark-url")
    p_cfg.add_argument("--ntfy-topic")

    sub.add_parser("status", help="Inspect today stats and source health")

    p_auto = sub.add_parser("auto-run", help="Headless desktop pipeline using OpenAI-compatible API")
    p_auto.add_argument("--jitter-min", type=int, default=10)
    p_auto.add_argument("--jitter-max", type=int, default=45)
    p_auto.add_argument("--no-jitter", action="store_true")
    p_auto.add_argument("--no-cache", action="store_true")
    p_auto.add_argument("--limit-pending", type=int, default=35)
    p_auto.add_argument("--only-sources", default="")
    p_auto.add_argument("--with-digest", action="store_true")
    p_auto.add_argument("--notify", action="store_true")

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    storage = Storage(args.data_dir)
    try:
        dispatch = {
            "fetch": cmd_fetch,
            "fetch-articles": cmd_fetch_articles,
            "reject": cmd_reject,
            "save-curated": cmd_save_curated,
            "digest": cmd_digest,
            "movie-info": cmd_movie_info,
            "sources": cmd_sources,
            "config": cmd_config,
            "status": cmd_status,
            "auto-run": cmd_auto_run,
        }
        result = dispatch[args.command](args, storage)
        _print_json(result)
        return 0 if result.get("ok", True) else 1
    except Exception as exc:
        _print_json({"ok": False, "error": str(exc)})
        return 1
    finally:
        storage.close()


if __name__ == "__main__":
    raise SystemExit(main())
