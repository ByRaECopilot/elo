"""Política pura (functional.md §5): sin E/S; `now` y el estado entran por parámetro."""

from apoyo.domain.types import Verdict

from .evaluate import evaluate

__all__ = ["evaluate", "Verdict"]
