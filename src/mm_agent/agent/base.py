"""The plug point between a strategy and any market (simulator, live adapter, tournament)."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from ..core.types import Action, MarketView


@runtime_checkable
class Strategy(Protocol):
    name: str

    def on_step(self, view: MarketView) -> list[Action]:
        """Called once per decision tick with everything the strategy may observe."""
        ...
