"""Combine the individual flow signals into one toxicity score tau in [0, 1].

``tau = sigmoid(w0 + w_vpin * z(VPIN) + w_mo * adverse_markout / sigma + w_ofi * |OFI|)``

* z(VPIN) is VPIN standardised against its own running mean and variance, so the
  score reacts to *abnormal* one-sidedness rather than to the venue's base level.
* The adverse markout is normalised by sigma so it is unit-free across regimes.
"""

from __future__ import annotations

import math

from .signals import ewma_alpha


def _sigmoid(x: float) -> float:
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


class ToxicityModel:
    __slots__ = ("w0", "w_vpin", "w_mo", "w_ofi", "alpha", "mean", "var", "n", "last")

    def __init__(self, w0: float, w_vpin: float, w_mo: float, w_ofi: float, halflife: float = 300.0) -> None:
        self.w0, self.w_vpin, self.w_mo, self.w_ofi = w0, w_vpin, w_mo, w_ofi
        self.alpha = ewma_alpha(halflife)
        self.mean = 0.3
        self.var = 0.02
        self.n = 0
        self.last = 0.0

    def score(self, vpin: float, adverse_markout: float, sigma: float, ofi: float) -> float:
        # standardise VPIN against its own history (warm-start prior keeps early values sane)
        d = vpin - self.mean
        self.mean += self.alpha * d
        self.var += self.alpha * (d * d - self.var)
        z = d / math.sqrt(max(self.var, 1e-6))
        z = max(-4.0, min(4.0, z))
        mo = max(0.0, adverse_markout) / max(sigma, 1e-6)
        mo = min(mo, 6.0)
        x = self.w0 + self.w_vpin * z + self.w_mo * mo + self.w_ofi * abs(ofi)
        tau = _sigmoid(x)
        self.last = tau
        self.n += 1
        return tau
