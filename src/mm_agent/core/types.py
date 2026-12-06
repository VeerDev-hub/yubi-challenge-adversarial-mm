"""Core domain types shared by every layer.

Units
-----
* Prices are integer **ticks**; quantities are integer **lots**.
* Cash is an integer number of tick·lots, which keeps the ledger exact (see invariant E3).

Nothing here imports any other package module, so ``core`` sits at the root of the
dependency graph.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Union


class Side(IntEnum):
    """Order side. The integer value is the sign of the position change on a fill."""

    BUY = 1
    SELL = -1

    @property
    def opposite(self) -> "Side":
        return Side.SELL if self is Side.BUY else Side.BUY


class TimeInForce(IntEnum):
    GTC = 0  # rest on the book until filled or cancelled
    IOC = 1  # fill what is possible immediately, cancel the remainder


@dataclass(slots=True)
class Order:
    """A live order as held by the exchange. Mutable: only ``remaining`` changes."""

    order_id: int
    owner: str
    side: Side
    price: int
    qty: int
    remaining: int
    seq: int  # global arrival sequence, which gives time priority

    @property
    def filled(self) -> int:
        return self.qty - self.remaining


@dataclass(frozen=True, slots=True)
class Fill:
    """One side of an execution, as reported to a single owner."""

    tick: int
    order_id: int
    owner: str
    side: Side
    price: int
    qty: int
    aggressor: bool  # True if this owner's order was the incoming (taking) order


@dataclass(frozen=True, slots=True)
class Trade:
    """Public trade print. ``aggressor_side`` is the side of the taking order."""

    tick: int
    price: int
    qty: int
    aggressor_side: Side
    buyer: str
    seller: str


# ----------------------------------------------------------------------------- actions


@dataclass(frozen=True, slots=True)
class NewOrder:
    side: Side
    price: int
    qty: int
    tif: TimeInForce = TimeInForce.GTC
    post_only: bool = False
    tag: str = ""  # free-form client tag, e.g. "bid" / "ask"


@dataclass(frozen=True, slots=True)
class CancelOrder:
    order_id: int


@dataclass(frozen=True, slots=True)
class CancelAll:
    pass


Action = Union[NewOrder, CancelOrder, CancelAll]


@dataclass(frozen=True, slots=True)
class OrderAck:
    """Exchange response to a NewOrder."""

    accepted: bool
    order_id: int | None
    reason: str = ""
    fills: tuple[Fill, ...] = ()
    resting: int = 0  # qty left resting on the book after matching


# ----------------------------------------------------------------------------- market view


@dataclass(frozen=True, slots=True)
class Level:
    price: int
    qty: int


@dataclass(frozen=True, slots=True)
class OwnOrder:
    order_id: int
    side: Side
    price: int
    remaining: int


@dataclass(frozen=True, slots=True)
class MarketView:
    """Everything a strategy is allowed to see at a decision point.

    This is the contract between the agent and the outside world (simulator, live
    adapter, tournament harness). It deliberately excludes the hidden fundamental value.
    """

    tick: int
    bids: tuple[Level, ...]  # best first
    asks: tuple[Level, ...]  # best first
    trades: tuple[Trade, ...]  # public prints since the previous view
    fills: tuple[Fill, ...]  # own fills since the previous view
    open_orders: tuple[OwnOrder, ...]
    position: int
    cash: int
    tick_size: float = 0.01
    meta: dict = field(default_factory=dict, compare=False)

    @property
    def best_bid(self) -> int | None:
        return self.bids[0].price if self.bids else None

    @property
    def best_ask(self) -> int | None:
        return self.asks[0].price if self.asks else None

    @property
    def mid(self) -> float | None:
        if self.bids and self.asks:
            return (self.bids[0].price + self.asks[0].price) / 2.0
        return None
