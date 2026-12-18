"""Offline tests for the Images Studio request and full-size download flow."""

import stat
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, ClassVar, cast

# Make the root-level helper modules importable when tests run from the repo root.
if (_root := str(Path(__file__).resolve().parent.parent)) not in sys.path:
    sys.path.insert(0, _root)
if (_src := str(Path(__file__).resolve().parent.parent / "src")) not in sys.path:
    sys.path.insert(0, _src)

from cookie_store import load_cookie_mapping, write_cookie_mapping
from gemini_webapi import GeminiClient, logger
from gemini_webapi.client import _generated_image_id
from gemini_webapi.types.image import GeneratedImage, Image, _full_size_download_url
from image_studio import (
    FEATURE_MODE_IMAGE_GENERATION,
    IMAGE_FORMAT_OPTION,
    IMAGE_FORMAT_VALUE,
    _shape_request,
)


class TestImageStudioRequest(unittest.TestCase):
    def test_request_uses_the_image_feature_and_native_aspect(self):
        inner: list[Any] = [[None] * 10]

        _shape_request(inner, "16:9")

        assert inner[49] == FEATURE_MODE_IMAGE_GENERATION
        assert inner[55] == [[63, IMAGE_FORMAT_OPTION]]
        assert inner[0][9][6] == [None, [None, "16:9", IMAGE_FORMAT_VALUE, 1]]

    def test_square_request_uses_the_square_option(self):
        inner: list[Any] = [[None] * 10]

        _shape_request(inner, "1:1")

        assert inner[55] == [[61, IMAGE_FORMAT_OPTION]]


class TestFullSizeImage(unittest.TestCase):
    def test_download_url_replaces_the_rendition_suffix(self):
        url = _full_size_download_url(
            "https://lh3.googleusercontent.com/gg-dl/example=s1024-rj?foo=bar&alr=no"
        )

        assert url == "https://lh3.googleusercontent.com/gg-dl/example=d-I?foo=bar&alr=yes"

    def test_image_repr_does_not_expose_the_media_url(self):
        image = Image(url="https://media.example/signed-value", title="Generated")

        assert "signed-value" not in repr(image)
        assert "signed-value" not in str(image)
        assert "signed-value" not in format(image)
        assert "url=[REDACTED]" in repr(image)

    def test_payload_rebuilds_the_original_media_entry(self):
        source: list[Any] = [None] * 23
        source[0] = 4
        source[1] = "image name"
        source[16] = True
        source[18] = "signature"
        source[22] = [True, False]
        entry = [
            [None, None, None, [None, None, None, None, None, "media-token"]],
            ["https://media.example/placeholder", 2],
            None,
            source,
            None,
            None,
            None,
            None,
            "artifact-id",
            "image-id",
        ]
        client = GeminiClient(cookies="__Secure-1PSID=psid")

        payload = client._build_full_size_image_payload(
            cid="cid",
            rid="rid",
            rcid="rcid",
            download_entry=entry,
            image_index=0,
            temporary=False,
        )

        media = payload[0]
        assert media[0][3][5] == "media-token"
        assert media[1] == ["https://media.example/placeholder", 2]
        assert media[3][0] == 4
        assert media[3][1] == "image name"
        assert media[3][16] == 1
        assert media[3][18] == "signature"
        assert media[3][22] == [1, 0]
        assert media[8] == "artifact-id"
        assert media[9] == "image-id"
        assert payload[1] == ["rid", "rcid", "cid", None, "image-id"]
        assert payload[2:] == [1, 0, 1]

    def test_payload_marks_temporary_chats(self):
        entry = [
            [None, None, None, [None, None, None, None, None, "media-token"]],
            ["https://media.example/placeholder", 0],
            None,
            [],
            None,
            None,
            None,
            None,
            "",
            "image-id",
        ]
        client = GeminiClient(cookies="__Secure-1PSID=psid")

        payload = client._build_full_size_image_payload(
            cid="cid",
            rid="rid",
            rcid="rcid",
            download_entry=entry,
            image_index=0,
            temporary=True,
        )

        assert payload[3] == 1

    def test_generated_image_id_matches_the_web_app_rule(self):
        assert _generated_image_id("rc_example", 0, 0) == "fp27b2fp27b2fp27"
        assert _generated_image_id("rc_example", 2, 3) == "fp28sjfp28sjfp28"


class TestFullSizeImageLogging(unittest.IsolatedAsyncioTestCase):
    async def test_rpc_failure_does_not_log_the_signed_media_url(self):
        signed_url = "https://media.example/signed-value"

        class FakeResponse:
            status_code = 200
            headers: ClassVar[dict[str, str]] = {"content-type": "image/png"}
            content = b"png"
            http_version = 2
            reason = "OK"

        class FakeSession:
            async def get(self, url, headers=None):
                return FakeResponse()

        class FailingClient:
            async def _get_full_size_image(self, **kwargs):
                raise RuntimeError(signed_url)

        messages: list[str] = []
        sink = logger.add(messages.append, level="DEBUG")
        try:
            image = GeneratedImage(
                url=signed_url,
                client_ref=FailingClient(),
                cid="cid",
                rid="rid",
                rcid="rcid",
                image_id="image-id",
            )
            with tempfile.TemporaryDirectory() as directory:
                await image.save(
                    path=directory,
                    filename="image",
                    verbose=True,
                    client=cast(Any, FakeSession()),
                )
        finally:
            logger.remove(sink)

        assert signed_url not in "\n".join(messages)


class TestCookieStore(unittest.TestCase):
    def test_cookie_file_is_written_with_owner_only_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cookies.json"

            write_cookie_mapping(path, {"__Secure-1PSID": "secret"})

            assert stat.S_IMODE(path.stat().st_mode) == 384
            assert load_cookie_mapping(path) == {"__Secure-1PSID": "secret"}
            assert list(path.parent.glob(".cookies.json.*.tmp")) == []


if __name__ == "__main__":
    unittest.main()
