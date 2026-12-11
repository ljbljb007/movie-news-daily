"""Multi-channel notification sender (macOS desktop, WeCom, Feishu, DingTalk, Bark, ntfy)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import platform
import subprocess
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, List


def _post_json(url: str, payload: Dict[str, Any], timeout: int = 10) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json; charset=utf-8"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        resp.read()


def send_notifications(title: str, markdown_body: str, notify_cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    if not notify_cfg:
        return results

    if notify_cfg.get("macos_desktop") and platform.system() == "Darwin":
        try:
            short = markdown_body.replace("\n", " ")[:180]
            script = f'display notification {json.dumps(short)} with title {json.dumps(title)}'
            subprocess.run(["osascript", "-e", script], check=False, timeout=5)
            results.append({"channel": "macos_desktop", "ok": True})
        except Exception as exc:
            results.append({"channel": "macos_desktop", "ok": False, "error": str(exc)})

    wecom = (notify_cfg.get("wecom_webhook") or "").strip()
    if wecom:
        try:
            _post_json(wecom, {"msgtype": "markdown", "markdown": {"content": markdown_body[:3800]}})
            results.append({"channel": "wecom", "ok": True})
        except Exception as exc:
            results.append({"channel": "wecom", "ok": False, "error": str(exc)})

    feishu = (notify_cfg.get("feishu_webhook") or "").strip()
    if feishu:
        try:
            _post_json(feishu, {"msg_type": "text", "content": {"text": f"{title}\n\n{markdown_body[:3500]}"}})
            results.append({"channel": "feishu", "ok": True})
        except Exception as exc:
            results.append({"channel": "feishu", "ok": False, "error": str(exc)})

    ding = (notify_cfg.get("dingtalk_webhook") or "").strip()
    if ding:
        try:
            secret = (notify_cfg.get("dingtalk_secret") or "").strip()
            target = ding
            if secret:
                ts = str(round(time.time() * 1000))
                sign_str = f"{ts}\n{secret}".encode("utf-8")
                hmac_code = hmac.new(secret.encode("utf-8"), sign_str, digestmod=hashlib.sha256).digest()
                sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
                sep = "&" if "?" in ding else "?"
                target = f"{ding}{sep}timestamp={ts}&sign={sign}"
            _post_json(target, {"msgtype": "markdown", "markdown": {"title": title, "text": markdown_body[:3800]}})
            results.append({"channel": "dingtalk", "ok": True})
        except Exception as exc:
            results.append({"channel": "dingtalk", "ok": False, "error": str(exc)})

    bark = (notify_cfg.get("bark_url") or "").strip()
    if bark:
        try:
            _post_json(bark.rstrip("/"), {"title": title, "body": markdown_body[:1500]})
            results.append({"channel": "bark", "ok": True})
        except Exception as exc:
            results.append({"channel": "bark", "ok": False, "error": str(exc)})

    ntfy = (notify_cfg.get("ntfy_topic") or "").strip()
    if ntfy:
        try:
            url = ntfy if ntfy.startswith("http") else f"https://ntfy.sh/{ntfy}"
            req = urllib.request.Request(
                url,
                data=markdown_body[:2000].encode("utf-8"),
                headers={"Title": title.encode("utf-8").decode("latin-1", errors="ignore")},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                resp.read()
            results.append({"channel": "ntfy", "ok": True})
        except Exception as exc:
            results.append({"channel": "ntfy", "ok": False, "error": str(exc)})

    return results
