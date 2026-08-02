"""Walking a page span in runs a small card can hold."""

import pytest

from backend.converter import _namespace_images, convert_in_runs, resolve_span


class OutOfMemory(RuntimeError):
    def __init__(self):
        super().__init__("CUDA out of memory. Tried to allocate 216.00 MiB.")


def spans(runs):
    return [(start, end) for start, end, _ in runs]


def test_resolve_span_defaults_to_the_whole_document():
    assert resolve_span(0, 0, 27) == (1, 27)


def test_resolve_span_keeps_an_explicit_range():
    assert resolve_span(5, 9, 27) == (5, 9)


def test_resolve_span_reads_to_the_end():
    assert resolve_span(24, 0, 27) == (24, 27)


def test_no_chunking_is_a_single_run():
    runs = convert_in_runs(1, 27, None, lambda s, e: "text")
    assert spans(runs) == [(1, 27)]


def test_span_is_walked_in_fixed_runs_when_nothing_fails():
    runs = convert_in_runs(1, 12, 5, lambda s, e: "text")
    assert spans(runs) == [(1, 5), (6, 10), (11, 12)]


def test_runs_carry_their_results():
    runs = convert_in_runs(1, 4, 2, lambda s, e: f"pages {s}-{e}")
    assert runs == [(1, 2, "pages 1-2"), (3, 4, "pages 3-4")]


def test_a_run_that_does_not_fit_is_retried_smaller():
    def run(start, end):
        if (start, end) == (6, 10):
            raise OutOfMemory()
        return "text"

    runs = convert_in_runs(1, 12, 5, run)
    assert spans(runs) == [(1, 5), (6, 8), (9, 11), (12, 12)]


def test_the_smaller_length_sticks_for_the_rest_of_the_document():
    # Only the second run is heavy, but going back up to five pages would hit the
    # same wall on the next heavy page and throw that run's work away again.
    attempted = []

    def run(start, end):
        attempted.append((start, end))
        if (start, end) == (6, 10):
            raise OutOfMemory()
        return "text"

    convert_in_runs(1, 20, 5, run)
    assert attempted == [(1, 5), (6, 10), (6, 8), (9, 11), (12, 14), (15, 17), (18, 20)]


def test_it_keeps_halving_while_runs_keep_failing():
    def run(start, end):
        if end - start + 1 > 1:
            raise OutOfMemory()
        return "text"

    runs = convert_in_runs(1, 3, 4, run)
    assert spans(runs) == [(1, 1), (2, 2), (3, 3)]


def test_a_single_page_that_will_not_fit_is_a_real_failure():
    with pytest.raises(OutOfMemory):
        convert_in_runs(1, 3, 1, lambda s, e: (_ for _ in ()).throw(OutOfMemory()))


def test_other_failures_are_not_retried():
    attempted = []

    def run(start, end):
        attempted.append((start, end))
        raise ValueError("broken page")

    with pytest.raises(ValueError):
        convert_in_runs(1, 10, 5, run)
    assert attempted == [(1, 5)]


def test_on_retry_is_told_what_shrank():
    seen = []

    def run(start, end):
        if (start, end) == (1, 4):
            raise OutOfMemory()
        return "text"

    convert_in_runs(1, 4, 4, run, on_retry=lambda s, e, size: seen.append((s, e, size)))
    assert seen == [(1, 4, 2)]


def test_image_names_are_namespaced_per_run():
    text = "![](_page_0_Picture_0.jpeg) and ![](_page_1_Figure_2.jpeg)"
    images = {"_page_0_Picture_0.jpeg": "img-a", "_page_1_Figure_2.jpeg": "img-b"}

    new_text, renamed = _namespace_images(text, images, "p6_")

    assert "](p6__page_0_Picture_0.jpeg)" in new_text
    assert set(renamed) == {"p6__page_0_Picture_0.jpeg", "p6__page_1_Figure_2.jpeg"}
    assert renamed["p6__page_0_Picture_0.jpeg"] == "img-a"


def test_namespacing_leaves_other_links_alone():
    text = "![](_page_0_Picture_0.jpeg) [kaynak](https://example.com/_page_0_Picture_0.jpeg.html)"
    new_text, _ = _namespace_images(text, {"_page_0_Picture_0.jpeg": "img"}, "p1_")

    assert new_text.count("p1__page_0_Picture_0.jpeg") == 1
