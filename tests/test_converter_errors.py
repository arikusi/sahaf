"""Marker's inference-server failures should tell the user what to install."""

from backend.converter import BACKEND_HINT, OOM_HINT, _explain_failure


class SpawnError(Exception):
    """Stands in for surya.inference.backends.spawn.SpawnError."""


def test_spawn_error_gets_the_backend_hint():
    exc = SpawnError("docker run failed: unknown or invalid runtime name: nvidia")
    explained = _explain_failure(exc)

    assert "docker run failed" in explained
    assert BACKEND_HINT in explained


def test_missing_llama_server_gets_the_backend_hint():
    exc = RuntimeError("llama-server binary not found. Install with: ...")
    assert BACKEND_HINT in _explain_failure(exc)


def test_cuda_oom_suggests_the_cpu_fallback():
    exc = RuntimeError("CUDA out of memory. Tried to allocate 74.00 MiB.")
    explained = _explain_failure(exc)

    assert OOM_HINT in explained
    assert BACKEND_HINT not in explained


def test_unrelated_failures_are_passed_through():
    exc = ValueError("page 12 is corrupt")
    assert _explain_failure(exc) == "page 12 is corrupt"
