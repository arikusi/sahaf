"""Memory settings for GPUs that Marker's defaults do not fit on."""

import os

import pytest

from backend.converter import SMALL_GPU_SETTINGS, SMALL_GPU_VRAM_GB, tune_for_small_gpu


def test_allocator_is_configured_at_import():
    # Has to be in place before torch initialises CUDA, so converter.py sets it
    # while it is being imported rather than when a conversion starts.
    assert "expandable_segments" in os.environ["PYTORCH_CUDA_ALLOC_CONF"]


def test_small_card_gets_every_setting():
    env = {}
    applied = tune_for_small_gpu(env, vram_gb=5.6)

    assert applied == SMALL_GPU_SETTINGS
    assert env["FOUNDATION_CHUNK_SIZE"] == "2048"
    assert env["RECOGNITION_BATCH_SIZE"] == "1"


@pytest.mark.parametrize("vram_gb", [8.0, 12.0, 24.0])
def test_large_card_is_left_at_marker_defaults(vram_gb):
    env = {}
    assert tune_for_small_gpu(env, vram_gb) == {}
    assert env == {}


def test_no_gpu_is_left_alone():
    env = {}
    assert tune_for_small_gpu(env, None) == {}
    assert env == {}


def test_explicit_values_are_never_overwritten():
    env = {"RECOGNITION_BATCH_SIZE": "16", "FOUNDATION_CHUNK_SIZE": "8192"}
    applied = tune_for_small_gpu(env, vram_gb=5.6)

    assert env["RECOGNITION_BATCH_SIZE"] == "16"
    assert env["FOUNDATION_CHUNK_SIZE"] == "8192"
    assert "RECOGNITION_BATCH_SIZE" not in applied
    assert env["LAYOUT_BATCH_SIZE"] == "1"  # the untouched ones still get filled in


def test_threshold_is_exclusive():
    assert tune_for_small_gpu({}, SMALL_GPU_VRAM_GB) == {}
    assert tune_for_small_gpu({}, SMALL_GPU_VRAM_GB - 0.1) == SMALL_GPU_SETTINGS
