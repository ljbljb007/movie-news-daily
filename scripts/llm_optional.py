"""Optional OpenAI-compatible HTTP client for headless desktop auto-run mode (pure stdlib)."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List


def is_llm_configured() -> bool:
    return bool(os.environ.get("MOVIE_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY"))


def chat_json(system_prompt: str, user_prompt: str, timeout: int = 120) -> Dict[str, Any]:
    key = os.environ.get("MOVIE_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY") or ""
    if not key:
        raise RuntimeError("MOVIE_LLM_API_KEY / OPENAI_API_KEY is not set.")
    base_url = (os.environ.get("MOVIE_LLM_BASE_URL") or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("MOVIE_LLM_MODEL") or "gpt-4o-mini"

    payload = {
        "model": model,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    body = None
    for attempt in range(4):
        req = urllib.request.Request(
            f"{base_url}/chat/completions",
            data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or attempt == 3:
                raise
            time.sleep(5 * (2 ** attempt))
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            # Read timeouts / connection resets are transient too; retry
            # them like 5xx instead of failing the whole curation.
            if attempt == 3:
                raise
            time.sleep(5 * (2 ** attempt))
    content = body["choices"][0]["message"]["content"]
    return json.loads(content)


def llm_triage(pending_items: List[Dict[str, Any]]) -> Dict[str, List[str]]:
    compact = [
        {
            "id": x["id"],
            "source": x["source_name"],
            "category": x["category"],
            "lang": x["lang"],
            "title": x["title"],
            "desc": (x.get("desc") or "")[:160],
            "signal_score": x.get("signal_score"),
        }
        for x in pending_items[:35]
    ]
    sys_p = (
        "你是资深电影行业主编。从候选资讯中筛选真正有干货的内容（重要新片定档/撤档、权威票房异动、电影节奖项、"
        "主流片厂/流媒体战略合作与重磅选角、高含金量影评/开分），剔除水文、八卦、重复列表、无实质信息热搜词。"
        '返回严格 JSON：{"approve_ids": [...], "reject_ids": [...]}'
    )
    return chat_json(sys_p, json.dumps(compact, ensure_ascii=False))


def llm_curate(articles: List[Dict[str, Any]], existing_clusters: List[Dict[str, Any]]) -> Dict[str, Any]:
    compact_existing = [
        {"cluster_id": c["cluster_id"], "title_zh": c["title_zh"], "entities": c.get("movie_entities", [])}
        for c in existing_clusters
    ]
    sys_p = (
        "你是电影资讯日报资深编辑。请对提供的文章全文进行中文精编，并将同一事件（含中英文跨源、以及与今日已有事件）合并。"
        "返回严格 JSON：{\"clusters\": [{\"merge_into_cluster_id\": \"\"或已有cluster_id, "
        "\"source_item_ids\": [\"...\"], \"category\": \"industry|boxoffice|release|awards|review|signal|news\", "
        "\"importance\": \"S|A|B|C|D\", \"title_zh\": \"中文标题\", \"title_orig\": \"英文原标题或空\", "
        "\"summary_zh\": \"一句话摘要\", \"key_points\": [\"要点1\", \"要点2\"], \"movie_entities\": [\"片名\"]}]}"
    )
    user_p = json.dumps({"existing_today_clusters": compact_existing, "articles": articles}, ensure_ascii=False)
    return chat_json(sys_p, user_p, timeout=240)
