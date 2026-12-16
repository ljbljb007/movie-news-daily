"""Markdown & self-contained cinema-editorial HTML digest renderers (pure stdlib)."""

from __future__ import annotations

import html
import json
from typing import Any, Dict, List

CATEGORY_LABELS = {
    "industry": "行业/片厂",
    "boxoffice": "票房/市场",
    "release": "定档/预告",
    "awards": "电影节/奖项",
    "review": "深度影评",
    "signal": "异动信号",
    "news": "资讯快报",
    "hot": "热议焦点",
}

IMP_BADGES = {
    "S": "🔴 重磅头条",
    "A": "🟠 重点关注",
    "B": "🟡 行业资讯",
    "C": "🟢 新片/定档",
    "D": "🔵 影评/幕后",
}


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


def _format_sources_md(sources: List[Dict[str, Any]]) -> str:
    if not sources:
        return ""
    links = []
    for s in sources[:5]:
        name = s.get("source_name") or "来源"
        url = s.get("url") or ""
        if url:
            links.append(f"[{name}]({url})")
        else:
            links.append(name)
    extra = f" 等共 {len(sources)} 篇报道" if len(sources) > 5 else ""
    badge = f"（已合并 {len(sources)} 个信息源）" if len(sources) > 1 else ""
    return f"来源：{' · '.join(links)}{extra} {badge}".strip()


def _render_cluster_md(c: Dict[str, Any], idx: int) -> str:
    lines: List[str] = []
    cat_label = CATEGORY_LABELS.get(c.get("category", "news"), c.get("category", "资讯"))
    imp = c.get("importance", "B")
    prefix = "🔥 " if imp == "S" else ""
    orig = (c.get("title_orig") or "").strip()
    orig_part = f"\n  *原标题：{orig}*" if orig and orig != c.get("title_zh") else ""
    lines.append(f"### {idx}. {prefix}[{cat_label}] {c.get('title_zh', '')}{orig_part}")
    if c.get("summary_zh"):
        lines.append(f"**一句话摘要**：{c['summary_zh']}")
    for kp in c.get("key_points") or []:
        lines.append(f"- {kp}")
    timeline = c.get("timeline") or []
    if len(timeline) > 1:
        tl_str = " → ".join(f"{t.get('time', '')} {t.get('note', '')}" for t in timeline[-3:])
        lines.append(f"- **事件演进**：{tl_str}")
    src_line = _format_sources_md(c.get("sources") or [])
    if src_line:
        lines.append(f"> {src_line}")
    return "\n".join(lines)


