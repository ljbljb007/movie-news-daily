"""SQLite persistence layer for Movie News Aggregator (pure stdlib)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

TZ_UTC8 = timezone(timedelta(hours=8))
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "resources" / "sources.default.json"


def now_utc8() -> datetime:
    return datetime.now(TZ_UTC8)


def now_iso() -> str:
    return now_utc8().isoformat(timespec="seconds")


def today_str() -> str:
    return now_utc8().strftime("%Y-%m-%d")


def normalize_url(url: str) -> str:
    if not url:
        return ""
    parsed = urllib.parse.urlsplit(url.strip())
    if not parsed.scheme:
        return url.strip()
    query_items = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in ("fbclid", "gclid", "from", "fr", "spm")
    ]
    clean_query = urllib.parse.urlencode(sorted(query_items))
    path = parsed.path.rstrip("/") or "/"
    return urllib.parse.urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), path, clean_query, ""))


def make_item_id(url: str, fallback_key: str = "") -> str:
    basis = normalize_url(url) or fallback_key
    return hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]


class Storage:
    """Thread-safe / CLI-invocation SQLite store under data_dir."""

    def __init__(self, data_dir: Path | str) -> None:
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.reports_dir = self.data_dir / "reports"
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "movie_news.db"
        self.conn = sqlite3.connect(str(self.db_path), timeout=15)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA foreign_keys=ON;")
        self._init_schema()

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS raw_items (
                id TEXT PRIMARY KEY,
                source_id TEXT NOT NULL,
                source_name TEXT NOT NULL,
                category TEXT NOT NULL,
                lang TEXT NOT NULL,
                title TEXT NOT NULL,
                url TEXT NOT NULL,
                mobile_url TEXT DEFAULT '',
                desc TEXT DEFAULT '',
                hot_score REAL DEFAULT 0,
                published_at TEXT DEFAULT '',
                fetched_at TEXT NOT NULL,
                fetched_date TEXT NOT NULL,
                cover TEXT DEFAULT '',
                extra_json TEXT DEFAULT '{}',
                signal_score REAL DEFAULT 0,
                pre_cluster_key TEXT DEFAULT '',
                status TEXT DEFAULT 'pending',
                article_text TEXT DEFAULT '',
                article_fetched_at TEXT DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_raw_date_status ON raw_items(fetched_date, status);
            CREATE INDEX IF NOT EXISTS idx_raw_source ON raw_items(source_id);

            CREATE TABLE IF NOT EXISTS movie_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                platform TEXT NOT NULL,
                movie_id TEXT NOT NULL,
                title TEXT NOT NULL,
                snapshot_date TEXT NOT NULL,
                snapshot_ts TEXT NOT NULL,
                rating REAL DEFAULT 0,
                rating_count INTEGER DEFAULT 0,
                box_today_wan REAL DEFAULT 0,
                box_total_wan REAL DEFAULT 0,
                box_total_desc TEXT DEFAULT '',
                box_rate TEXT DEFAULT '',
                show_rate TEXT DEFAULT '',
                rank INTEGER DEFAULT 0,
                chart_type TEXT NOT NULL,
                extra_json TEXT DEFAULT '{}'
            );
            CREATE INDEX IF NOT EXISTS idx_snap_lookup ON movie_snapshots(platform, movie_id, chart_type, id DESC);
            CREATE INDEX IF NOT EXISTS idx_snap_date ON movie_snapshots(snapshot_date, chart_type);

            CREATE TABLE IF NOT EXISTS story_clusters (
                cluster_id TEXT PRIMARY KEY,
                digest_date TEXT NOT NULL,
                category TEXT NOT NULL,
                importance TEXT NOT NULL,
                title_zh TEXT NOT NULL,
                title_orig TEXT DEFAULT '',
                summary_zh TEXT NOT NULL,
                key_points_json TEXT DEFAULT '[]',
                movie_entities_json TEXT DEFAULT '[]',
                timeline_json TEXT DEFAULT '[]',
                source_count INTEGER DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_cluster_date ON story_clusters(digest_date, importance);

            CREATE TABLE IF NOT EXISTS cluster_sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cluster_id TEXT NOT NULL,
                item_id TEXT NOT NULL,
                source_name TEXT NOT NULL,
                orig_title TEXT NOT NULL,
                url TEXT NOT NULL,
                published_at TEXT DEFAULT '',
                UNIQUE(cluster_id, item_id),
                FOREIGN KEY(cluster_id) REFERENCES story_clusters(cluster_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS http_cache (
                cache_key TEXT PRIMARY KEY,
                url TEXT NOT NULL,
                etag TEXT,
                last_modified TEXT,
                body TEXT NOT NULL,
                cached_at TEXT NOT NULL,
                expires_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS source_health (
                source_id TEXT PRIMARY KEY,
                consecutive_failures INTEGER DEFAULT 0,
                cooldown_until REAL DEFAULT 0,
                last_error TEXT DEFAULT '',
                last_success_at TEXT DEFAULT '',
                last_status TEXT DEFAULT 'unknown'
            );

            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                started_at TEXT NOT NULL,
                finished_at TEXT DEFAULT '',
                mode TEXT NOT NULL,
                fetched_total INTEGER DEFAULT 0,
                new_items INTEGER DEFAULT 0,
                anomalies INTEGER DEFAULT 0,
                degraded_json TEXT DEFAULT '[]'
            );

            CREATE TABLE IF NOT EXISTS kv_store (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        self.conn.commit()

    # ---------- Config & KV ----------

    def get_kv(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute("SELECT value_json FROM kv_store WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value_json"])
        except Exception:
            return default

    def set_kv(self, key: str, value: Any) -> None:
        self.conn.execute(
            """
            INSERT INTO kv_store(key, value_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
            """,
            (key, json.dumps(value, ensure_ascii=False), now_iso()),
        )
        self.conn.commit()

    def load_config(self) -> Dict[str, Any]:
        default_cfg = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
        saved = self.get_kv("config")
        if not saved:
            self.set_kv("config", default_cfg)
            return default_cfg
        # Merge any newly added default sources that are absent by id
        existing_ids = {s["id"] for s in saved.get("sources", [])}
        for s in default_cfg.get("sources", []):
            if s["id"] not in existing_ids:
                saved.setdefault("sources", []).append(s)
        for k, v in default_cfg.get("preferences", {}).items():
            saved.setdefault("preferences", {}).setdefault(k, v)
        if "notify" in default_cfg.get("preferences", {}):
            for nk, nv in default_cfg["preferences"]["notify"].items():
                saved["preferences"]["notify"].setdefault(nk, nv)
        return saved

    def save_config(self, cfg: Dict[str, Any]) -> None:
        self.set_kv("config", cfg)

    # ---------- HTTP Cache & Source Health ----------

    def get_http_cache(self, cache_key: str) -> Optional[Dict[str, Any]]:
        row = self.conn.execute(
            "SELECT etag, last_modified, body, expires_at FROM http_cache WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
        if not row:
            return None
        now_ts = datetime.now(timezone.utc).timestamp()
        return {
            "etag": row["etag"],
            "last_modified": row["last_modified"],
            "body": row["body"],
            "fresh": now_ts < float(row["expires_at"]),
        }

    def set_http_cache(self, cache_key: str, url: str, etag: Optional[str], last_modified: Optional[str], body: str, ttl_seconds: int) -> None:
        expires_at = datetime.now(timezone.utc).timestamp() + max(0, ttl_seconds)
        self.conn.execute(
            """
            INSERT INTO http_cache(cache_key, url, etag, last_modified, body, cached_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
              url=excluded.url,
              etag=COALESCE(excluded.etag, http_cache.etag),
              last_modified=COALESCE(excluded.last_modified, http_cache.last_modified),
              body=excluded.body,
              cached_at=excluded.cached_at,
              expires_at=excluded.expires_at
            """,
            (cache_key, url, etag, last_modified, body, now_iso(), expires_at),
        )
        self.conn.commit()

    def touch_http_cache(self, cache_key: str, ttl_seconds: int) -> None:
        expires_at = datetime.now(timezone.utc).timestamp() + max(0, ttl_seconds)
        self.conn.execute("UPDATE http_cache SET expires_at = ? WHERE cache_key = ?", (expires_at, cache_key))
        self.conn.commit()

    def is_source_in_cooldown(self, source_id: str) -> Tuple[bool, str]:
        row = self.conn.execute(
            "SELECT cooldown_until, last_error FROM source_health WHERE source_id = ?",
            (source_id,),
        ).fetchone()
        if not row:
            return False, ""
        now_ts = datetime.now(timezone.utc).timestamp()
        if float(row["cooldown_until"] or 0) > now_ts:
            rem_min = max(1, int((float(row["cooldown_until"]) - now_ts) / 60))
            return True, f"{row['last_error']} (cooldown ~{rem_min}m remaining)"
        return False, ""

    def record_source_success(self, source_id: str) -> None:
        self.conn.execute(
            """
            INSERT INTO source_health(source_id, consecutive_failures, cooldown_until, last_error, last_success_at, last_status)
            VALUES (?, 0, 0, '', ?, 'ok')
            ON CONFLICT(source_id) DO UPDATE SET
              consecutive_failures=0,
              cooldown_until=0,
              last_error='',
              last_success_at=excluded.last_success_at,
              last_status='ok'
            """,
            (source_id, now_iso()),
        )
        self.conn.commit()

    def record_source_failure(self, source_id: str, error_msg: str, is_rate_limit: bool = False) -> None:
        row = self.conn.execute(
            "SELECT consecutive_failures FROM source_health WHERE source_id = ?",
            (source_id,),
        ).fetchone()
        failures = (int(row["consecutive_failures"]) if row else 0) + 1
        cooldown_until = 0.0
        now_ts = datetime.now(timezone.utc).timestamp()
        if is_rate_limit or failures >= 3:
            # 15m -> 30m -> 60m -> 180m
            idx = max(0, failures - (1 if is_rate_limit else 3))
            mins = min(180, 15 * (2 ** idx))
            cooldown_until = now_ts + mins * 60
        self.conn.execute(
            """
            INSERT INTO source_health(source_id, consecutive_failures, cooldown_until, last_error, last_status)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(source_id) DO UPDATE SET
              consecutive_failures=excluded.consecutive_failures,
              cooldown_until=excluded.cooldown_until,
              last_error=excluded.last_error,
              last_status=excluded.last_status
            """,
            (source_id, failures, cooldown_until, error_msg[:300], "rate_limited" if is_rate_limit else "error"),
        )
        self.conn.commit()

    def list_source_health(self) -> List[Dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM source_health ORDER BY source_id").fetchall()
        return [dict(r) for r in rows]

    # ---------- Raw Items ----------

    def upsert_raw_items(self, items: Iterable[Dict[str, Any]]) -> Tuple[int, List[Dict[str, Any]]]:
        """Insert unseen items; return (new_count, new_items_list)."""
        new_items: List[Dict[str, Any]] = []
        ts = now_iso()
        d_str = today_str()
        for item in items:
            item_id = item.get("id") or make_item_id(item.get("url", ""), f"{item.get('source_id')}::{item.get('title')}")
            existing = self.conn.execute("SELECT id FROM raw_items WHERE id = ?", (item_id,)).fetchone()
            if existing:
                # Update hot_score if higher
                if item.get("hot_score", 0) > 0:
                    self.conn.execute(
                        "UPDATE raw_items SET hot_score = MAX(hot_score, ?) WHERE id = ?",
                        (float(item.get("hot_score", 0)), item_id),
                    )
                continue
            record = {
                "id": item_id,
                "source_id": item["source_id"],
                "source_name": item["source_name"],
                "category": item.get("category", "news"),
                "lang": item.get("lang", "zh"),
                "title": item["title"].strip(),
                "url": item.get("url", ""),
                "mobile_url": item.get("mobile_url", ""),
                "desc": (item.get("desc") or "").strip(),
                "hot_score": float(item.get("hot_score") or 0),
                "published_at": item.get("published_at") or "",
                "fetched_at": ts,
                "fetched_date": item.get("fetched_date") or d_str,
                "cover": item.get("cover") or "",
                "extra_json": json.dumps(item.get("extra") or {}, ensure_ascii=False),
                "signal_score": float(item.get("signal_score") or 0),
                "pre_cluster_key": item.get("pre_cluster_key") or "",
                "status": item.get("status") or "pending",
            }
            self.conn.execute(
                """
                INSERT INTO raw_items(
                    id, source_id, source_name, category, lang, title, url, mobile_url,
                    desc, hot_score, published_at, fetched_at, fetched_date, cover,
                    extra_json, signal_score, pre_cluster_key, status
                ) VALUES (
                    :id, :source_id, :source_name, :category, :lang, :title, :url, :mobile_url,
                    :desc, :hot_score, :published_at, :fetched_at, :fetched_date, :cover,
                    :extra_json, :signal_score, :pre_cluster_key, :status
                )
                """,
                record,
            )
            new_items.append(record)
        self.conn.commit()
        return len(new_items), new_items

    def get_raw_items_by_ids(self, item_ids: List[str]) -> List[Dict[str, Any]]:
        if not item_ids:
            return []
        placeholders = ",".join("?" for _ in item_ids)
        rows = self.conn.execute(f"SELECT * FROM raw_items WHERE id IN ({placeholders})", item_ids).fetchall()
        return [dict(r) for r in rows]

    def list_pending_items(self, date_str: Optional[str] = None, limit: int = 35) -> List[Dict[str, Any]]:
        d = date_str or today_str()
        rows = self.conn.execute(
            """
            SELECT id, source_id, source_name, category, lang, title, url, desc, hot_score,
                   published_at, fetched_at, signal_score, pre_cluster_key, extra_json
            FROM raw_items
            WHERE fetched_date = ? AND status = 'pending'
            ORDER BY signal_score DESC, hot_score DESC, fetched_at DESC
            LIMIT ?
            """,
            (d, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def update_item_status(self, item_ids: List[str], status: str) -> int:
        if not item_ids:
            return 0
        placeholders = ",".join("?" for _ in item_ids)
        cur = self.conn.execute(
            f"UPDATE raw_items SET status = ? WHERE id IN ({placeholders})",
            [status, *item_ids],
        )
        self.conn.commit()
        return cur.rowcount

    def save_article_text(self, item_id: str, article_text: str) -> None:
        self.conn.execute(
            """
            UPDATE raw_items
            SET article_text = ?, article_fetched_at = ?, status = CASE WHEN status = 'pending' THEN 'approved' ELSE status END
            WHERE id = ?
            """,
            (article_text, now_iso(), item_id),
        )
        self.conn.commit()

    # ---------- Snapshots ----------

    def get_previous_snapshot(self, platform: str, movie_id: str, chart_type: str) -> Optional[Dict[str, Any]]:
        row = self.conn.execute(
            """
            SELECT * FROM movie_snapshots
            WHERE platform = ? AND movie_id = ? AND chart_type = ?
            ORDER BY id DESC LIMIT 1
            """,
            (platform, str(movie_id), chart_type),
        ).fetchone()
        return dict(row) if row else None

    def insert_snapshots(self, snapshots: Iterable[Dict[str, Any]]) -> None:
        ts = now_iso()
        d_str = today_str()
        for s in snapshots:
            self.conn.execute(
                """
                INSERT INTO movie_snapshots(
                    platform, movie_id, title, snapshot_date, snapshot_ts,
                    rating, rating_count, box_today_wan, box_total_wan, box_total_desc,
                    box_rate, show_rate, rank, chart_type, extra_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    s["platform"],
                    str(s["movie_id"]),
                    s["title"],
                    d_str,
                    ts,
                    float(s.get("rating") or 0),
                    int(s.get("rating_count") or 0),
                    float(s.get("box_today_wan") or 0),
                    float(s.get("box_total_wan") or 0),
                    s.get("box_total_desc") or "",
                    s.get("box_rate") or "",
                    s.get("show_rate") or "",
                    int(s.get("rank") or 0),
                    s["chart_type"],
                    json.dumps(s.get("extra") or {}, ensure_ascii=False),
                ),
            )
        self.conn.commit()

    def get_latest_chart_snapshots(self, platform: str, chart_type: str, limit: int = 10) -> List[Dict[str, Any]]:
        row = self.conn.execute(
            "SELECT snapshot_ts FROM movie_snapshots WHERE platform = ? AND chart_type = ? ORDER BY id DESC LIMIT 1",
            (platform, chart_type),
        ).fetchone()
        if not row:
            return []
        latest_ts = row["snapshot_ts"]
        rows = self.conn.execute(
            """
            SELECT * FROM movie_snapshots
            WHERE platform = ? AND chart_type = ? AND snapshot_ts = ?
            ORDER BY rank ASC, id ASC
            LIMIT ?
            """,
            (platform, chart_type, latest_ts, limit),
        ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            try:
                d["extra"] = json.loads(d.pop("extra_json") or "{}")
            except Exception:
                d["extra"] = {}
            out.append(d)
        return out

    # ---------- Clusters & Merging ----------

    def list_clusters(self, date_str: Optional[str] = None) -> List[Dict[str, Any]]:
        d = date_str or today_str()
        rows = self.conn.execute(
            """
            SELECT * FROM story_clusters
            WHERE digest_date = ?
            ORDER BY
              CASE importance WHEN 'S' THEN 0 WHEN 'A' THEN 1 WHEN 'B' THEN 2 WHEN 'C' THEN 3 ELSE 4 END,
              source_count DESC,
              updated_at DESC
            """,
            (d,),
        ).fetchall()
        result: List[Dict[str, Any]] = []
        for r in rows:
            c = dict(r)
            c["key_points"] = json.loads(c.pop("key_points_json") or "[]")
            c["movie_entities"] = json.loads(c.pop("movie_entities_json") or "[]")
            c["timeline"] = json.loads(c.pop("timeline_json") or "[]")
            src_rows = self.conn.execute(
                "SELECT item_id, source_name, orig_title, url, published_at FROM cluster_sources WHERE cluster_id = ? ORDER BY id ASC",
                (c["cluster_id"],),
            ).fetchall()
            c["sources"] = [dict(s) for s in src_rows]
            result.append(c)
        return result

    def save_or_merge_cluster(self, cluster_payload: Dict[str, Any], digest_date: Optional[str] = None) -> Dict[str, Any]:
        """Create a new story cluster or merge new source reports into an existing cluster."""
        d_str = digest_date or today_str()
        ts = now_iso()
        merge_target = (cluster_payload.get("merge_into_cluster_id") or "").strip()
        source_ids: List[str] = list(dict.fromkeys(cluster_payload.get("source_item_ids") or []))
        source_rows = self.get_raw_items_by_ids(source_ids)

        if merge_target:
            existing = self.conn.execute("SELECT * FROM story_clusters WHERE cluster_id = ?", (merge_target,)).fetchone()
            if existing:
                old_points = json.loads(existing["key_points_json"] or "[]")
                new_points = cluster_payload.get("key_points") or []
                merged_points = list(dict.fromkeys([*old_points, *new_points]))[:6]

                old_entities = json.loads(existing["movie_entities_json"] or "[]")
                new_entities = cluster_payload.get("movie_entities") or []
                merged_entities = list(dict.fromkeys([*old_entities, *new_entities]))

                timeline = json.loads(existing["timeline_json"] or "[]")
                update_note = (cluster_payload.get("summary_zh") or "").strip()
                if update_note and update_note != existing["summary_zh"]:
                    timeline.append({"time": ts[11:16], "note": update_note})

                imp_order = {"S": 0, "A": 1, "B": 2, "C": 3, "D": 4}
                old_imp = existing["importance"]
                new_imp = cluster_payload.get("importance") or old_imp
                final_imp = old_imp if imp_order.get(old_imp, 9) <= imp_order.get(new_imp, 9) else new_imp

                for sr in source_rows:
                    self.conn.execute(
                        """
                        INSERT OR IGNORE INTO cluster_sources(cluster_id, item_id, source_name, orig_title, url, published_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (merge_target, sr["id"], sr["source_name"], sr["title"], sr["url"], sr["published_at"]),
                    )

                src_count = self.conn.execute(
                    "SELECT COUNT(*) AS cnt FROM cluster_sources WHERE cluster_id = ?", (merge_target,)
                ).fetchone()["cnt"]

                self.conn.execute(
                    """
                    UPDATE story_clusters
                    SET importance = ?,
                        title_zh = COALESCE(NULLIF(?, ''), title_zh),
                        summary_zh = COALESCE(NULLIF(?, ''), summary_zh),
                        key_points_json = ?,
                        movie_entities_json = ?,
                        timeline_json = ?,
                        source_count = ?,
                        updated_at = ?
                    WHERE cluster_id = ?
                    """,
                    (
                        final_imp,
                        (cluster_payload.get("title_zh") or "").strip(),
                        update_note,
                        json.dumps(merged_points, ensure_ascii=False),
                        json.dumps(merged_entities, ensure_ascii=False),
                        json.dumps(timeline, ensure_ascii=False),
                        max(1, int(src_count)),
                        ts,
                        merge_target,
                    ),
                )
                if source_ids:
                    self.update_item_status(source_ids, "curated")
                self.conn.commit()
                final_title = (cluster_payload.get("title_zh") or "").strip() or existing["title_zh"]
                return {"cluster_id": merge_target, "action": "merged", "source_count": src_count, "title_zh": final_title}

        # Create new cluster
        title_zh = (cluster_payload.get("title_zh") or "").strip()
        basis = f"{d_str}::{title_zh}::{','.join(sorted(source_ids))}"
        cluster_id = f"cls_{hashlib.sha1(basis.encode('utf-8')).hexdigest()[:10]}"
        existing_new = self.conn.execute("SELECT cluster_id FROM story_clusters WHERE cluster_id = ?", (cluster_id,)).fetchone()
        if existing_new:
            cluster_id = f"{cluster_id}_{now_utc8().strftime('%H%M%S')}"

        timeline = [{"time": ts[11:16], "note": "首次收录"}]
        self.conn.execute(
            """
            INSERT INTO story_clusters(
                cluster_id, digest_date, category, importance, title_zh, title_orig,
                summary_zh, key_points_json, movie_entities_json, timeline_json,
                source_count, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cluster_id,
                d_str,
                cluster_payload.get("category") or "news",
                cluster_payload.get("importance") or "B",
                title_zh,
                (cluster_payload.get("title_orig") or "").strip(),
                (cluster_payload.get("summary_zh") or "").strip(),
                json.dumps(cluster_payload.get("key_points") or [], ensure_ascii=False),
                json.dumps(cluster_payload.get("movie_entities") or [], ensure_ascii=False),
                json.dumps(timeline, ensure_ascii=False),
                max(1, len(source_rows)),
                ts,
                ts,
            ),
        )
        for sr in source_rows:
            self.conn.execute(
                """
                INSERT OR IGNORE INTO cluster_sources(cluster_id, item_id, source_name, orig_title, url, published_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (cluster_id, sr["id"], sr["source_name"], sr["title"], sr["url"], sr["published_at"]),
            )
        if source_ids:
            self.update_item_status(source_ids, "curated")
        self.conn.commit()
        return {"cluster_id": cluster_id, "action": "created", "source_count": max(1, len(source_rows)), "title_zh": title_zh}

    # ---------- Runs & Stats ----------

    def record_run(self, mode: str, fetched_total: int, new_items: int, anomalies: int, degraded: List[Dict[str, Any]]) -> str:
        # Microsecond precision: a fast LLM failure (e.g. HTTP 401) makes
        # build_site fall back to fetch-only within the same second, and a
        # second-resolution run_id would collide on the PRIMARY KEY.
        run_id = f"run_{now_utc8().strftime('%Y%m%d_%H%M%S_%f')}"
        ts = now_iso()
        self.conn.execute(
            """
            INSERT INTO runs(run_id, started_at, finished_at, mode, fetched_total, new_items, anomalies, degraded_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (run_id, ts, ts, mode, fetched_total, new_items, anomalies, json.dumps(degraded, ensure_ascii=False)),
        )
        self.conn.commit()
        return run_id

    def get_last_run(self) -> Optional[Dict[str, Any]]:
        row = self.conn.execute("SELECT * FROM runs ORDER BY started_at DESC LIMIT 1").fetchone()
        if not row:
            return None
        d = dict(row)
        d["degraded"] = json.loads(d.pop("degraded_json") or "[]")
        return d

    def get_day_stats(self, date_str: Optional[str] = None) -> Dict[str, Any]:
        d = date_str or today_str()
        counts = {"pending": 0, "approved": 0, "rejected": 0, "curated": 0}
        for r in self.conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM raw_items WHERE fetched_date = ? GROUP BY status", (d,)
        ).fetchall():
            counts[r["status"]] = r["cnt"]
        clusters_cnt = self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM story_clusters WHERE digest_date = ?", (d,)
        ).fetchone()["cnt"]
        runs_cnt = self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM runs WHERE started_at LIKE ?", (f"{d}%",)
        ).fetchone()["cnt"]
        return {
            "date": d,
            "raw_counts": counts,
            "raw_total": sum(counts.values()),
            "clusters_total": clusters_cnt,
            "runs_today": runs_cnt,
        }
