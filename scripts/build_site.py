#!/usr/bin/env python3
"""Build static site (`dist/`) for Cloudflare Pages from Movie News Aggregator."""

from __future__ import annotations

import argparse
import html
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Tuple

ROOT_DIR = Path(__file__).resolve().parent.parent
AGGREGATOR = ROOT_DIR / "scripts" / "movie_aggregator.py"


def _run_cli(data_dir: Path, cli_args: List[str]) -> dict:
    cmd = [sys.executable, str(AGGREGATOR), "--data-dir", str(data_dir), *cli_args]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    if stderr:
        print(stderr, file=sys.stderr)
    if proc.returncode != 0:
        raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(cli_args)}\n{stdout}\n{stderr}")
    if not stdout:
        return {}
    try:
        return json.loads(stdout)
    except json.JSONDecodeError:
        # Tolerate stray log lines before the JSON payload on stdout.
        start = stdout.find("{")
        if start < 0:
            raise
        return json.loads(stdout[start:])


def _render_archive_index(entries: List[Tuple[str, str]]) -> str:
    items = "\n".join(
        f'<li><a href="./{html.escape(fname)}">{html.escape(date_str)} 电影资讯日报</a></li>'
        for date_str, fname in entries
    )
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>往期电影资讯日报归档</title>
<script>
(function() {{
  var mode = 'auto';
  try {{ mode = localStorage.getItem('movie-theme-mode') || 'auto'; }} catch (e) {{}}
  if (['light', 'dark', 'auto'].indexOf(mode) < 0) mode = 'auto';
  var hour = new Date().getHours();
  document.documentElement.dataset.themeMode = mode;
  document.documentElement.dataset.theme = mode === 'auto' ? ((hour >= 7 && hour < 19) ? 'light' : 'dark') : mode;
}})();
</script>
<style>
  :root, :root[data-theme="dark"] {{ --bg: #0c0d11; --surface: #151821; --border: rgba(255,255,255,0.08); --gold: #e5b95c; --gold-dim: rgba(229,185,92,0.16); --text: #eef0f6; --muted: #9aa3b5; --link: #a5d8ff; color-scheme: dark; }}
  :root[data-theme="light"] {{ --bg: #f6f3ec; --surface: #ffffff; --border: rgba(60,50,20,0.14); --gold: #96690f; --gold-dim: rgba(150,105,15,0.12); --text: #1d2129; --muted: #5c6470; --link: #1864ab; color-scheme: light; }}
  body {{ margin: 0; background: var(--bg); color: var(--text); font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif; transition: background-color .25s, color .25s; }}
  .wrap {{ max-width: 720px; margin: 0 auto; padding: 36px 20px; }}
  .top {{ display: flex; flex-wrap: wrap; gap: 12px; align-items: center; justify-content: space-between; }}
  h1 {{ color: var(--gold); font-size: 24px; margin-bottom: 16px; }}
  a {{ color: var(--link); text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}
  ul {{ list-style: none; padding: 0; display: grid; gap: 10px; }}
  li {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 12px 16px; }}
  .back {{ display: inline-block; margin-bottom: 18px; font-size: 14px; color: var(--gold); }}
  .theme-switch {{ display: inline-flex; gap: 2px; padding: 3px; border: 1px solid var(--border); border-radius: 99px; background: var(--surface); }}
  .theme-btn {{ border: 0; background: transparent; color: var(--muted); padding: 5px 12px; border-radius: 99px; cursor: pointer; font-size: 12px; }}
  .theme-btn.active {{ background: var(--gold-dim); color: var(--gold); font-weight: 700; }}
</style>
</head>
<body>
  <div class="wrap">
    <div class="top">
      <a class="back" href="../">← 返回今日日报</a>
      <div class="theme-switch" role="group" aria-label="主题模式">
        <button class="theme-btn" type="button" data-theme-mode="light" aria-pressed="false">☀ 日间</button>
        <button class="theme-btn" type="button" data-theme-mode="dark" aria-pressed="false">☾ 夜间</button>
        <button class="theme-btn" type="button" data-theme-mode="auto" aria-pressed="false" title="07:00-19:00 日间，其余时间夜间">◐ 自动</button>
      </div>
    </div>
    <h1>📚 往期电影资讯日报归档</h1>
    <ul>{items or '<li>暂无历史归档</li>'}</ul>
  </div>
<script>
(function() {{
  var btns = document.querySelectorAll('.theme-btn');
  function apply(mode) {{
    var hour = new Date().getHours();
    document.documentElement.dataset.themeMode = mode;
    document.documentElement.dataset.theme = mode === 'auto' ? ((hour >= 7 && hour < 19) ? 'light' : 'dark') : mode;
    btns.forEach(function(b) {{
      var on = b.dataset.themeMode === mode;
      b.classList.toggle('active', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
    }});
  }}
  var mode = document.documentElement.dataset.themeMode || 'auto';
  apply(mode);
  btns.forEach(function(b) {{
    b.addEventListener('click', function() {{
      mode = b.dataset.themeMode;
      try {{ localStorage.setItem('movie-theme-mode', mode); }} catch (e) {{}}
      apply(mode);
    }});
  }});
  setInterval(function() {{ if (mode === 'auto') apply('auto'); }}, 60000);
}})();
</script>
</body>
</html>
"""


def _inject_archive_link(html_text: str) -> str:
    link = '<a href="./archive/" style="color:var(--gold);text-decoration:none;margin-left:auto;">📚 往期归档 →</a>'
    marker = "</div>\n  </header>"
    if marker in html_text and "./archive/" not in html_text:
        return html_text.replace(marker, f"      {link}\n    {marker}", 1)
    return html_text



SITE_BASE = "https://movie.297281.xyz"


def _xml_esc(val) -> str:
    return html.escape(str(val or ""), quote=True)


def _feed_items(payload: dict) -> list:
    date_str = payload.get("date", "")
    gen_at = payload.get("generated_at", "")
    items = []
    for i, c in enumerate(payload.get("clusters") or []):
        sources = c.get("sources") or []
        lines = [c.get("summary_zh") or ""]
        lines += [f"- {kp}" for kp in (c.get("key_points") or [])]
        for src in sources:
            pub = f" ({src.get('published_at')})" if src.get("published_at") else ""
            lines.append(f"来源：{src.get('source_name') or ''}{pub} {src.get('url') or ''}".strip())
        items.append({
            "id": c.get("cluster_id") or f"{date_str}-{i + 1}",
            "url": f"{SITE_BASE}/archive/{date_str}.html",
            "external_url": (sources[0].get("url") if sources else "") or f"{SITE_BASE}/archive/{date_str}.html",
            "title": c.get("title_zh") or "",
            "summary": c.get("summary_zh") or "",
            "content_text": "\n".join(x for x in lines if x),
            "date_published": (sorted(str(x.get("published_at")) for x in sources if x.get("published_at")) or [gen_at])[0],
            "tags": [t for t in [c.get("category"), c.get("importance")] if t],
            "_sources": sources,
        })
    return items


def _write_machine_files(out_dir: Path, payload: dict, entries) -> None:
    """Robots/sitemap/llms/feeds/404 so agents can discover and cite the daily."""
    date_str = payload.get("date", "")
    gen_at = payload.get("generated_at", "")
    items = _feed_items(payload)

    (out_dir / "robots.txt").write_text(
        "User-agent: *\n"
        "Allow: /\n"
        f"Sitemap: {SITE_BASE}/sitemap.xml\n",
        encoding="utf-8",
    )

    urls = [(f"{SITE_BASE}/", date_str), (f"{SITE_BASE}/archive/", date_str)]
    urls += [(f"{SITE_BASE}/archive/{d}.html", d) for d, _ in entries]
    sitemap = ['<?xml version="1.0" encoding="UTF-8"?>',
               '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, lastmod in urls:
        sitemap.append(f"  <url><loc>{_xml_esc(loc)}</loc><lastmod>{_xml_esc(lastmod)}</lastmod></url>")
    sitemap.append("</urlset>")
    (out_dir / "sitemap.xml").write_text("\n".join(sitemap) + "\n", encoding="utf-8")

    (out_dir / "llms.txt").write_text(
        "# 电影资讯日报 (Movie News Daily)\n\n"
        "> 每日 AI 精编的中文电影行业日报：精选事件（中文标题/一句话摘要/核心要点/多源出处）、"
        "猫眼实时票房大盘、豆瓣口碑榜。每天北京时间 21:00 更新一期，偶有延迟；"
        "引用时请注明期号日期与生成时间，摘要为 AI 生成，原文版权归各来源媒体所有。\n\n"
        "## 入口\n"
        f"- 最新一期（人类阅读）: {SITE_BASE}/\n"
        f"- JSON Feed（Agent 首选，结构化精选条目）: {SITE_BASE}/feed.json\n"
        f"- RSS: {SITE_BASE}/feed.xml\n"
        f"- 往期归档索引: {SITE_BASE}/archive/\n"
        f"- 单期页面规律: {SITE_BASE}/archive/YYYY-MM-DD.html\n"
        f"- Sitemap: {SITE_BASE}/sitemap.xml\n"
        f"- API 最新一期: {SITE_BASE}/api/v1/latest.json\n"
        f"- API 往期索引: {SITE_BASE}/api/v1/archive.json\n"
        f"- API 单期: {SITE_BASE}/api/v1/date/YYYY-MM-DD.json\n"
        f"- OpenAPI: {SITE_BASE}/api/v1/openapi.json\n\n"
        "## 说明\n"
        "- 只读公开站点，无需注册、鉴权或 API Key；请勿高频抓取，feed 每日只更新一次，建议缓存。\n"
        "- feed 条目字段：id/title/summary/content_text/date_published/tags/url/external_url（原文出处）。\n"
        f"- 当前期号：{date_str}，生成时间：{gen_at}。若期号不是今天，说明今日一期尚未发布。\n",
        encoding="utf-8",
    )

    feed = {
        "version": "https://jsonfeed.org/version/1.1",
        "title": "电影资讯日报",
        "home_page_url": f"{SITE_BASE}/",
        "feed_url": f"{SITE_BASE}/feed.json",
        "description": "每日 AI 精编电影行业精选事件，含摘要、要点与多源出处。",
        "language": "zh-CN",
        "items": [{k: v for k, v in it.items() if not k.startswith("_")} for it in items],
    }
    (out_dir / "feed.json").write_text(json.dumps(feed, ensure_ascii=False, indent=2), encoding="utf-8")

    from email.utils import format_datetime
    from datetime import datetime
    try:
        pub_date = format_datetime(datetime.fromisoformat(gen_at))
    except Exception:
        pub_date = ""
    rss = ['<?xml version="1.0" encoding="UTF-8"?>', '<rss version="2.0"><channel>',
           "<title>电影资讯日报</title>", f"<link>{SITE_BASE}/</link>",
           "<description>每日 AI 精编电影行业精选事件，含摘要、要点与多源出处。</description>",
           "<language>zh-CN</language>"]
    if pub_date:
        rss.append(f"<lastBuildDate>{pub_date}</lastBuildDate>")
    for it in items:
        rss.append("<item>"
                   f"<title>{_xml_esc(it['title'])}</title>"
                   f"<link>{_xml_esc(it['external_url'])}</link>"
                   f"<guid isPermaLink=\"false\">{_xml_esc(it['id'])}</guid>"
                   f"<description>{_xml_esc(it['content_text'])}</description>"
                   + (f"<pubDate>{_rfc822(it.get('date_published')) or pub_date}</pubDate>" if (pub_date or it.get("date_published")) else "")
                   + "</item>")
    rss.append("</channel></rss>")
    (out_dir / "feed.xml").write_text("\n".join(rss) + "\n", encoding="utf-8")

    (out_dir / "404.html").write_text(
        "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"UTF-8\">"
        "<title>404 · 电影资讯日报</title></head><body>"
        "<h1>404 页面不存在</h1>"
        f"<p>返回<a href=\"{SITE_BASE}/\">今日日报</a>或<a href=\"{SITE_BASE}/archive/\">往期归档</a>；"
        f"机器可读入口见 <a href=\"{SITE_BASE}/llms.txt\">llms.txt</a>。</p>"
        "</body></html>\n",
        encoding="utf-8",
    )




def _rfc822(iso_val) -> str:
    from email.utils import format_datetime
    from datetime import datetime
    try:
        return format_datetime(datetime.fromisoformat(str(iso_val)))
    except Exception:
        return ""


def _api_edition(payload: dict) -> dict:
    date_str = payload.get("date", "")
    items = []
    for i, c in enumerate(payload.get("clusters") or []):
        sources = c.get("sources") or []
        pub_times = sorted(str(x.get("published_at")) for x in sources if x.get("published_at"))
        items.append({
            "id": c.get("cluster_id") or f"{date_str}-{i + 1}",
            "title_zh": c.get("title_zh") or "",
            "title_orig": c.get("title_orig") or "",
            "summary_zh": c.get("summary_zh") or "",
            "key_points": c.get("key_points") or [],
            "category": c.get("category") or "",
            "importance": c.get("importance") or "",
            "published_at": pub_times[0] if pub_times else None,
            "movie_entities": c.get("movie_entities") or [],
            "sources": [
                {"name": x.get("source_name") or "", "title": x.get("orig_title") or "",
                 "url": x.get("url") or "", "published_at": x.get("published_at")}
                for x in sources
            ],
        })
    return {
        "version": "1",
        "date": date_str,
        "generated_at": payload.get("generated_at", ""),
        "edition_url": f"{SITE_BASE}/archive/{date_str}.html",
        "curated_count": len(items),
        "items": items,
        "box_overview": payload.get("box_overview") or {},
        "maoyan_top": payload.get("maoyan_top") or [],
        "douban_showing": payload.get("douban_showing") or [],
        "douban_weekly": payload.get("douban_weekly") or [],
        "degraded_sources": payload.get("degraded_sources") or [],
        "stats": payload.get("stats") or {},
    }


def _write_api_files(out_dir: Path, payload: dict, entries) -> None:
    """Versioned static JSON API under /api/v1/ (no auth, cache-friendly)."""
    api_dir = out_dir / "api" / "v1"
    date_dir = api_dir / "date"
    date_dir.mkdir(parents=True, exist_ok=True)
    archive_dir = out_dir / "archive"
    edition = _api_edition(payload)
    text = json.dumps(edition, ensure_ascii=False, indent=2)
    (api_dir / "latest.json").write_text(text, encoding="utf-8")
    if edition["date"]:
        (date_dir / f"{edition['date']}.json").write_text(text, encoding="utf-8")
        # Persist a copy inside archive/ (restored from site branch each run)
        # so past editions' API files survive fresh CI runners.
        archive_dir.mkdir(parents=True, exist_ok=True)
        (archive_dir / f"{edition['date']}.json").write_text(text, encoding="utf-8")
    # Rebuild date API files from persisted archive JSON copies.
    known_dates = set()
    for jf in sorted(archive_dir.glob("*.json")):
        try:
            data = json.loads(jf.read_text(encoding="utf-8"))
        except Exception:
            continue
        d = data.get("date") or jf.stem
        known_dates.add(d)
        target = date_dir / f"{d}.json"
        if not target.exists():
            target.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    editions = []
    for d, _fname in entries:
        editions.append({
            "date": d,
            "url": f"{SITE_BASE}/archive/{d}.html",
            "api_url": f"{SITE_BASE}/api/v1/date/{d}.json" if d in known_dates else None,
        })
    (api_dir / "archive.json").write_text(json.dumps({
        "version": "1",
        "latest_date": edition["date"],
        "generated_at": edition["generated_at"],
        "editions": editions,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    (api_dir / "openapi.json").write_text(json.dumps({
        "openapi": "3.1.0",
        "info": {"title": "电影资讯日报 API", "version": "1",
                 "description": "只读静态 JSON，无需鉴权；每日更新一次，建议缓存。摘要为 AI 生成，原文版权归来源媒体。"},
        "servers": [{"url": SITE_BASE}],
        "paths": {
            "/api/v1/latest.json": {"get": {"summary": "最新一期日报（精选/票房/榜单）",
                "responses": {"200": {"description": "Edition object"}}}},
            "/api/v1/archive.json": {"get": {"summary": "往期索引",
                "responses": {"200": {"description": "Edition list"}}}},
            "/api/v1/date/{date}.json": {"get": {"summary": "指定日期一期（YYYY-MM-DD）",
                "parameters": [{"name": "date", "in": "path", "required": True,
                                "schema": {"type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$"}}],
                "responses": {"200": {"description": "Edition object"},
                              "404": {"description": "该日期无日报（返回 404.html）"}}}},
            "/feed.json": {"get": {"summary": "JSON Feed 1.1 精选条目",
                "responses": {"200": {"description": "JSON Feed"}}}},
        },
    }, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate static HTML site for Cloudflare Pages")
    parser.add_argument("--data-dir", default=str(ROOT_DIR / ".movie-news-aggregator"))
    parser.add_argument("--out-dir", default=str(ROOT_DIR / "dist"))
    parser.add_argument("--skip-fetch", action="store_true", help="Only render from existing local database")
    args = parser.parse_args()

    data_dir = Path(args.data_dir).resolve()
    out_dir = Path(args.out_dir).resolve()
    archive_dir = out_dir / "archive"
    archive_dir.mkdir(parents=True, exist_ok=True)

    has_llm = bool(os.environ.get("MOVIE_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY"))

    if not args.skip_fetch:
        if has_llm:
            print("[build_site] Running auto-run with LLM curation...")
            try:
                res = _run_cli(data_dir, ["auto-run", "--no-jitter", "--limit-pending", "35"])
                print(json.dumps({k: v for k, v in res.items() if k != "fetch"}, ensure_ascii=False))
            except RuntimeError as e:
                # Never let an LLM outage block the daily publish: fall back to
                # fetch-only so box office/charts still update on schedule.
                print(f"[build_site] LLM curation failed ({e}); falling back to fetch-only.", file=sys.stderr)
                res = _run_cli(data_dir, ["fetch", "--no-jitter", "--limit-pending", "35"])
                print(f"[build_site] Fetched {res.get('fetched_total', 0)} items, degraded: {len(res.get('degraded_sources', []))}")
        else:
            print("[build_site] MOVIE_LLM_API_KEY not set; running fetch only (box office & charts will still update).")
            res = _run_cli(data_dir, ["fetch", "--no-jitter", "--limit-pending", "35"])
            print(f"[build_site] Fetched {res.get('fetched_total', 0)} items, degraded: {len(res.get('degraded_sources', []))}")

    dig = _run_cli(data_dir, ["digest", "--format", "site"])
    html_path = Path(dig["html_path"])
    date_str = dig["date"]

    html_text = _inject_archive_link(html_path.read_text(encoding="utf-8"))
    (out_dir / "index.html").write_text(html_text, encoding="utf-8")
    (archive_dir / f"{date_str}.html").write_text(html_text, encoding="utf-8")

    # Also copy any previous HTML reports from data_dir/reports if present
    reports_dir = data_dir / "reports"
    if reports_dir.exists():
        for p in sorted(reports_dir.glob("movie-digest-*.html")):
            d = p.stem.replace("movie-digest-", "")
            target = archive_dir / f"{d}.html"
            if not target.exists():
                shutil.copy2(p, target)

    entries: List[Tuple[str, str]] = []
    for p in sorted(archive_dir.glob("*.html"), reverse=True):
        if p.name == "index.html":
            continue
        entries.append((p.stem, p.name))

    (archive_dir / "index.html").write_text(_render_archive_index(entries[:60]), encoding="utf-8")

    payload = {}
    json_path = dig.get("json_path")
    if json_path and Path(json_path).exists():
        payload = json.loads(Path(json_path).read_text(encoding="utf-8"))
    payload.setdefault("date", date_str)
    _write_machine_files(out_dir, payload, entries)
    _write_api_files(out_dir, payload, entries)
    print(f"[build_site] Built {out_dir / 'index.html'} (date={date_str}, archives={len(entries)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