def render_markdown_digest(payload: Dict[str, Any]) -> str:
    date_str = payload.get("date", "")
    gen_at = payload.get("generated_at", "")
    clusters: List[Dict[str, Any]] = payload.get("clusters") or []
    box_overview: Dict[str, Any] = payload.get("box_overview") or {}
    maoyan_top: List[Dict[str, Any]] = payload.get("maoyan_top") or []
    douban_showing: List[Dict[str, Any]] = payload.get("douban_showing") or []
    douban_weekly: List[Dict[str, Any]] = payload.get("douban_weekly") or []
    degraded: List[Dict[str, Any]] = payload.get("degraded_sources") or []
    stats: Dict[str, Any] = payload.get("stats") or {}

    total_merged = sum(max(1, int(c.get("source_count") or 1)) for c in clusters)
    lines: List[str] = [
        f"# 🎬 电影资讯日报 · {date_str}",
        f"> 生成时间：`{gen_at}` | 今日已筛选收录 **{len(clusters)}** 条核心事件（合并自 **{total_merged}** 条多源报道，今日累计采集 {stats.get('raw_total', 0)} 条原始条目）",
        "",
    ]

    # Section 1: Headlines (S and top A)
    headlines = [c for c in clusters if c.get("importance") in ("S", "A")]
    industry = [c for c in clusters if c.get("importance") == "B" or (c.get("importance") not in ("S", "A", "C", "D"))]
    releases = [c for c in clusters if c.get("importance") == "C"]
    reviews = [c for c in clusters if c.get("importance") == "D"]

    if headlines:
        lines.append("## 🔥 今日头版与重点事件")
        lines.append("")
        for i, c in enumerate(headlines, start=1):
            lines.append(_render_cluster_md(c, i))
            lines.append("")

    # Section 2: Box office & Douban snapshot
    if maoyan_top or douban_showing or douban_weekly:
        lines.append("## 📊 实时票房与豆瓣口碑速览")
        lines.append("")
        if box_overview.get("nation_box"):
            lines.append(
                f"**今日全国实时大盘**：`{box_overview.get('nation_box')}` | "
                f"总场次：`{box_overview.get('show_count_desc', '-')}` | "
                f"总人次：`{box_overview.get('view_count_desc', '-')}`"
            )
            lines.append("")
        if maoyan_top:
            lines.append("| 排名 | 片名 | 今日票房 | 累计票房 | 票房占比 | 排片占比 | 上映天数 |")
            lines.append("|---:|---|---:|---:|---:|---:|---|")
            for m in maoyan_top[:8]:
                ex = m.get("extra") or {}
                lines.append(
                    f"| {m.get('rank', '-')} | 《{m.get('title', '')}》 | {ex.get('today_box') or '-'} | "
                    f"{m.get('box_total_desc') or '-'} | {m.get('box_rate') or '-'} | {m.get('show_rate') or '-'} | {ex.get('release_info') or '-'} |"
                )
            lines.append("")
        if douban_weekly:
            top_w = " · ".join(
                f"《{d['title']}》({d['rating']:.1f})" if d.get("rating") else f"《{d['title']}》"
                for d in douban_weekly[:6]
            )
            lines.append(f"**豆瓣一周口碑榜**：{top_w}")
        if douban_showing:
            top_s = " · ".join(
                f"《{d['title']}》({d['rating']:.1f})" if d.get("rating") else f"《{d['title']}》(暂无评分)"
                for d in douban_showing[:6]
            )
            lines.append(f"**豆瓣热映焦点**：{top_s}")
        lines.append("")

    if industry:
        lines.append("## 🎬 行业动态与市场快讯")
        lines.append("")
        for i, c in enumerate(industry, start=1):
            lines.append(_render_cluster_md(c, i))
            lines.append("")

    if releases:
        lines.append("## 📅 新片定档、预告与片单动向")
        lines.append("")
        for i, c in enumerate(releases, start=1):
            lines.append(_render_cluster_md(c, i))
            lines.append("")

    if reviews:
        lines.append("## 📝 深度影评与幕后值得读")
        lines.append("")
        for i, c in enumerate(reviews, start=1):
            lines.append(_render_cluster_md(c, i))
            lines.append("")

    if not clusters:
        lines.append("> 今日暂未保存筛选后的精编事件，可先运行 `fetch` 与 AI 筛选流程后再生成日报。")
        lines.append("")

    lines.append("---")
    if degraded:
        deg_txt = "；".join(f"{d.get('source_name') or d.get('source_id')}（{d.get('error', '异常')}）" for d in degraded)
        lines.append(f"⚠️ **数据源状态提示**：本轮存在降级或冷却中的信息源：{deg_txt}，其余信息源均正常采集。")
    else:
        lines.append("✅ **数据源状态**：全部已启用信息源（豆瓣 Rexxar 移动端接口、猫眼、国际电影 RSS、中文媒体与热榜）采集正常。")

    return "\n".join(lines).strip() + "\n"


