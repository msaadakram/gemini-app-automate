#!/usr/bin/env python3
"""Generate images with Gemini and save them to a local directory."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import struct
import sys
from contextlib import nullcontext
from pathlib import Path

from curl_cffi.requests.exceptions import HTTPError

from cookie_store import load_cookie_mapping
from gemini_webapi import GeminiClient
from gemini_webapi.constants import AccountStatus
from gemini_webapi.types.image import GeneratedImage
from image_studio import image_studio_request


def make_filename(prompt: str, index: int) -> str:
    """Create a readable filename without forcing an image format."""
    slug = re.sub(r"[^a-z0-9]+", "-", prompt.lower()).strip("-")[:40] or "image"
    return f"{index}_{slug}"


def read_image_info(path: Path) -> tuple[str, int | None, int | None]:
    """Read an image's format and dimensions without an image-library dependency."""
    data = path.read_bytes()

    if data[:8] == b"\x89PNG\r\n\x1a\n":
        width, height = struct.unpack(">II", data[16:24])
        return "png", width, height

    if data[:3] == b"\xff\xd8\xff":
        offset = 2
        while offset + 9 < len(data):
            if data[offset] != 0xFF:
                offset += 1
                continue
            marker = data[offset + 1]
            if marker in (0xD8, 0xD9):
                offset += 2
                continue
            if marker == 0xDA:
                break
            segment_length = struct.unpack(">H", data[offset + 2 : offset + 4])[0]
            if marker in (
                0xC0,
                0xC1,
                0xC2,
                0xC3,
                0xC5,
                0xC6,
                0xC7,
                0xC9,
                0xCA,
                0xCB,
                0xCD,
                0xCE,
                0xCF,
            ):
                height, width = struct.unpack(">HH", data[offset + 5 : offset + 9])
                return "jpg", width, height
            offset += 2 + segment_length
        return "jpg", None, None

    if data[:6] in (b"GIF87a", b"GIF89a"):
        width, height = struct.unpack("<HH", data[6:10])
        return "gif", width, height

    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        chunk = data[12:16]
        if chunk == b"VP8X" and len(data) >= 30:
            width = 1 + int.from_bytes(data[24:27], "little")
            height = 1 + int.from_bytes(data[27:30], "little")
            return "webp", width, height
        if chunk == b"VP8 " and len(data) >= 30:
            width = int.from_bytes(data[26:28], "little") & 0x3FFF
            height = int.from_bytes(data[28:30], "little") & 0x3FFF
            return "webp", width, height
        if chunk == b"VP8L" and len(data) >= 25 and data[20] == 0x2F:
            bits = int.from_bytes(data[21:25], "little")
            width = 1 + (bits & 0x3FFF)
            height = 1 + ((bits >> 14) & 0x3FFF)
            return "webp", width, height
        return "webp", None, None

    return path.suffix.lstrip(".").lower() or "unknown", None, None


def quality_tier(width: int | None, height: int | None) -> str:
    """Classify the saved resolution using Gemini's practical image-size tiers."""
    if width is None or height is None:
        return "unknown"
    long_edge = max(width, height)
    short_edge = min(width, height)
    if long_edge >= 3840 and short_edge >= 2000:
        return "4K"
    if long_edge >= 2048 and short_edge >= 1400:
        return "2K"
    if long_edge >= 1024 and short_edge >= 700:
        return "1K"
    return "below 1K"


def choose_studio_model(client: GeminiClient) -> str | None:
    """Choose the Images studio's default conversational model when available."""
    for model in client.list_models() or []:
        if model.model_name == "gemini-4-hydrogen":
            return model.model_name
    for model in client.list_models() or []:
        if "hydrogen" in model.model_name.lower():
            return model.model_name
    return None


