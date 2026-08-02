"""Marker integration — PDF to Markdown conversion pipeline."""

from __future__ import annotations

import logging
import os
import threading
import traceback
from pathlib import Path

from backend.config import OUTPUT_DIR
from backend.models import PdfType, TaskState, TaskStatus
from backend.utils import rewrite_image_paths, rewrite_image_paths_for_zip

log = logging.getLogger(__name__)

# Set before anything pulls in torch. The CUDA caching allocator reads this once,
# when it initialises, and expandable segments are what stop a small card from
# fragmenting its way into an out-of-memory error partway through a page.
os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

# Singleton model storage
_models: dict | None = None
_models_lock = threading.Lock()


BACKEND_HINT = (
    "Marker 2, taranmış sayfaların OCR'ı için ayrı bir inference sunucusu başlatır. "
    "Ampere veya üstü NVIDIA GPU varsa: Docker + nvidia-container-toolkit kurun. "
    "Yoksa: llama.cpp (llama-server) kurun, ya da `pip install \"marker-pdf<2\"` ile "
    "OCR'ı süreç içinde çalıştıran Marker 1'e dönün. "
    "Dijital PDF'ler bu sunucu olmadan da çevrilir."
)


OOM_HINT = (
    "GPU belleği yetmedi. Marker 1'in model seti 6GB VRAM'e sığmıyor; "
    "`TORCH_DEVICE=cpu sahaf` ile CPU'da çalıştırın (yavaş ama çalışır), "
    "ya da RECOGNITION_BATCH_SIZE gibi batch ayarlarını düşürün."
)


def _explain_failure(exc: Exception) -> str:
    """Marker's failures say nothing about how to fix them — add the missing half."""
    msg = str(exc)

    if type(exc).__name__ == "SpawnError" or "llama-server binary not found" in msg:
        return f"{msg}\n\n{BACKEND_HINT}"
    if "CUDA out of memory" in msg or "OutOfMemoryError" in type(exc).__name__:
        return f"{msg}\n\n{OOM_HINT}"
    return msg


def marker_major_version() -> int:
    """Which Marker line is installed — 1.x OCRs in-process, 2.x uses a server."""
    from importlib.metadata import PackageNotFoundError, version

    try:
        return int(version("marker-pdf").split(".", 1)[0])
    except (PackageNotFoundError, ValueError):
        return 1


def build_marker_config(pdf_type: PdfType, marker_major: int) -> dict:
    """Translate Sahaf's PDF classification into Marker settings."""
    config: dict = {"output_format": "markdown"}

    if pdf_type in (PdfType.SCANNED, PdfType.MIXED):
        # No usable text layer, so the pages have to be OCR'd. Marker 2's mode is
        # left alone — it already picks balanced on GPU and fast on CPU.
        config["force_ocr"] = True
    elif marker_major >= 2:
        # A clean digital document in fast mode never starts Marker 2's inference
        # server, so it converts with nothing else installed. Marker 1 has no modes,
        # and passing an unknown key to its ConfigParser would be pointless.
        config["mode"] = "fast"

    return config


# Marker sizes its work for a large card: on CUDA the recognition model encodes
# images in 32768-token chunks and keeps a KV cache scaled by batch size. A 6GB
# card runs out of memory partway through the first page — the weights alone take
# 3.25GB, leaving too little for that. These are the largest values that carried a
# scanned book through on a GTX 1660 Ti; without them the conversion never starts.
SMALL_GPU_VRAM_GB = 8
SMALL_GPU_SETTINGS = {
    "FOUNDATION_CHUNK_SIZE": "2048",
    "RECOGNITION_BATCH_SIZE": "1",
    "DETECTOR_BATCH_SIZE": "1",
    "LAYOUT_BATCH_SIZE": "1",
    "TABLE_REC_BATCH_SIZE": "1",
    "OCR_ERROR_BATCH_SIZE": "1",
    # Text detection runs on the whole page at once and a book-sized scan asks for
    # ~880MB in a single allocation at the stock 1400px slice. Halving the slice
    # splits that work instead of the card.
    "DETECTOR_IMAGE_CHUNK_HEIGHT": "700",
}


def tune_for_small_gpu(env: dict, vram_gb: float | None) -> dict:
    """Fill in memory settings for cards Marker's defaults do not fit on.

    Anything the caller already set is left alone — an explicit value is a
    deliberate one. Returns the keys that were added.
    """
    if vram_gb is None or vram_gb >= SMALL_GPU_VRAM_GB:
        return {}

    applied = {k: v for k, v in SMALL_GPU_SETTINGS.items() if k not in env}
    env.update(applied)
    return applied


