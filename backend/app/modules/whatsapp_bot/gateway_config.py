"""Persistent 2-mode WhatsApp Gateway configuration (Fonnte vs Local Built-in Server)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CONFIG_PATH = Path(__file__).resolve().parents[3] / "wa_gateway_config.json"

DEFAULT_WA_GATEWAY_CONFIG = {
    "mode": "fonnte",  # "fonnte" | "local"
    "local_url": "http://127.0.0.1:5200",
}


def get_wa_gateway_config() -> dict[str, Any]:
    try:
        if CONFIG_PATH.exists():
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                mode = str(raw.get("mode") or "fonnte").strip().lower()
                if mode not in ("fonnte", "local"):
                    mode = "fonnte"
                local_url = str(raw.get("local_url") or DEFAULT_WA_GATEWAY_CONFIG["local_url"]).strip().rstrip("/")
                if not local_url:
                    local_url = DEFAULT_WA_GATEWAY_CONFIG["local_url"]
                return {"mode": mode, "local_url": local_url}
    except Exception:
        pass
    return dict(DEFAULT_WA_GATEWAY_CONFIG)


def save_wa_gateway_config(mode: str | None = None, local_url: str | None = None) -> dict[str, Any]:
    current = get_wa_gateway_config()
    next_mode = str(mode or current["mode"]).strip().lower()
    if next_mode not in ("fonnte", "local"):
        next_mode = "fonnte"
    next_url = str(local_url if local_url is not None else current["local_url"]).strip().rstrip("/")
    if not next_url:
        next_url = DEFAULT_WA_GATEWAY_CONFIG["local_url"]
    data = {"mode": next_mode, "local_url": next_url}
    CONFIG_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data
