"""Splitting a page span into runs a small card can hold."""

from backend.converter import _namespace_images, plan_page_chunks


def test_whole_document_in_one_run_when_chunking_is_off():
    assert plan_page_chunks(0, 0, 27, None) == [(1, 27)]


def test_explicit_range_is_respected():
    assert plan_page_chunks(5, 9, 27, None) == [(5, 9)]


def test_span_shorter_than_the_chunk_stays_whole():
    assert plan_page_chunks(0, 0, 4, 5) == [(1, 4)]
    assert plan_page_chunks(1, 5, 27, 5) == [(1, 5)]


def test_long_span_is_split():
    assert plan_page_chunks(0, 0, 12, 5) == [(1, 5), (6, 10), (11, 12)]


def test_split_starts_at_the_requested_page():
    assert plan_page_chunks(10, 21, 100, 5) == [(10, 14), (15, 19), (20, 21)]


def test_chunks_cover_the_span_exactly():
    chunks = plan_page_chunks(3, 20, 50, 4)

    assert chunks[0][0] == 3
    assert chunks[-1][1] == 20
    for (_, prev_end), (next_start, _) in zip(chunks[:-1], chunks[1:], strict=True):
        assert next_start == prev_end + 1


def test_zero_page_to_reads_to_the_end():
    assert plan_page_chunks(24, 0, 27, 5) == [(24, 27)]


def test_image_names_are_namespaced_per_run():
    text = "![](_page_0_Picture_0.jpeg) and ![](_page_1_Figure_2.jpeg)"
    images = {"_page_0_Picture_0.jpeg": "img-a", "_page_1_Figure_2.jpeg": "img-b"}

    new_text, renamed = _namespace_images(text, images, "p6_")

    assert "](p6__page_0_Picture_0.jpeg)" in new_text
    assert "](p6__page_1_Figure_2.jpeg)" in new_text
    assert set(renamed) == {"p6__page_0_Picture_0.jpeg", "p6__page_1_Figure_2.jpeg"}
    assert renamed["p6__page_0_Picture_0.jpeg"] == "img-a"


def test_namespacing_leaves_other_links_alone():
    text = "![](_page_0_Picture_0.jpeg) [kaynak](https://example.com/_page_0_Picture_0.jpeg.html)"
    new_text, _ = _namespace_images(text, {"_page_0_Picture_0.jpeg": "img"}, "p1_")

    assert new_text.count("p1__page_0_Picture_0.jpeg") == 1
