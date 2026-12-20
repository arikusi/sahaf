"""Light engine — PyMuPDF text layer plus Tesseract OCR, no GPU and no torch.

Marker gives the best Markdown, but its models want a CUDA card and several GB of
RAM. On an older laptop that turns a scanned book into a multi-day job. This engine
reads the text layer straight from digital pages and sends only the scanned ones
through Tesseract, one page at a time, so memory stays flat and a page of a scanned
book takes a couple of seconds on a plain CPU.

It trades layout fidelity for that: headings, tables and figures come out as plain
paragraphs. Every page is preceded by a `<!-- page N -->` marker, so text can always
be traced back to the PDF page it came from.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import re
import shutil
from pathlib import Path

from backend.config import OUTPUT_DIR
from backend.models import TaskState, TaskStatus

log = logging.getLogger(__name__)

ENGINES = ("auto", "marker", "light")
DEFAULT_OCR_LANG = "tur+eng"
DEFAULT_OCR_DPI = 300

TESSERACT_HINT = (
    "Taranmış sayfalar için Tesseract gerekli ama bulunamadı. "
    "Tesseract'ı kurun (Windows: `winget install UB-Mannheim.TesseractOCR`, "
    "Arch: `pacman -S tesseract tesseract-data-tur`) ve dil dosyalarının klasörünü "
    "SAHAF_TESSDATA ya da TESSDATA_PREFIX ile gösterin."
)

# Common install locations, tried when tesseract is not on PATH. The Windows
# installer does not add itself to PATH, which is the usual reason OCR "is missing".
_TESSERACT_CANDIDATES = (
    r"C:\Program Files\Tesseract-OCR",
    r"C:\Program Files (x86)\Tesseract-OCR",
)


def marker_installed() -> bool:
    return importlib.util.find_spec("marker") is not None


def pick_engine(env: dict | None = None, has_marker: bool | None = None) -> str:
    """Which engine converts PDFs: SAHAF_ENGINE, or Marker when it is installed."""
    env = os.environ if env is None else env
    choice = env.get("SAHAF_ENGINE", "auto").strip().lower() or "auto"
    if choice not in ENGINES:
        log.warning("Unknown SAHAF_ENGINE=%r, falling back to auto", choice)
        choice = "auto"
    if choice != "auto":
        return choice
    if has_marker is None:
        has_marker = marker_installed()
    return "marker" if has_marker else "light"


def ensure_tesseract_on_path() -> bool:
    """Make the tesseract binary findable; True when it is."""
    if shutil.which("tesseract"):
        return True
    for folder in _TESSERACT_CANDIDATES:
        if (Path(folder) / "tesseract.exe").is_file():
            os.environ["PATH"] = folder + os.pathsep + os.environ.get("PATH", "")
            return True
    return False


def ocr_settings(env: dict | None = None) -> dict:
    """Tesseract options from the environment."""
    env = os.environ if env is None else env
    try:
        dpi = int(env.get("SAHAF_OCR_DPI", DEFAULT_OCR_DPI))
    except ValueError:
        dpi = DEFAULT_OCR_DPI
    return {
        "language": env.get("SAHAF_OCR_LANG", DEFAULT_OCR_LANG),
        "dpi": dpi,
        "tessdata": env.get("SAHAF_TESSDATA") or env.get("TESSDATA_PREFIX") or None,
    }


def page_marker(page_number: int, ocr: bool) -> str:
    return f"<!-- page {page_number}{' · ocr' if ocr else ''} -->"


_HYPHEN_BREAK = re.compile(r"(\w)-$")


def join_lines(lines: list[str]) -> str:
    """Reflow the lines of one text block into a single paragraph.

    A word split with a hyphen at the end of a line is glued back together when the
    next line carries on in lower case ("tablet-" + "lerin" -> "tabletlerin"); an
    upper-case continuation keeps its hyphen, since that is usually a real compound.
    """
    out = ""
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if not out:
            out = line
        elif _HYPHEN_BREAK.search(out) and line[0].islower():
            out = out[:-1] + line
        else:
            out = f"{out} {line}"
    return out


def blocks_to_markdown(blocks: list) -> str:
    """Turn PyMuPDF text blocks into paragraphs separated by blank lines.

    Blocks are the tuples `page.get_text("blocks")` returns:
    (x0, y0, x1, y1, text, block_no, block_type), where type 1 is an image.
    """
    paragraphs = []
    for block in blocks:
        if len(block) > 6 and block[6] != 0:
            continue
        paragraph = join_lines(block[4].splitlines())
        if paragraph:
            paragraphs.append(paragraph)
    return "\n\n".join(paragraphs)


def convert_page(page, ocr_options: dict) -> tuple[str, bool]:
    """Markdown for one page, and whether it had to be OCR'd."""
    from backend.classifier import is_digital_page

    if is_digital_page(page):
        return blocks_to_markdown(page.get_text("blocks", sort=True)), False

    textpage = page.get_textpage_ocr(full=True, **ocr_options)
    return blocks_to_markdown(page.get_text("blocks", sort=True, textpage=textpage)), True