def render_html_digest(payload: Dict[str, Any]) -> str:
    """Self-contained interactive HTML cinema newspaper (zero external dependencies)."""
    date_str = payload.get("date", "")
    gen_at = payload.get("generated_at", "")
    clusters: List[Dict[str, Any]] = payload.get("clusters") or []
    box_overview: Dict[str, Any] = payload.get("box_overview") or {}
    maoyan_top: List[Dict[str, Any]] = payload.get("maoyan_top") or []
    douban_weekly: List[Dict[str, Any]] = payload.get("douban_weekly") or []
    douban_showing: List[Dict[str, Any]] = payload.get("douban_showing") or []
    degraded: List[Dict[str, Any]] = payload.get("degraded_sources") or []
    stats: Dict[str, Any] = payload.get("stats") or {}

    total_merged = sum(max(1, int(c.get("source_count") or 1)) for c in clusters)
    max_wan = max([float(m.get("box_today_wan") or 0) for m in maoyan_top[:8]] + [1.0])

    cards_html: List[str] = []
    for c in clusters:
        imp = c.get("importance", "B")
        cat = c.get("category", "news")
        cat_label = CATEGORY_LABELS.get(cat, cat)
        imp_label = IMP_BADGES.get(imp, imp)
        src_count = max(1, int(c.get("source_count") or 1))
        orig_html = f'<div class="orig-title">{_esc(c.get("title_orig"))}</div>' if c.get("title_orig") else ""
        pts_html = "".join(f"<li>{_esc(kp)}</li>" for kp in (c.get("key_points") or []))

        tl = c.get("timeline") or []
        tl_html = ""
        if len(tl) > 1:
            tl_items = "".join(f'<span><b>{_esc(t.get("time"))}</b> {_esc(t.get("note"))}</span>' for t in tl[-3:])
            tl_html = f'<div class="timeline">事件更新：{tl_items}</div>'

        srcs = c.get("sources") or []
        src_links = "".join(
            f'<li><span class="src-tag">{_esc(s.get("source_name"))}</span> '
            f'<a href="{_esc(s.get("url"))}" target="_blank" rel="noopener noreferrer">{_esc(s.get("orig_title") or s.get("url"))}</a>'
            + (f' <time datetime="{_esc(s.get("published_at"))}">{_esc(str(s.get("published_at"))[:16].replace("T", " "))}</time>' if s.get("published_at") else "")
            + "</li>"
            for s in srcs
        )
        pub_times = sorted(str(x.get("published_at")) for x in srcs if x.get("published_at"))
        time_badge = (
            f'<span class="badge time"><time datetime="{_esc(pub_times[0])}">{_esc(pub_times[0][:16].replace("T", " "))}</time></span>'
            if pub_times else ""
        )
        merge_badge = f'<span class="badge merge">合并 {src_count} 源</span>' if src_count > 1 else ""
        search_blob = _esc(f"{c.get('title_zh','')} {c.get('title_orig','')} {c.get('summary_zh','')} {' '.join(c.get('movie_entities') or [])}".lower())

        cards_html.append(
            f"""
            <article class="story-card imp-{_esc(imp)}" data-cat="{_esc(cat)}" data-imp="{_esc(imp)}" data-search="{search_blob}">
              <div class="card-meta">
                <span class="badge imp">{_esc(imp_label)}</span>
                <span class="badge cat">{_esc(cat_label)}</span>
                {merge_badge}
                {time_badge}
              </div>
              <h3 class="card-title">{_esc(c.get('title_zh'))}</h3>
              {orig_html}
              <p class="card-summary">{_esc(c.get('summary_zh'))}</p>
              <ul class="card-points">{pts_html}</ul>
              {tl_html}
              <details class="sources-drawer">
                <summary>查看原文出处（{len(srcs)} 篇）</summary>
                <ul>{src_links}</ul>
              </details>
            </article>
            """
        )

    bo_rows = []
    for m in maoyan_top[:8]:
        ex = m.get("extra") or {}
        pct = min(100, int((float(m.get("box_today_wan") or 0) / max_wan) * 100))
        bo_rows.append(
            f"""
            <div class="bo-row">
              <div class="bo-head">
                <span class="bo-rank">#{int(m.get('rank') or 0)}</span>
                <span class="bo-name">《{_esc(m.get('title'))}》</span>
                <span class="bo-val">{_esc(ex.get('today_box') or '-')} <small>累计 {_esc(m.get('box_total_desc') or '-')}</small></span>
              </div>
              <div class="bo-bar-bg"><div class="bo-bar-fill" style="width:{pct}%"></div></div>
              <div class="bo-sub">票房占比 {_esc(m.get('box_rate') or '-')} · 排片 {_esc(m.get('show_rate') or '-')} · {_esc(ex.get('release_info') or '')}</div>
            </div>
            """
        )

    db_chips = []
    for d in (douban_weekly[:6] or douban_showing[:6]):
        r = float(d.get("rating") or 0)
        score = f"{r:.1f}" if r > 0 else "待开分"
        db_chips.append(
            f'<div class="db-chip"><span class="db-title">《{_esc(d.get("title"))}》</span><span class="db-score">★ {score}</span></div>'
        )

    degraded_banner = ""
    if degraded:
        deg_txt = "；".join(f"{d.get('source_name') or d.get('source_id')} ({d.get('error', '')})" for d in degraded)
        degraded_banner = f'<div class="notice warn">⚠️ 部分信息源降级或冷却中：{_esc(deg_txt)}</div>'
    else:
        degraded_banner = '<div class="notice ok">✅ 豆瓣 Rexxar 移动端接口、猫眼实时票房、国际电影 RSS 与中文热榜本轮均运行正常。</div>'

    site_base = "https://movie.297281.xyz"
    page_url = f"{site_base}/archive/{date_str}.html"
    meta_desc = (
        f"{date_str} 电影资讯日报：AI 精编 {len(clusters)} 条电影行业精选事件，"
        "含猫眼实时票房大盘、豆瓣口碑榜与多源合并报道出处。"
    )
    json_ld = {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": f"电影资讯日报 · {date_str}",
        "url": page_url,
        "datePublished": gen_at,
        "numberOfItems": len(clusters),
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": i + 1,
                "name": c.get("title_zh") or "",
                "url": ((c.get("sources") or [{}])[0].get("url") or page_url),
            }
            for i, c in enumerate(clusters)
        ],
    }
    json_ld_text = json.dumps(json_ld, ensure_ascii=False).replace("</", "<\\/")
    footer_html = (
        '<footer style="margin:28px 0 8px;text-align:center;font-size:13px;opacity:.75">'
        f'<a href="{site_base}/archive/">往期归档</a> · '
        f'<a href="{site_base}/feed.xml">RSS</a> · '
        f'<a href="{site_base}/feed.json">JSON Feed</a> · '
        f'<a href="{site_base}/llms.txt">llms.txt</a> · '
        f'<a href="{site_base}/sitemap.xml">Sitemap</a>'
        '<div style="margin-top:6px">摘要由 AI 精编生成，原文版权归各来源媒体所有，引用请注明期号与出处。</div>'
        "</footer>"
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>电影资讯日报 · {_esc(date_str)}</title>
<meta name="description" content="{_esc(meta_desc)}">
<link rel="canonical" href="{_esc(page_url)}">
<meta property="og:type" content="website">
<meta property="og:title" content="电影资讯日报 · {_esc(date_str)}">
<meta property="og:description" content="{_esc(meta_desc)}">
<meta property="og:url" content="{_esc(page_url)}">
<link rel="alternate" type="application/rss+xml" title="电影资讯日报 RSS" href="{site_base}/feed.xml">
<link rel="alternate" type="application/feed+json" title="电影资讯日报 JSON Feed" href="{site_base}/feed.json">
<script type="application/ld+json">{json_ld_text}</script>
<script>
(function() {{
  var mode = 'auto';
  try {{ mode = localStorage.getItem('movie-theme-mode') || 'auto'; }} catch (e) {{}}
  if (['light', 'dark', 'auto'].indexOf(mode) < 0) mode = 'auto';
  var hour = new Date().getHours();
  var theme = mode === 'auto' ? ((hour >= 7 && hour < 19) ? 'light' : 'dark') : mode;
  document.documentElement.dataset.themeMode = mode;
  document.documentElement.dataset.theme = theme;
}})();
</script>
<style>
  :root, :root[data-theme="dark"] {{
    --bg: #0c0d11;
    --surface: #151821;
    --surface-2: #1c202c;
    --border: rgba(255,255,255,0.08);
    --gold: #e5b95c;
    --gold-dim: rgba(229,185,92,0.16);
    --text: #eef0f6;
    --muted: #9aa3b5;
    --red: #ff6b6b;
    --orange: #ffa94d;
    --green: #51cf66;
    --blue: #74c0fc;
    --hero-bg: linear-gradient(135deg, rgba(229,185,92,0.12), rgba(21,24,33,0.95));
    --summary: #dbe1ee;
    --link: #a5d8ff;
    --notice-ok: #b2f2bb;
    --notice-warn: #ffd8a8;
    --bar-bg: rgba(255,255,255,0.07);
    color-scheme: dark;
  }}
  :root[data-theme="light"] {{
    --bg: #f6f3ec;
    --surface: #ffffff;
    --surface-2: #f0ead9;
    --border: rgba(60,50,20,0.14);
    --gold: #96690f;
    --gold-dim: rgba(150,105,15,0.12);
    --text: #1d2129;
    --muted: #5c6470;
    --red: #d64545;
    --orange: #d96f0e;
    --green: #2f9e44;
    --blue: #1971c2;
    --hero-bg: linear-gradient(135deg, rgba(229,185,92,0.28), rgba(255,255,255,0.96));
    --summary: #333a45;
    --link: #1864ab;
    --notice-ok: #1e6b34;
    --notice-warn: #8a4d08;
    --bar-bg: rgba(60,50,20,0.10);
    color-scheme: light;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: radial-gradient(circle at top right, rgba(229,185,92,0.08), transparent 40%), var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Noto Sans SC", "Segoe UI", sans-serif;
    line-height: 1.6;
  }}
  .wrap {{ max-width: 1120px; margin: 0 auto; padding: 24px 18px 60px; }}
  header.hero {{
    border: 1px solid var(--border);
    background: var(--hero-bg);
    border-radius: 16px;
    padding: 24px 26px;
    margin-bottom: 20px;
  }}
  .hero-kicker {{ color: var(--gold); font-size: 12px; letter-spacing: 2px; text-transform: uppercase; font-weight: 700; }}
  .hero h1 {{ margin: 6px 0 8px; font-size: 28px; font-weight: 800; }}
  .hero-stats {{ display: flex; flex-wrap: wrap; gap: 14px; color: var(--muted); font-size: 13px; }}
  .hero-stats b {{ color: var(--text); }}
  .notice {{ padding: 10px 14px; border-radius: 10px; font-size: 13px; margin-bottom: 18px; border: 1px solid var(--border); }}
  .notice.ok {{ background: rgba(81,207,102,0.10); color: var(--notice-ok); }}
  .notice.warn {{ background: rgba(255,169,77,0.12); color: var(--notice-warn); }}
  .grid-top {{ display: grid; grid-template-columns: 1.2fr 0.8fr; gap: 16px; margin-bottom: 22px; }}
  @media (max-width: 820px) {{ .grid-top {{ grid-template-columns: 1fr; }} }}
  .panel {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 18px;
  }}
  .panel h2 {{ margin: 0 0 12px; font-size: 16px; color: var(--gold); display: flex; justify-content: space-between; align-items: center; }}
  .panel h2 small {{ color: var(--muted); font-weight: 400; font-size: 12px; }}
  .bo-row {{ margin-bottom: 10px; }}
  .bo-head {{ display: flex; align-items: baseline; gap: 8px; font-size: 13px; }}
  .bo-rank {{ color: var(--gold); font-weight: 700; min-width: 24px; }}
  .bo-name {{ font-weight: 600; flex: 1; }}
  .bo-val {{ font-weight: 700; color: var(--text); }}
  .bo-val small {{ color: var(--muted); font-weight: 400; margin-left: 6px; }}
  .bo-bar-bg {{ height: 6px; background: var(--bar-bg); border-radius: 99px; margin: 4px 0; overflow: hidden; }}
  .bo-bar-fill {{ height: 100%; background: linear-gradient(90deg, var(--gold), #f59f00); border-radius: 99px; }}
  .bo-sub {{ font-size: 11px; color: var(--muted); }}
  .db-list {{ display: grid; gap: 8px; }}
  .db-chip {{
    display: flex; justify-content: space-between; align-items: center;
    background: var(--surface-2); padding: 9px 12px; border-radius: 9px; font-size: 13px;
  }}
  .db-score {{ color: var(--gold); font-weight: 700; }}
  .toolbar {{
    display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between;
    margin-bottom: 16px;
  }}
  .filters {{ display: flex; flex-wrap: wrap; gap: 8px; }}
  .filter-btn {{
    background: var(--surface); color: var(--muted); border: 1px solid var(--border);
    padding: 6px 12px; border-radius: 99px; cursor: pointer; font-size: 12px; transition: .15s;
  }}
  .filter-btn.active, .filter-btn:hover {{ background: var(--gold-dim); color: var(--gold); border-color: rgba(229,185,92,0.45); }}
  .search-box {{
    background: var(--surface); border: 1px solid var(--border); color: var(--text);
    padding: 7px 12px; border-radius: 9px; font-size: 13px; min-width: 220px;
  }}
  .stories {{ display: grid; gap: 14px; }}
  .story-card {{
    background: var(--surface); border: 1px solid var(--border); border-left: 4px solid var(--gold);
    border-radius: 12px; padding: 18px 20px;
  }}
  .story-card.imp-S {{ border-left-color: var(--red); background: linear-gradient(135deg, rgba(255,107,107,0.06), var(--surface)); }}
  .story-card.imp-A {{ border-left-color: var(--orange); }}
  .story-card.imp-C {{ border-left-color: var(--green); }}
  .story-card.imp-D {{ border-left-color: var(--blue); }}
  .card-meta {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 8px; }}
  .badge {{ font-size: 11px; padding: 2px 8px; border-radius: 6px; background: var(--surface-2); color: var(--muted); }}
  .badge.imp {{ color: var(--text); font-weight: 600; }}
  .badge.merge {{ background: var(--gold-dim); color: var(--gold); }}
  .card-title {{ margin: 0 0 4px; font-size: 18px; line-height: 1.4; }}
  .orig-title {{ font-size: 12px; color: var(--muted); font-style: italic; margin-bottom: 8px; }}
  .card-summary {{ margin: 6px 0 10px; font-size: 14px; color: var(--summary); }}
  .card-points {{ margin: 0 0 10px; padding-left: 18px; font-size: 13px; color: var(--muted); }}
  .card-points li {{ margin-bottom: 4px; }}
  .timeline {{ font-size: 12px; color: var(--gold); margin-bottom: 8px; }}
  .timeline span {{ margin-right: 10px; }}
  .sources-drawer summary {{ cursor: pointer; font-size: 12px; color: var(--gold); user-select: none; }}
  .sources-drawer ul {{ margin: 8px 0 0; padding-left: 16px; font-size: 12px; color: var(--muted); }}
  .sources-drawer a {{ color: var(--link); text-decoration: none; }}
  .sources-drawer a:hover {{ text-decoration: underline; }}
  .src-tag {{ color: var(--text); font-weight: 600; margin-right: 4px; }}
  .hidden {{ display: none !important; }}
  .hero-top {{ display: flex; flex-wrap: wrap; gap: 12px; align-items: center; justify-content: space-between; }}
  .theme-switch {{ display: inline-flex; gap: 2px; padding: 3px; border: 1px solid var(--border); border-radius: 99px; background: var(--surface); }}
  .theme-btn {{ border: 0; background: transparent; color: var(--muted); padding: 5px 12px; border-radius: 99px; cursor: pointer; font-size: 12px; transition: .15s; }}
  .theme-btn:hover {{ color: var(--text); }}
  .theme-btn.active {{ background: var(--gold-dim); color: var(--gold); font-weight: 700; }}
  body, .panel, .story-card, header.hero {{ transition: background-color .25s, color .25s, border-color .25s; }}
</style>
</head>
<body>
<div class="wrap">
  <header class="hero">
    <div class="hero-top">
      <div class="hero-kicker">Movie News Daily · AI Curated Edition</div>
      <div class="theme-switch" role="group" aria-label="主题模式">
        <button class="theme-btn" type="button" data-theme-mode="light" aria-pressed="false">☀ 日间</button>
        <button class="theme-btn" type="button" data-theme-mode="dark" aria-pressed="false">☾ 夜间</button>
        <button class="theme-btn" type="button" data-theme-mode="auto" aria-pressed="false" title="07:00-19:00 日间，其余时间夜间">◐ 自动</button>
      </div>
    </div>
    <h1>🎬 电影资讯日报 · {_esc(date_str)}</h1>
    <div class="hero-stats">
      <span>生成时间：<b>{_esc(gen_at)}</b></span>
      <span>精选事件：<b>{len(clusters)}</b> 条</span>
      <span>合并多源报道：<b>{total_merged}</b> 篇</span>
      <span>今日累计扫描：<b>{int(stats.get('raw_total') or 0)}</b> 条</span>
    </div>
  </header>

  {degraded_banner}

  <section class="grid-top">
    <div class="panel">
      <h2>📊 猫眼实时票房大盘 <small>大盘 {_esc(box_overview.get('nation_box') or '暂无')} · 场次 {_esc(box_overview.get('show_count_desc') or '-')}</small></h2>
      {''.join(bo_rows) if bo_rows else '<div class="bo-sub">暂无票房快照数据</div>'}
    </div>
    <div class="panel">
      <h2>⭐ 豆瓣口碑焦点 <small>m.douban.com 移动端接口直采</small></h2>
      <div class="db-list">
        {''.join(db_chips) if db_chips else '<div class="bo-sub">暂无豆瓣榜单快照</div>'}
      </div>
    </div>
  </section>

  <div class="toolbar">
    <div class="filters">
      <button class="filter-btn active" data-filter="all">全部 ({len(clusters)})</button>
      <button class="filter-btn" data-filter="industry">行业/片厂</button>
      <button class="filter-btn" data-filter="boxoffice">票房/市场</button>
      <button class="filter-btn" data-filter="release">定档/预告</button>
      <button class="filter-btn" data-filter="awards">电影节/奖项</button>
      <button class="filter-btn" data-filter="review">深度影评</button>
      <button class="filter-btn" data-filter="signal">异动信号</button>
    </div>
    <input class="search-box" id="searchInput" type="search" placeholder="搜索片名、导演、事件关键词..." />
  </div>

  <main class="stories" id="storiesList">
    {''.join(cards_html) if cards_html else '<div class="panel">今日暂未保存精编事件，请先运行抓取与 AI 筛选流程。</div>'}
  </main>
  {footer_html}
</div>
<script>
(function() {{
  const themeBtns = document.querySelectorAll('.theme-btn');
  function resolveTheme(mode) {{
    if (mode !== 'auto') return mode;
    const hour = new Date().getHours();
    return (hour >= 7 && hour < 19) ? 'light' : 'dark';
  }}
  function applyTheme(mode) {{
    document.documentElement.dataset.themeMode = mode;
    document.documentElement.dataset.theme = resolveTheme(mode);
    themeBtns.forEach(b => {{
      const on = b.dataset.themeMode === mode;
      b.classList.toggle('active', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
    }});
  }}
  let themeMode = document.documentElement.dataset.themeMode || 'auto';
  applyTheme(themeMode);
  themeBtns.forEach(b => {{
    b.addEventListener('click', () => {{
      themeMode = b.dataset.themeMode;
      try {{ localStorage.setItem('movie-theme-mode', themeMode); }} catch (e) {{}}
      applyTheme(themeMode);
    }});
  }});
  setInterval(() => {{ if (themeMode === 'auto') applyTheme('auto'); }}, 60000);

  const btns = document.querySelectorAll('.filter-btn');
  const cards = document.querySelectorAll('.story-card');
  const search = document.getElementById('searchInput');
  let activeCat = 'all';

  function applyFilter() {{
    const q = (search.value || '').trim().toLowerCase();
    cards.forEach(c => {{
      const catOk = activeCat === 'all' || c.dataset.cat === activeCat;
      const qOk = !q || (c.dataset.search || '').includes(q);
      c.classList.toggle('hidden', !(catOk && qOk));
    }});
  }}

  btns.forEach(b => {{
    b.addEventListener('click', () => {{
      btns.forEach(x => x.classList.remove('active'));
      b.classList.add('active');
      activeCat = b.dataset.filter;
      applyFilter();
    }});
  }});
  search.addEventListener('input', applyFilter);
}})();
</script>
</body>
</html>
"""
