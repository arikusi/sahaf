"""Light engine: engine choice, paragraph reflow, page markers, digital extraction.

None of these reach Tesseract — the OCR path needs the binary and language data,
which CI does not install.
"""

import pymupdf
import pytest

from backend.light_converter import (
    DEFAULT_OCR_DPI,
    blocks_to_markdown,
    convert_range,
    drop_running_headers,
    is_noise,
    join_lines,
    merge_broken_paragraphs,
    ocr_settings,
    ocr_workers,
    page_marker,
    pick_engine,
)


@pytest.mark.parametrize(
    ("env", "has_marker", "expected"),
    [
        ({}, True, "marker"),
        ({}, False, "light"),
        ({"SAHAF_ENGINE": "light"}, True, "light"),
        ({"SAHAF_ENGINE": "marker"}, False, "marker"),
        ({"SAHAF_ENGINE": " LIGHT "}, True, "light"),
        ({"SAHAF_ENGINE": "nonsense"}, False, "light"),
        ({"SAHAF_ENGINE": ""}, True, "marker"),
    ],
)
def test_pick_engine(env, has_marker, expected):
    assert pick_engine(env, has_marker) == expected


def test_join_lines_reflows_a_justified_block():
    assert join_lines(["karşımıza", "sudaki", "çözünürlükleri", "az,"]) == (
        "karşımıza sudaki çözünürlükleri az,"
    )


def test_join_lines_glues_a_hyphenated_word():
    assert join_lines(["tablet-", "lerin basımı"]) == "tabletlerin basımı"


def test_join_lines_keeps_hyphen_before_capital():
    assert join_lines(["Noyes-", "Whitney denklemi"]) == "Noyes- Whitney denklemi"


def test_join_lines_strips_margin_bars():
    assert join_lines(["| Öğütme, genel olarak", "küçültme yöntemidir. |"]) == (
        "Öğütme, genel olarak küçültme yöntemidir."
    )


def test_join_lines_skips_blank_lines():
    assert join_lines(["", "  bir  ", "", "iki"]) == "bir iki"


def test_blocks_to_markdown_drops_image_blocks():
    blocks = [
        (0, 0, 1, 1, "Birinci\nparagraf\n", 0, 0),
        (0, 0, 1, 1, "<image>", 1, 1),
        (0, 0, 1, 1, "İkinci paragraf\n", 2, 0),
        (0, 0, 1, 1, "   \n", 3, 0),
    ]
    assert blocks_to_markdown(blocks) == "Birinci paragraf\n\nİkinci paragraf"


def test_page_marker():
    assert page_marker(373, ocr=True) == "<!-- page 373 · ocr -->"
    assert page_marker(5, ocr=False) == "<!-- page 5 -->"


def test_ocr_settings_defaults_and_overrides():
    assert ocr_settings({}) == {"language": "tur+eng", "dpi": DEFAULT_OCR_DPI, "tessdata": None}
    custom = ocr_settings(
        {"SAHAF_OCR_LANG": "eng", "SAHAF_OCR_DPI": "200", "SAHAF_TESSDATA": "/data"}
    )
    assert custom == {"language": "eng", "dpi": 200, "tessdata": "/data"}
    assert ocr_settings({"SAHAF_OCR_DPI": "high"})["dpi"] == DEFAULT_OCR_DPI
    assert ocr_settings({"TESSDATA_PREFIX": "/prefix"})["tessdata"] == "/prefix"


@pytest.fixture
def digital_pdf(tmp_path):
    path = tmp_path / "digital.pdf"
    doc = pymupdf.open()
    for n in range(1, 4):
        page = doc.new_page()
        body = (
            f"Sayfa {n} metni. Bu sayfa dijital bir metin katmanina sahiptir ve "
            "siniflandirici icin yeterince uzundur."
        )
        page.insert_textbox(pymupdf.Rect(72, 72, 520, 400), body)
    doc.save(str(path))
    doc.close()
    return path


@pytest.mark.parametrize("workers", ["1", "2"])
def test_convert_range_marks_every_page(digital_pdf, workers):
    markdown = convert_range(digital_pdf, env={"SAHAF_OCR_WORKERS": workers})

    assert markdown.count("<!-- page ") == 3
    assert "· ocr" not in markdown
    assert markdown.index("<!-- page 1 -->") < markdown.index("Sayfa 1 metni")
    assert markdown.index("Sayfa 1 metni") < markdown.index("<!-- page 2 -->")


def test_convert_range_honours_the_page_span(digital_pdf):
    seen = []
    markdown = convert_range(
        digital_pdf, 2, 3, on_page=lambda *a: seen.append(a), env={"SAHAF_OCR_WORKERS": "2"}
    )

    assert "<!-- page 1 -->" not in markdown
    assert "Sayfa 2 metni" in markdown and "Sayfa 3 metni" in markdown
    assert seen == [(1, 2, 2), (2, 2, 3)]


def test_convert_range_clamps_past_the_last_page(digital_pdf):
    markdown = convert_range(digital_pdf, 3, 99, env={})

    assert markdown.count("<!-- page ") == 1


@pytest.mark.parametrize("text", ["@ @ & &", "m", "|", "— .", "“ ”"])
def test_is_noise_catches_ocr_debris(text):
    assert is_noise(text)


@pytest.mark.parametrize("text", ["349", "GİRİŞ", "Bölüm 26", "1. Basit tablet", "pH 7,4"])
def test_is_noise_keeps_real_text(text):
    assert not is_noise(text)


def test_merge_rejoins_a_split_sentence():
    merged = merge_broken_paragraphs(["bir bardak su ile", "alınabilecek bir tablet.", "Yeni"])
    assert merged == ["bir bardak su ile alınabilecek bir tablet.", "Yeni"]


def test_merge_leaves_finished_sentences_and_page_numbers():
    paragraphs = ["Birinci cümle.", "ikinci paragraf", "349", "devamı"]
    assert merge_broken_paragraphs(paragraphs) == paragraphs


def test_merge_glues_a_word_split_across_blocks():
    assert merge_broken_paragraphs(["Ecza-", "cılıkta kullanılan"]) == ["Eczacılıkta kullanılan"]


def test_drop_running_headers_removes_the_book_title():
    header = "Farmasötik Teknoloji -Temel Konular ve Dozaj Şekilleri-"
    pages = [
        [header, "metin bir"],
        ["Tabletler 351", "metin iki"],
        [header, "metin üç"],
        ["Tabletler 353", "metin dört"],
        [header, "metin beş"],
        ["Tabletler 355", "metin altı"],
    ]
    cleaned = drop_running_headers(pages)
    assert cleaned == [
        ["metin bir"],
        ["351", "metin iki"],
        ["metin üç"],
        ["353", "metin dört"],
        ["metin beş"],
        ["355", "metin altı"],
    ]


def test_drop_running_headers_needs_enough_pages():
    pages = [["Başlık", "a"], ["Başlık", "b"]]
    assert drop_running_headers(pages) == pages


def test_drop_running_headers_keeps_long_paragraphs():
    long = "uzun " * 30
    pages = [[long], [long], [long], [long]]
    assert drop_running_headers(pages) == pages


def test_ocr_workers():
    assert ocr_workers({"SAHAF_OCR_WORKERS": "3"}) == 3
    assert ocr_workers({"SAHAF_OCR_WORKERS": "0"}) == 1
    assert ocr_workers({"SAHAF_OCR_WORKERS": "many"}) >= 1
    assert ocr_workers({}) >= 1
