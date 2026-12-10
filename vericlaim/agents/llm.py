"""Optional Gemini client. Everything degrades gracefully without a key."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional

_client = None
_client_failed = False
# Last model-call failure (e.g. "ServerError: 503 UNAVAILABLE"), None after a
# successful call: lets callers record WHY a model output is missing.
last_error: Optional[str] = None


def _record_error(e: Exception) -> None:
    global last_error
    last_error = f"{type(e).__name__}: {str(e)[:200]}"


def _get_client():
    global _client, _client_failed
    if _client is not None or _client_failed:
        return _client
    key = os.environ.get("GOOGLE_API_KEY", "").strip()
    if not key:
        _client_failed = True
        return None
    try:
        from google import genai  # optional dependency

        _client = genai.Client(api_key=key)
    except Exception:
        _client_failed = True
        _client = None
    return _client


def _clear_error() -> None:
    global last_error
    last_error = None


def gemini_available() -> bool:
    return _get_client() is not None


def generate_text(prompt: str, model: Optional[str] = None) -> Optional[str]:
    """Single-turn text generation. Returns None on any failure."""
    client = _get_client()
    if client is None:
        return None
    try:
        model = model or os.environ.get("GEMINI_MODEL", "gemini-flash-lite-latest")
        resp = client.models.generate_content(model=model, contents=prompt)
        _clear_error()
        return resp.text
    except Exception as e:
        _record_error(e)
        return None


def analyze_image(image_path: str, prompt: str,
                  model: Optional[str] = None) -> Optional[str]:
    """Vision call on a raster image. Returns raw text or None."""
    client = _get_client()
    if client is None:
        return None
    try:
        from google.genai import types

        data = Path(image_path).read_bytes()
        mime = {
            ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".webp": "image/webp", ".gif": "image/gif", ".bmp": "image/bmp",
        }.get(Path(image_path).suffix.lower(), "image/png")
        part = types.Part.from_bytes(data=data, mime_type=mime)
        model = model or os.environ.get("GEMINI_MODEL", "gemini-flash-lite-latest")
        resp = client.models.generate_content(
            model=model,
            contents=[part, prompt],
        )
        _clear_error()
        return resp.text
    except Exception as e:
        _record_error(e)
        return None


def generate_json(prompt: str, model: Optional[str] = None) -> Optional[Any]:
    """Ask the model for JSON; parses leniently, returns None on failure."""
    text = generate_text(prompt + "\nRespond with JSON only.", model)
    if not text:
        return None
    try:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end == -1:
            return None
        return json.loads(text[start:end + 1])
    except (json.JSONDecodeError, ValueError):
        return None
