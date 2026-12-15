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

    dig = _run_cli(data_dir, ["digest", "--format", "html"])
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
    print(f"[build_site] Built {out_dir / 'index.html'} (date={date_str}, archives={len(entries)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
