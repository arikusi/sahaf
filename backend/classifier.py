"""PyMuPDF ile PDF sınıflandırma: digital / scanned / mixed."""

from pathlib import Path

import pymupdf

from backend.config import IMAGE_COVERAGE_THRESHOLD, MIN_TEXT_LENGTH
from backend.models import PdfType


def is_digital_page(page) -> bool:
    """Whether a page carries a usable text layer, as opposed to being a scan."""
    text = page.get_text().strip()
    has_text = len(text) >= MIN_TEXT_LENGTH

    page_area = abs(page.rect.width * page.rect.height)
    image_area = 0.0
    if page_area > 0:
        for img in page.get_images(full=True):
            xref = img[0]
            try:
                for rect in page.get_image_rects(xref):
                    image_area += abs(rect.width * rect.height)
            except Exception:
                pass
        coverage = image_area / page_area
    else:
        coverage = 0.0

    return has_text and coverage < IMAGE_COVERAGE_THRESHOLD


def classify_pdf(pdf_path: Path) -> tuple[PdfType, int]:
    """Classify a PDF as digital, scanned, or mixed.

    Returns (pdf_type, page_count).
    """
    doc = pymupdf.open(str(pdf_path))
    page_count = len(doc)

    if page_count == 0:
        doc.close()
        return PdfType.UNKNOWN, 0

    digital_pages = 0
    scanned_pages = 0

    for page in doc:
        if is_digital_page(page):
            digital_pages += 1
        else:
            scanned_pages += 1

    doc.close()

    if digital_pages > 0 and scanned_pages == 0:
        pdf_type = PdfType.DIGITAL
    elif scanned_pages > 0 and digital_pages == 0:
        pdf_type = PdfType.SCANNED
    elif digital_pages > 0 and scanned_pages > 0:
        pdf_type = PdfType.MIXED
    else:
        pdf_type = PdfType.UNKNOWN

    return pdf_type, page_count
