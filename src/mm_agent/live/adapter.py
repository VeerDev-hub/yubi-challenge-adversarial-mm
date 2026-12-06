"""JSON-lines bridge so an external engine (e.g. a tournament harness) can drive the agent.

Protocol: one JSON object per line on stdin, one JSON array of actions per line on stdout.

Input (``MarketView``)::

    {"tick": 12, "bids": [[9998, 5], [9997, 7]], "asks": [[10001, 4]],
     "trades": [{"price": 10001, "qty": 2, "aggressor": "BUY"}],
     "fills": [{"order_id": 7, "side": "SELL", "price": 10001, "qty": 2}],
     "open_orders": [{"order_id": 8, "side": "BUY", "price": 9998, "remaining": 5}],
     "position": -2, "cash": 20002}

Output::

    [{"type": "cancel", "order_id": 8},
     {"type": "new", "side": "BUY", "price": 9999, "qty": 5, "post_only": true}]

Malformed input lines get ``{"error": ...}`` back, and the agent's state is untouched.
The adapter never crashes the host process.
"""

from __future__ import annotations

import json
import sys
from typing import IO

from ..agent.market_maker import AdaptiveMarketMaker
from ..core.types import Action, CancelAll, CancelOrder, Fill, Level, MarketView, NewOrder, OwnOrder, Side, Trade

_SIDE = {"BUY": Side.BUY, "SELL": Side.SELL, "B": Side.BUY, "S": Side.SELL, 1: Side.BUY, -1: Side.SELL}


def _side(x) -> Side:
    s = _SIDE.get(x.upper() if isinstance(x, str) else x)
    if s is None:
        raise ValueError(f"bad side {x!r}")
    return s


def _int(x, name: str) -> int:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or x != int(x):
        raise ValueError(f"{name} must be an integer, got {x!r}")
    return int(x)


def parse_view(d: dict) -> MarketView:
    tick = _int(d["tick"], "tick")
    bids = tuple(Level(_int(p, "price"), _int(q, "qty")) for p, q in d.get("bids", []))
    asks = tuple(Level(_int(p, "price"), _int(q, "qty")) for p, q in d.get("asks", []))
    if any(bids[i].price <= bids[i + 1].price for i in range(len(bids) - 1)):
        raise ValueError("bids must be strictly descending")
    if any(asks[i].price >= asks[i + 1].price for i in range(len(asks) - 1)):
        raise ValueError("asks must be strictly ascending")
    trades = tuple(
        Trade(tick, _int(t["price"], "price"), _int(t["qty"], "qty"), _side(t["aggressor"]), "", "")
        for t in d.get("trades", [])
    )
    fills = tuple(
        Fill(tick, _int(f.get("order_id", 0), "order_id"), "me", _side(f["side"]), _int(f["price"], "price"),
             _int(f["qty"], "qty"), bool(f.get("aggressor", False)))
        for f in d.get("fills", [])
    )
    opens = tuple(
        OwnOrder(_int(o["order_id"], "order_id"), _side(o["side"]), _int(o["price"], "price"), _int(o["remaining"], "remaining"))
        for o in d.get("open_orders", [])
    )
    return MarketView(tick, bids, asks, trades, fills, opens, _int(d.get("position", 0), "position"),
                      _int(d.get("cash", 0), "cash"))


def encode(actions: list[Action]) -> list[dict]:
    out = []
    for a in actions:
        if isinstance(a, NewOrder):
            out.append({"type": "new", "side": a.side.name, "price": a.price, "qty": a.qty,
                        "tif": a.tif.name, "post_only": a.post_only})
        elif isinstance(a, CancelOrder):
            out.append({"type": "cancel", "order_id": a.order_id})
        elif isinstance(a, CancelAll):
            out.append({"type": "cancel_all"})
    return out


def serve(inp: IO[str] = sys.stdin, out: IO[str] = sys.stdout, agent: AdaptiveMarketMaker | None = None) -> int:
    agent = agent or AdaptiveMarketMaker("live", record=False)
    n = 0
    for line in inp:
        line = line.strip()
        if not line:
            continue
        try:
            view = parse_view(json.loads(line))
        except (ValueError, KeyError, TypeError) as e:
            out.write(json.dumps({"error": f"{type(e).__name__}: {e}"}) + "\n")
            out.flush()
            continue
        out.write(json.dumps(encode(agent.on_step(view))) + "\n")
        out.flush()
        n += 1
    return n
