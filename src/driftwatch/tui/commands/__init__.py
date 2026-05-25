"""TUI command system — import this to get a populated registry."""

from .registry import REGISTRY
from . import builtins as _  # noqa: F401 — registers all built-ins

__all__ = ["REGISTRY"]