def convert_range(
    pdf_path: Path,
    page_from: int = 0,
    page_to: int = 0,
    on_page=None,
    env: dict | None = None,
) -> str:
    """Convert pages [page_from, page_to] (1-indexed, 0 = start/end) to Markdown.

    `on_page(done, total, page_number)` is called after every page.
    """
    import pymupdf

    from backend.converter import resolve_span

    options = ocr_settings(env)
    ensure_tesseract_on_path()
    parts: list[str] = []

    with pymupdf.open(str(pdf_path)) as doc:
        start, end = resolve_span(page_from, page_to, doc.page_count)
        end = min(end, doc.page_count)
        total = end - start + 1

        for done, number in enumerate(range(start, end + 1), 1):
            page = doc[number - 1]
            try:
                text, ocr = convert_page(page, options)
            except RuntimeError as exc:
                # PyMuPDF raises a bare RuntimeError when it cannot run Tesseract
                # or find the language data, and says nothing about the fix.
                raise RuntimeError(f"{exc}\n\n{TESSERACT_HINT}") from exc

            parts.append(f"{page_marker(number, ocr)}\n\n{text}".rstrip())
            if on_page is not None:
                on_page(done, total, number)

    return "\n\n".join(parts) + "\n"


def convert_pdf_light(
    task: TaskState, pdf_path: Path, page_from: int = 0, page_to: int = 0
) -> None:
    """Background-thread entry point, the light counterpart of convert_pdf."""
    try:
        task.status = TaskStatus.CONVERTING
        task.progress = 5

        def on_page(done: int, total: int, number: int) -> None:
            task.progress = 5 + int(90 * done / total)
            log.info("[%s] %d/%d pages (PDF page %d)", task.task_id, done, total, number)

        markdown = convert_range(pdf_path, page_from, page_to, on_page)

        task_dir = OUTPUT_DIR / task.task_id
        (task_dir / "images").mkdir(parents=True, exist_ok=True)
        # No images in this engine, so the web and ZIP versions are the same text.
        (task_dir / "output.md").write_text(markdown, encoding="utf-8")
        (task_dir / "output_zip.md").write_text(markdown, encoding="utf-8")

        task.markdown = markdown
        task.images = []
        task.progress = 100
        task.status = TaskStatus.COMPLETED
        log.info("[%s] Light conversion completed.", task.task_id)

    except Exception as e:
        log.error("[%s] Light conversion failed: %s", task.task_id, e, exc_info=True)
        task.status = TaskStatus.FAILED
        task.error = str(e)


def main(argv: list[str] | None = None) -> None:
    """Command line: `python -m backend.light_converter book.pdf --from 373 --to 386`."""
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Convert a PDF page range with the light engine.")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--from", dest="page_from", type=int, default=0)
    parser.add_argument("--to", dest="page_to", type=int, default=0)
    parser.add_argument("-o", "--output", type=Path, help="Markdown file (default: stdout)")
    args = parser.parse_args(argv)

    def on_page(done: int, total: int, number: int) -> None:
        print(f"{done}/{total} sayfa bitti (PDF s. {number})", file=sys.stderr, flush=True)

    markdown = convert_range(args.pdf, args.page_from, args.page_to, on_page)
    if args.output:
        args.output.write_text(markdown, encoding="utf-8")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdout.write(markdown)


if __name__ == "__main__":
    main()
