"""Telling an out-of-memory failure apart from a broken document."""

from backend.converter import _is_out_of_memory


class OutOfMemoryError(Exception):
    """Stands in for torch.cuda.OutOfMemoryError."""


def test_cuda_oom_message_is_recognised():
    assert _is_out_of_memory(RuntimeError("CUDA out of memory. Tried to allocate 216.00 MiB."))


def test_torch_exception_type_is_recognised():
    assert _is_out_of_memory(OutOfMemoryError("allocation failed"))


def test_host_oom_message_is_recognised():
    assert _is_out_of_memory(RuntimeError("[enforce fail] Out of memory"))


def test_a_broken_pdf_is_not_retried():
    assert not _is_out_of_memory(ValueError("cannot open broken document"))
    assert not _is_out_of_memory(KeyError("page 4"))
