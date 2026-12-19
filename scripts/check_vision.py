"""Exercise local OCR or the complete image API with a synthetic, temporary LCD."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw, ImageFont


def display_fixture(path: Path):
    image = Image.new("RGB", (1140, 730), "#ebf3f5")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((30, 24, 1110, 704), radius=28, fill="white", outline="#283a42", width=5)

    def font(size):
        for name in ("DejaVuSans.ttf", "arial.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf"):
            try:
                return ImageFont.truetype(name, size)
            except OSError:
                continue
        return ImageFont.load_default(size=size)

    draw.text((85, 70), "Synthetic display  /  Record", font=font(48), fill="#064b48")
    draw.line((84, 157, 1050, 157), fill="#abc1c3", width=3)
    for idx, (label, value) in enumerate(
        (
            ("Model", "ITEM-A1"),
            ("Alarm", "E.20"),
            ("Value", "52.4 V"),
            ("Ratio", "68 %"),
            ("Rate", "50 Hz"),
        )
    ):
        y = 195 + idx * 92
        draw.text((90, y), label, font=font(46), fill="#28404a")
        draw.text((570, y), value, font=font(51), fill="#b5261a" if idx == 1 else "#11282b")
    image.save(path)


def check_ocr(path):
    from rag.identifiers import extract_fault_codes, extract_models
    from services.vision.ocr_engine import PaddleOCREngine

    result = PaddleOCREngine().extract(path)
    values = {m.normalized for m in result.measurements}
    print(result.full_text)
    print(sorted(values))
    assert "ITEM-A1" in extract_models(result.full_text)
    assert "E.20" in extract_fault_codes(result.full_text)
    assert {"52.4 V", "68 %", "50 Hz"} <= values
    print("OK: OCR model, alarm and measurements")


def check_api(path: Path, url: str):
    import httpx

    key = os.getenv("CHBOT_API_KEY", "").strip()
    with httpx.Client(
        base_url=url, headers={"X-API-Key": key} if key else {}, timeout=240, trust_env=False
    ) as api:
        for question, expected in (
            ("图中告警是什么意思？", None),
            ("这是 ITEM-A2 吗？", "IMAGE_UNVERIFIED"),
        ):
            response = api.post(
                "/v1/chat/image",
                data={"question": question},
                files={"image": ("display.png", path.read_bytes(), "image/png")},
            )
            response.raise_for_status()
            data = response.json()["data"]
            print(data["skill"], data.get("error_code"), data["response"])
            assert data["skill"] == "image-diagnosis" and data.get("error_code") == expected
            if expected:
                assert data["handoff"] and not data["citations"]
            else:
                assert data["citations"] and "E.20" in data["response"]
    print("OK: verified image response and contradictory model refusal")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", help="Test the main chbot API in demo mode with vision enabled")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="chbot-screen-") as folder:
        image_path = Path(folder) / "display.png"
        display_fixture(image_path)
        if args.api:
            check_api(image_path, args.api)
        else:
            check_ocr(image_path)
