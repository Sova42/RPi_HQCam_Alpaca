"""Tři vrstvy limitů expozice a gainu: backend → ověřený → uživatelský.

* backend – co hlásí libcamera pro daný režim (mimo něj libcamera hodnotu tiše změní),
* ověřený – rozsah doložený měřením (F1); u neověřeného režimu se rovná backendu,
* uživatelský – volitelné zúžení z konfigurace; nesmí vrstvu pod sebou rozšířit.

Hodnota mimo efektivní rozsah se vždy odmítne (``LimitError``), nikdy se tiše
nezkrátí ani neprodlouží.
"""
from __future__ import annotations

from dataclasses import dataclass


class LimitError(ValueError):
    """Požadovaná hodnota je mimo povolený rozsah (ASCOM InvalidValue)."""

    def __init__(self, quantity: str, value, layer: str, rng: "Range"):
        self.quantity, self.value, self.layer, self.range = quantity, value, layer, rng
        super().__init__(f"{quantity}={value} mimo rozsah {rng.lo}–{rng.hi} (vrstva {layer})")


@dataclass(frozen=True)
class Range:
    lo: float
    hi: float

    def __post_init__(self):
        if self.lo > self.hi:
            raise ValueError(f"prázdný rozsah {self.lo}–{self.hi}")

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
            raise ValueError("ověřené limity přesahují limity backendu")
        if self.user is not None and not self.user.within(self.verified):
            raise ValueError("uživatelské limity přesahují ověřené limity")

    @classmethod
    def for_mode(cls, mode, user: LimitSet | None = None, allow_unverified: bool = False) -> "LimitLayers":
        """Vrstvy pro režim (``camera.modes.ModeInfo``). Neověřený režim jen s ``allow_unverified``."""
        verified = mode.verified_limits
        if verified is None:
            if not allow_unverified:
                raise ValueError(f"režim {mode.id} nemá ověřené limity")
            verified = mode.backend_limits
        if user is not None:
            # uživatelský rozsah zúží ověřený; pokud jej přesahuje, je to chyba konfigurace
            if not user.within(verified):
                raise ValueError(f"uživatelské limity přesahují ověřené limity režimu {mode.id}")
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
