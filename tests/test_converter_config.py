"""Marker settings derived from Sahaf's PDF classification.

Both Marker lines are supported: 1.x OCRs in-process, 2.x serves its OCR model
from a separate inference server and understands conversion modes.
"""

import pytest

from backend.converter import build_marker_config
from backend.models import PdfType


@pytest.mark.parametrize("pdf_type", [PdfType.SCANNED, PdfType.MIXED])
@pytest.mark.parametrize("major", [1, 2])
def test_pages_without_a_text_layer_force_ocr(pdf_type, major):
    config = build_marker_config(pdf_type, major)

    assert config["force_ocr"] is True
    # Mode is Marker 2's own device-aware choice — balanced on GPU, fast on CPU.
    assert "mode" not in config


def test_digital_pdfs_avoid_the_marker2_inference_server():
    config = build_marker_config(PdfType.DIGITAL, 2)

    assert config["mode"] == "fast"
    assert "force_ocr" not in config


def test_marker1_gets_no_mode_key():
    config = build_marker_config(PdfType.DIGITAL, 1)

    assert config == {"output_format": "markdown"}


def test_output_format_is_always_markdown():
    for pdf_type in PdfType:
        for major in (1, 2):
            assert build_marker_config(pdf_type, major)["output_format"] == "markdown"
