"""Optional OpenAI-compatible HTTP client for headless desktop auto-run mode (pure stdlib)."""

from __future__ import annotations

import json
import os
import sys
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
    # Free-tier Gemini models are frequently overloaded (503 / read
    # timeout) for days at a time; fall back to sibling models on the
    # same endpoint/key instead of losing the whole edition.
    # Sibling-model fallbacks only make sense on the Gemini endpoint;
    # other OpenAI-compatible providers (e.g. OpenRouter) use just the
    # configured model unless MOVIE_LLM_FALLBACK_MODELS is set.
    if "generativelanguage.googleapis.com" in base_url:
        default_fallbacks = "gemini-3.6-flash,gemini-3.5-flash-lite"
    elif "openrouter.ai" in base_url:
        # Free GLM route is frequently 429 rate-limited; fall through to
        # other :free models (checked 2026-12-15) and finally the
        # openrouter/free meta-router. All entries are $0 routes.
        default_fallbacks = (
            "meta/muse-ember-1.1:free,"
            "nvidia/nemotron-3-ultra-550b-a55b:free,"
            "openrouter/free"
        )
    else:
        default_fallbacks = ""
    fallbacks = [
        m.strip()
        for m in (os.environ.get("MOVIE_LLM_FALLBACK_MODELS") or default_fallbacks).split(",")
        if m.strip()
    ]
    models = [model] + [m for m in fallbacks if m != model]

    body = None
    last_exc: Exception | None = None
    for model_idx, cur_model in enumerate(models):
        payload = {
            "model": cur_model,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        attempts = 2 if model_idx == 0 else 1
        for attempt in range(attempts):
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
                last_exc = e
                if e.code in (400, 404):
                    # Model retired/renamed on this provider: skip to the
                    # next fallback instead of aborting the whole chain.
                    break
                if e.code not in (429, 500, 502, 503, 504):
                    raise
                if attempt < attempts - 1:
                    time.sleep(5 * (2 ** attempt))
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                # Read timeouts / connection resets are transient too;
                # retry them like 5xx instead of failing curation.
                last_exc = e
                if attempt < attempts - 1:
                    time.sleep(5 * (2 ** attempt))
        if body is not None:
            break
        print(f"[llm] model {cur_model} failed: {last_exc}", file=sys.stderr, flush=True)
    if body is None:
        raise last_exc  # type: ignore[misc]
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
