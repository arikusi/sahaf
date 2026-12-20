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


def _clean_line(line: str) -> str:
    """Strip a line, and the stray bars OCR reads from rules and margin lines."""
    return line.strip().strip("|¦").strip()


def join_lines(lines: list[str]) -> str:
    """Reflow the lines of one text block into a single paragraph.

    A word split with a hyphen at the end of a line is glued back together when the
    next line carries on in lower case ("tablet-" + "lerin" -> "tabletlerin"); an
    upper-case continuation keeps its hyphen, since that is usually a real compound.
    """
    out = ""
    for raw in lines:
        line = _clean_line(raw)
        if not line:
            continue
        out = _glue(out, line)
    return out


def _glue(left: str, right: str) -> str:
    if not left:
        return right
    if _HYPHEN_BREAK.search(left) and right[0].islower():
        return left[:-1] + right
    return f"{left} {right}"


def is_noise(paragraph: str) -> bool:
    """OCR debris: a figure read as "@ @ & &", a lone letter from a rule or a margin.

    Bare numbers are kept — they are usually the printed page number, which is how a
    reader matches the text against the book.
    """
    alnum = sum(ch.isalnum() for ch in paragraph)
    if paragraph.strip().isdigit():
        return False
    return alnum < 2 or alnum / len(paragraph) < 0.4


_SENTENCE_END = re.compile(r"[.!?:;)\]»\"”']$")


def merge_broken_paragraphs(paragraphs: list[str]) -> list[str]:
    """Rejoin a sentence that OCR split into two blocks.

    When a paragraph stops without closing punctuation and the next one starts in
    lower case, they are one sentence ("... bir bardak su ile" + "alınabilecek ...").
    """
    merged: list[str] = []
    for paragraph in paragraphs:
        if (
            merged
            and not _SENTENCE_END.search(merged[-1])
            and not merged[-1].isdigit()
            and paragraph[0].islower()
        ):
            merged[-1] = _glue(merged[-1], paragraph)
        else:
            merged.append(paragraph)
    return merged


def block_paragraphs(blocks: list) -> list[str]:
    """Clean paragraphs from PyMuPDF text blocks, one per block.

    Blocks are the tuples `page.get_text("blocks")` returns:
    (x0, y0, x1, y1, text, block_no, block_type), where type 1 is an image.
    """
    paragraphs = []
    for block in blocks:
        if len(block) > 6 and block[6] != 0:
            continue
        paragraph = join_lines(block[4].splitlines())
        if paragraph and not is_noise(paragraph):
            paragraphs.append(paragraph)
    return paragraphs


def blocks_to_markdown(blocks: list) -> str:
    """Turn PyMuPDF text blocks into paragraphs separated by blank lines."""
    return "\n\n".join(merge_broken_paragraphs(block_paragraphs(blocks)))


def _normalise(paragraph: str) -> str:
    return re.sub(r"[\W\d_]+", " ", paragraph.lower()).strip()


RUNNING_HEADER_MAX_CHARS = 90
RUNNING_HEADER_MIN_PAGES = 3
RUNNING_HEADER_MIN_SHARE = 0.25


def drop_running_headers(pages: list[list[str]]) -> list[list[str]]:
    """Remove the book title or chapter name printed at the top of every page.

    A short paragraph that comes back on at least three pages, and a quarter of the
    span, is a running header or footer rather than content. Digits are ignored when
    comparing, so "Tabletler 351" and "Tabletler 353" count as the same line, and they
    are what is left behind when the header is removed.
    """
    if len(pages) < RUNNING_HEADER_MIN_PAGES:
        return pages

    seen: dict[str, int] = {}
    for paragraphs in pages:
        for key in {_normalise(p) for p in paragraphs if len(p) <= RUNNING_HEADER_MAX_CHARS}:
            if key:
                seen[key] = seen.get(key, 0) + 1

    threshold = max(RUNNING_HEADER_MIN_PAGES, RUNNING_HEADER_MIN_SHARE * len(pages))
    repeated = {key for key, count in seen.items() if count >= threshold}
    if not repeated:
        return pages

    def keep(paragraph: str) -> str | None:
        if len(paragraph) > RUNNING_HEADER_MAX_CHARS or _normalise(paragraph) not in repeated:
            return paragraph
        # A header often carries the printed page number ("354 Farmasötik Teknoloji").
        # The title goes, the number stays: it is how the text is matched to the book.
        return " ".join(re.findall(r"\d+", paragraph)) or None

    return [[kept for p in paragraphs if (kept := keep(p))] for paragraphs in pages]


