"""Tests para la generación de códigos QR."""

import base64
import re
from importlib.metadata import version
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from application.qr_code import generate_qr_code

pytestmark = pytest.mark.no_pg

PNG_DATA_URI_PREFIX = "data:image/png;base64,"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
REQUIREMENTS = Path(__file__).resolve().parents[1] / "requirements.txt"


def _pinned_qrcode_version() -> str:
    """Lee la versión de qrcode fijada en requirements.txt."""
    for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines():
        match = re.match(r"\s*qrcode(?:\[[^\]]+\])?==([^\s;]+)", line)
        if match:
            return match.group(1)
    raise AssertionError("requirements.txt no fija una versión de qrcode")


def test_qrcode_matches_requirements_pin():
    """La prueba de PNG se ejecuta con la versión de qrcode fijada en requirements.txt."""
    assert version("qrcode") == _pinned_qrcode_version()


def test_generate_qr_code_returns_valid_png():
    """generate_qr_code produce un data URI con un PNG real y decodificable."""
    data_uri = generate_qr_code("https://example.com/b/demo")
    assert data_uri.startswith(PNG_DATA_URI_PREFIX)

    png_bytes = base64.b64decode(data_uri[len(PNG_DATA_URI_PREFIX) :])
    assert png_bytes.startswith(PNG_SIGNATURE)

    with Image.open(BytesIO(png_bytes)) as image:
        assert image.format == "PNG"
        image.verify()
