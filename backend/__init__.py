"""Sahaf — local PDF & EPUB to Markdown converter."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("sahaf")
except PackageNotFoundError:  # running straight from a checkout
    __version__ = "0.0.0+dev"

__all__ = ["__version__"]