def convert_page(page, ocr_options: dict) -> tuple[list[str], bool]:
    """Paragraphs of one page, and whether it had to be OCR'd."""
    from backend.classifier import is_digital_page

    if is_digital_page(page):
        return block_paragraphs(page.get_text("blocks", sort=True)), False

    try:
        textpage = page.get_textpage_ocr(full=True, **ocr_options)
    except RuntimeError as exc:
        # PyMuPDF raises a bare RuntimeError when it cannot run Tesseract or find
        # the language data, and says nothing about the fix.
        raise RuntimeError(f"{exc}\n\n{TESSERACT_HINT}") from exc
    return block_paragraphs(page.get_text("blocks", sort=True, textpage=textpage)), True


# Each worker process opens the PDF once and keeps it for every page it is handed.
_worker_doc = None
_worker_options: dict = {}


def _init_worker(pdf_path: str, options: dict) -> None:
    global _worker_doc, _worker_options
    import pymupdf

    _worker_doc = pymupdf.open(pdf_path)
    _worker_options = options


def _convert_in_worker(number: int) -> tuple[list[str], bool]:
    return convert_page(_worker_doc[number - 1], _worker_options)


def ocr_workers(env: dict | None = None) -> int:
    """How many pages to OCR at once.

    Tesseract already threads within a page, but not well enough to fill the CPU:
    on a 2-core/4-thread laptop two processes cut the time per page by about 40%,
    and a third or fourth added nothing. So the default is half the logical CPUs.
    """
    env = os.environ if env is None else env
    try:
        return max(1, int(env["SAHAF_OCR_WORKERS"]))
    except (KeyError, ValueError):
        return max(1, (os.cpu_count() or 2) // 2)


def convert_range(
    pdf_path: Path,
    page_from: int = 0,
    page_to: int = 0,
    on_page=None,
    env: dict | None = None,
) -> str:
    """Convert pages [page_from, page_to] (1-indexed, 0 = start/end) to Markdown.

    `on_page(done, total, page_number)` is called after every page, in page order.
    """
    import pymupdf

    from backend.converter import resolve_span

    options = ocr_settings(env)
    ensure_tesseract_on_path()

    with pymupdf.open(str(pdf_path)) as doc:
        start, end = resolve_span(page_from, page_to, doc.page_count)
        end = min(end, doc.page_count)
        numbers = list(range(start, end + 1))
        workers = min(ocr_workers(env), len(numbers))

        results: list[tuple[list[str], bool]] = []
        if workers <= 1:
            for done, number in enumerate(numbers, 1):
                results.append(convert_page(doc[number - 1], options))
                if on_page is not None:
                    on_page(done, len(numbers), number)
        else:
            from concurrent.futures import ProcessPoolExecutor

            with ProcessPoolExecutor(
                workers, initializer=_init_worker, initargs=(str(pdf_path), options)
            ) as pool:
                for done, (number, result) in enumerate(
                    zip(numbers, pool.map(_convert_in_worker, numbers), strict=True), 1
                ):
                    results.append(result)
                    if on_page is not None:
                        on_page(done, len(numbers), number)

    # Headers go first: merged into the sentence below them they no longer repeat.
    pages = [
        merge_broken_paragraphs(paragraphs)
        for paragraphs in drop_running_headers([paragraphs for paragraphs, _ in results])
    ]
    parts = [
        f"{page_marker(number, ocr)}\n\n" + "\n\n".join(paragraphs)
        for number, paragraphs, (_, ocr) in zip(numbers, pages, results, strict=True)
    ]
    return "\n\n".join(part.rstrip() for part in parts) + "\n"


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