def _detect_vram_gb() -> float | None:
    """Total VRAM of the card Marker will use, or None when there is no CUDA GPU."""
    try:
        import torch

        if not torch.cuda.is_available():
            return None
        return torch.cuda.get_device_properties(0).total_memory / 1024**3
    except Exception:  # torch missing or the driver is unhappy — treat as no GPU
        return None


def apply_gpu_tuning() -> None:
    """Set the memory environment before anything imports surya.

    surya reads these into a settings object at import time, so calling this
    afterwards would have no effect at all.
    """
    vram_gb = _detect_vram_gb()
    applied = tune_for_small_gpu(os.environ, vram_gb)
    if applied:
        log.info(
            "GPU has %.1fGB VRAM — using conservative memory settings: %s",
            vram_gb,
            ", ".join(f"{k}={v}" for k, v in applied.items()),
        )


def _get_models() -> dict:
    """Load Marker models once (thread-safe singleton)."""
    global _models
    if _models is None:
        with _models_lock:
            if _models is None:
                apply_gpu_tuning()
                log.info("Loading Marker models (first run requires download)...")
                from marker.models import create_model_dict
                _models = create_model_dict()
                log.info("Marker models ready.")
    return _models


# Peak memory grows with the number of pages Marker holds at once. On a 6GB card
# a five-page run fits and a ten-page one does not, so long documents are converted
# in runs of this size and stitched back together.
SMALL_GPU_PAGE_CHUNK = 5


def resolve_span(page_from: int, page_to: int, total_pages: int) -> tuple[int, int]:
    """The pages to convert, 1-indexed and inclusive, matching the API.

    A zero page_from or page_to means "from the start" and "to the end".
    """
    start = page_from if page_from > 0 else 1
    end = page_to if page_to > 0 else total_pages
    return start, max(end, start)