async def create_images(args: argparse.Namespace) -> int:
    """Generate images and save every returned image."""
    cookies = load_cookie_mapping(Path(args.cookies))
    client = GeminiClient(cookies=cookies, proxy=args.proxy)
    request_context = image_studio_request(args.aspect) if args.image_studio else nullcontext()

    with request_context:
        try:
            await client.init(timeout=args.timeout, auto_refresh=True)
            if client.account_status != AccountStatus.AVAILABLE:
                print(
                    "Gemini authentication has expired. Export fresh cookies from a signed-in "
                    "gemini.google.com session into the cookie file, then try again.",
                    file=sys.stderr,
                )
                return 2

            if args.model == "auto":
                model = None
            else:
                model = args.model
                if args.image_studio and model is None:
                    model = choose_studio_model(client)

            if args.image_studio:
                print(
                    "Gemini Images studio: backend=Nano Banana 3, "
                    f"coordinator={model or 'auto'}, aspect={args.aspect}, "
                    "quality=full-size (2K when available)"
                )
            else:
                print(f"Gemini chat surface: model={model or 'auto'}")

            response = await client.generate_content(
                args.prompt,
                files=args.input or None,
                model=model,
                temporary=not args.save_chat,
            )

            if response.text:
                print(response.text)

            if not response.images:
                print(
                    "Gemini returned no images. Try explicitly saying 'Generate an image of ...'.",
                    file=sys.stderr,
                )
                return 1

            output_dir = Path(args.output_dir)
            output_dir.mkdir(parents=True, exist_ok=True)

            for index, image in enumerate(response.images, start=1):
                filename = make_filename(args.prompt, index)
                if isinstance(image, GeneratedImage):
                    saved_path = await image.save(
                        path=str(output_dir),
                        filename=filename,
                        verbose=False,
                        full_size=True,
                    )
                else:
                    saved_path = await image.save(
                        path=str(output_dir),
                        filename=filename,
                        verbose=False,
                    )
                print(f"Saved: {saved_path}")
                image_format, width, height = read_image_info(Path(saved_path))
                tier = quality_tier(width, height)
                if width is not None and height is not None:
                    print(f"Image: {width}x{height} {image_format.upper()} — {tier} quality")
                    if args.image_studio and tier != "2K":
                        print(
                            "Warning: the saved image is not in the 2K tier. The full-size "
                            "download may have fallen back to a 1K rendition.",
                            file=sys.stderr,
                        )
                else:
                    print(f"Image: {image_format.upper()} — dimensions could not be read")

            return 0
        finally:
            await client.close()


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser."""
    parser = argparse.ArgumentParser(
        description="Generate images with Gemini and download them automatically."
    )
    parser.add_argument("prompt", help="Description of the image to create")
    parser.add_argument(
        "--cookies",
        default="cookies.json",
        help="Path to the cookie JSON file (default: cookies.json)",
    )
    parser.add_argument(
        "--output-dir",
        default="generated_images",
        help="Directory for generated images (default: generated_images)",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Optional Gemini model name; use 'auto' to let Gemini choose",
    )
    parser.add_argument(
        "--image-studio",
        action="store_true",
        help="Use Gemini's Images studio (Nano Banana 3, full-size output)",
    )
    parser.add_argument(
        "--aspect",
        choices=("1:1", "9:16", "3:4", "4:3", "16:9"),
        default="16:9",
        help="Native Images studio aspect ratio (default: 16:9)",
    )
    parser.add_argument(
        "--input",
        action="append",
        default=[],
        help="Input image for editing; repeat for multiple images",
    )
    parser.add_argument("--proxy", default=None, help="Optional proxy URL")
    parser.add_argument("--timeout", type=float, default=300, help="Request timeout in seconds")
    parser.add_argument(
        "--save-chat",
        action="store_true",
        help="Keep the generated conversation in Gemini history",
    )
    return parser


def main() -> int:
    """Run the image generator."""
    parser = build_parser()
    args = parser.parse_args()
    if args.aspect != "16:9" and not args.image_studio:
        parser.error("--aspect requires --image-studio")
    try:
        return asyncio.run(create_images(args))
    except HTTPError:
        print("Error: the Gemini image request or download failed.", file=sys.stderr)
        return 2
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
