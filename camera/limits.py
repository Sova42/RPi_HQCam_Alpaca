"""Three layers of exposure and gain limits: backend → verified → user.

* backend – what libcamera reports for the given mode (outside it libcamera silently changes the value),
* verified – range backed by measurement (F1); for an unverified mode it equals backend,
* user – optional narrowing from configuration; must not widen the layer below it.

A value outside the effective range is always rejected (``LimitError``), never silently
shortened or extended.
"""
from __future__ import annotations

from dataclasses import dataclass


class LimitError(ValueError):
    """The requested value is outside the allowed range (ASCOM InvalidValue)."""

    def __init__(self, quantity: str, value, layer: str, rng: "Range"):
        self.quantity, self.value, self.layer, self.range = quantity, value, layer, rng
        super().__init__(f"{quantity}={value} out of range {rng.lo}–{rng.hi} (layer {layer})")


@dataclass(frozen=True)
class Range:
    lo: float
    hi: float

    def __post_init__(self):
        if self.lo > self.hi:
            raise ValueError(f"empty range {self.lo}–{self.hi}")

    def contains(self, v) -> bool:
        return self.lo <= v <= self.hi

    def within(self, outer: "Range") -> bool:
        return outer.lo <= self.lo and self.hi <= outer.hi

    def intersect(self, other: "Range") -> "Range":
        return Range(max(self.lo, other.lo), min(self.hi, other.hi))


@dataclass(frozen=True)
class LimitSet:
    exposure_us: Range
    gain: Range

    def within(self, outer: "LimitSet") -> bool:
        return self.exposure_us.within(outer.exposure_us) and self.gain.within(outer.gain)


@dataclass(frozen=True)
class LimitLayers:
    backend: LimitSet
    verified: LimitSet
    user: LimitSet | None = None

    def __post_init__(self):
        if not self.verified.within(self.backend):
            raise ValueError("verified limits exceed backend limits")
        if self.user is not None and not self.user.within(self.verified):
            raise ValueError("user limits exceed verified limits")

    @classmethod
    def for_mode(cls, mode, user: LimitSet | None = None, allow_unverified: bool = False) -> "LimitLayers":
        """Layers for a mode (``camera.modes.ModeInfo``). Unverified mode only with ``allow_unverified``."""
        verified = mode.verified_limits
        if verified is None:
            if not allow_unverified:
                raise ValueError(f"mode {mode.id} has no verified limits")
            verified = mode.backend_limits
        if user is not None:
            # the user range narrows the verified one; exceeding it is a configuration error
            if not user.within(verified):
                raise ValueError(f"user limits exceed verified limits of mode {mode.id}")
        return cls(mode.backend_limits, verified, user)

    @property
    def effective(self) -> LimitSet:
        return self.user or self.verified

    def check(self, exposure_us: int, gain: float) -> None:
        for layer, ls in (("backend", self.backend), ("verified", self.verified), ("user", self.user)):
            if ls is None:
                continue
            if not ls.exposure_us.contains(exposure_us):
                raise LimitError("exposure_us", exposure_us, layer, ls.exposure_us)
            if not ls.gain.contains(gain):
                raise LimitError("gain", gain, layer, ls.gain)
