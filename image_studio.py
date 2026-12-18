"""Shape Gemini web requests like the Images studio (``gemini.google.com/image``)."""

from __future__ import annotations

import importlib
from collections.abc import Generator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import orjson as json
from curl_cffi.requests import AsyncSession

IMAGE_STUDIO_URL = "https://gemini.google.com/image"

# Current Gemini web build (2026-12-08). These values are internal web-protocol
# constants, not a stable public API.
FEATURE_MODE_IMAGE_GENERATION = 14
IMAGE_FORMAT_OPTION = 65
IMAGE_FORMAT_VALUE = 2
ASPECT_OPTIONS = {
    "1:1": 61,
    "9:16": 59,
    "3:4": 60,
    "4:3": 62,
    "16:9": 63,
}


def _shape_request(inner: list[Any], aspect: str) -> None:
    """Apply the Images studio feature mode and composer options to a request."""
    while len(inner) < 56:
        inner.append(None)

    inner[49] = FEATURE_MODE_IMAGE_GENERATION
    options = [IMAGE_FORMAT_OPTION]
    if aspect in ASPECT_OPTIONS:
        options.insert(0, ASPECT_OPTIONS[aspect])
    inner[55] = [options]

    message = inner[0]
    if not isinstance(message, list):
        raise TypeError("Gemini request does not contain a message list")

    while len(message) < 10:
        message.append(None)

    extras = message[9] if isinstance(message[9], list) else []
    while len(extras) < 7:
        extras.append(None)

    native_aspect = aspect if aspect in ASPECT_OPTIONS else None
    extras[6] = [None, [None, native_aspect, IMAGE_FORMAT_VALUE, 1]]
    message[9] = extras


@contextmanager
def image_studio_request(aspect: str) -> Generator[None]:
    """Temporarily route Gemini requests through the Images studio surface.

    The image page sends a different feature mode and composer options than the
    normal chat page. Those fields select Gemini's current Nano Banana 3 image
    backend and its native aspect-ratio tier. The generated image is downloaded
    through the web app's full-size RPC so the saved file can reach 2K.
    """
    access_token_module = importlib.import_module("gemini_webapi.utils.get_access_token")
    token_module: Any = access_token_module
    original_endpoint = token_module.Endpoint
    original_stream = AsyncSession.stream

    endpoint_values = {member.name: member.value for member in original_endpoint}
    endpoint_values["INIT"] = IMAGE_STUDIO_URL
    endpoint = SimpleNamespace(**endpoint_values)
    token_module.Endpoint = endpoint

    def stream(
        self: AsyncSession,
        method: Any,
        url: Any,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        if "StreamGenerate" in str(url):
            headers = dict(kwargs.get("headers") or {})
            headers["Referer"] = IMAGE_STUDIO_URL
            kwargs["headers"] = headers

            data = dict(kwargs.get("data") or {})
            outer = json.loads(data["f.req"])
            inner = json.loads(outer[1])
            _shape_request(inner, aspect)
            outer[1] = json.dumps(inner).decode("utf-8")
            data["f.req"] = json.dumps(outer).decode("utf-8")
            kwargs["data"] = data

        return original_stream(self, method, url, *args, **kwargs)

    AsyncSession.stream = stream
    try:
        yield
    finally:
        AsyncSession.stream = original_stream
        token_module.Endpoint = original_endpoint