def convert_in_runs(
    start_page: int,
    end_page: int,
    chunk_size: int | None,
    run,
    on_retry=None,
) -> list[tuple[int, int, object]]:
    """Walk a page span, shrinking the run length whenever the card says no.

    `run(start, end)` converts one run and may raise; `on_retry()` is called before
    each retry so the caller can free memory. Returns (start, end, result) per run.

    A length that has proved too big is not tried again for the rest of the
    document. Going back up would hit the same wall on the next heavy page and
    throw away that run's work each time, which is what made a 27-page book take
    far longer than the pages themselves warranted.
    """
    results: list[tuple[int, int, object]] = []
    page = start_page
    size = chunk_size or (end_page - start_page + 1)

    while page <= end_page:
        end = min(page + size - 1, end_page)
        try:
            results.append((page, end, run(page, end)))
        except Exception as exc:
            if size <= 1 or not _is_out_of_memory(exc):
                raise
            # The traceback holds every frame of the failed run, and those frames
            # hold its GPU tensors. Without dropping them first the retry starts
            # with exactly as little room as the attempt that just failed.
            traceback.clear_frames(exc.__traceback__)
            size = max(1, (size + 1) // 2)  # 5 -> 3 -> 2 -> 1, not straight to 2
            if on_retry is not None:
                on_retry(page, end, size)
            continue

        page = end + 1

    return results


def _namespace_images(text: str, images: dict, prefix: str) -> tuple[str, dict]:
    """Prefix image names so pages from different runs cannot collide.

    Marker numbers images from zero within each run, so page 1 of every run would
    otherwise write over the same _page_0_Picture_0.jpeg.
    """
    renamed = {}
    for name, img in images.items():
        new_name = f"{prefix}{name}"
        text = text.replace(f"]({name})", f"]({new_name})")
        renamed[new_name] = img
    return text, renamed


def _is_out_of_memory(exc: Exception) -> bool:
    """Whether this failure is the card running out of room, not a broken PDF."""
    return "out of memory" in str(exc).lower() or "OutOfMemoryError" in type(exc).__name__


def _release_gpu_cache(models: dict | None = None) -> None:
    """Hand memory back to the driver between runs.

    Two things need releasing. surya drops its KV cache at the end of a successful
    prediction loop, so a run that died partway through leaves one behind holding
    VRAM for the rest of the process — that is what turned a single failure into
    every later run failing. And torch keeps freed blocks cached for reuse, which
    the next run cannot use because it asks for different shapes.
    """
    try:
        import gc

        import torch

        for predictor in (models or {}).values():
            foundation = getattr(predictor, "foundation_predictor", None)
            if getattr(foundation, "kv_cache", None) is not None:
                foundation.kv_cache = None

        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:  # nothing here is worth failing a conversion over
        pass


def _page_count(pdf_path: Path) -> int:
    import fitz

    with fitz.open(str(pdf_path)) as doc:
        return doc.page_count


def _extract_page_range(pdf_path: Path, page_from: int, page_to: int) -> Path:
    """Extract pages [page_from, page_to] (1-indexed inclusive) into a temp PDF."""
    import fitz
    src = fitz.open(str(pdf_path))
    dst = fitz.open()
    # page_from and page_to are 1-indexed, fitz uses 0-indexed
    start = max(page_from - 1, 0)
    end = min(page_to, len(src))  # page_to is inclusive
    dst.insert_pdf(src, from_page=start, to_page=end - 1)
    temp_path = pdf_path.parent / f"_range_{page_from}_{page_to}.pdf"
    dst.save(str(temp_path))
    dst.close()
    src.close()
    return temp_path


def convert_pdf(task: TaskState, pdf_path: Path, page_from: int = 0, page_to: int = 0) -> None:
    """Run Marker conversion in a background thread."""
    try:
        task.status = TaskStatus.CONVERTING
        task.progress = 5

        # Has to run before the marker imports below: they pull in surya, which
        # freezes its settings from the environment as it is imported.
        apply_gpu_tuning()

        from marker.config.parser import ConfigParser
        from marker.converters.pdf import PdfConverter
        from marker.output import text_from_rendered

        log.info("[%s] Loading models...", task.task_id)
        models = _get_models()
        task.progress = 20
        log.info("[%s] Models ready, starting conversion...", task.task_id)

        marker_major = marker_major_version()
        config = build_marker_config(task.pdf_type, marker_major)
        log.info("[%s] Marker %d config: %s", task.task_id, marker_major, config)

        config_parser = ConfigParser(config)

        converter = PdfConverter(
            config=config_parser.generate_config_dict(),
            artifact_dict=models,
            processor_list=config_parser.get_processors(),
            renderer=config_parser.get_renderer(),
        )

        vram_gb = _detect_vram_gb()
        chunk_size = (
            SMALL_GPU_PAGE_CHUNK if vram_gb is not None and vram_gb < SMALL_GPU_VRAM_GB else None
        )
        span_start, span_end = resolve_span(page_from, page_to, _page_count(pdf_path))
        whole_document = page_from == 0 and page_to == 0 and chunk_size is None
        if chunk_size:
            log.info(
                "[%s] Converting pages %d-%d in runs of up to %d pages",
                task.task_id, span_start, span_end, chunk_size,
            )

        task.progress = 30
        task_output_dir = OUTPUT_DIR / task.task_id / "images"
        task_output_dir.mkdir(parents=True, exist_ok=True)

        total_pages_to_do = span_end - span_start + 1

        def run(start: int, end: int) -> tuple[str, dict]:
            source = pdf_path if whole_document else _extract_page_range(pdf_path, start, end)
            try:
                log.info("[%s] Marker converting pages %d-%d...", task.task_id, start, end)
                text, _, images = text_from_rendered(converter(str(source)))
                task.progress = 30 + int(50 * (end - span_start + 1) / total_pages_to_do)
                return text, images
            finally:
                if not whole_document:
                    source.unlink(missing_ok=True)
                    _release_gpu_cache(models)

        def on_retry(start: int, end: int, next_size: int) -> None:
            log.warning(
                "[%s] Pages %d-%d ran out of memory, dropping to %d-page runs",
                task.task_id, start, end, next_size,
            )
            _release_gpu_cache(models)

        runs = convert_in_runs(span_start, span_end, chunk_size, run, on_retry)

        parts: list[str] = []
        image_names: list[str] = []
        for start, _end, result in runs:
            text, images = result
            if len(runs) > 1:
                text, images = _namespace_images(text, images, f"p{start}_")

            for img_name, img in images.items():
                img.save(str(task_output_dir / img_name))
                image_names.append(img_name)

            parts.append(text)

        text = "\n\n".join(parts)
        log.info("[%s] Conversion done, writing outputs...", task.task_id)

        # Rewrite image paths for web display
        markdown = rewrite_image_paths(text, task.task_id)

        # Save markdown file
        md_path = OUTPUT_DIR / task.task_id / "output.md"
        md_path.write_text(markdown, encoding="utf-8")

        # Also save ZIP-friendly version
        zip_md = rewrite_image_paths_for_zip(text)
        zip_md_path = OUTPUT_DIR / task.task_id / "output_zip.md"
        zip_md_path.write_text(zip_md, encoding="utf-8")

        task.markdown = markdown
        task.images = image_names
        task.progress = 100
        task.status = TaskStatus.COMPLETED
        log.info("[%s] Task completed successfully.", task.task_id)

    except Exception as e:
        log.error("[%s] Conversion failed: %s", task.task_id, e, exc_info=True)
        task.status = TaskStatus.FAILED
        task.error = _explain_failure(e)
