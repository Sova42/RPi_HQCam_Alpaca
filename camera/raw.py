"""RAW buffer decoding: buffer → (unpacking) → padding crop → SW ROI.

The result is always ``uint16`` with values without a bit shift (12 bit = 0..4095),
shape (height, width) in row order. Output is written directly into the given array
(``out``) so that only one copy is made – in the camera process this is shared memory.

F1: unpacked SBGGR12 = LSB-aligned uint16 little-endian with stride 8128 B,
packed CSI2P = 2 px / 3 B (12 bit) or 4 px / 5 B (10 bit); padding is zeros
at the end of the row and does not enter the image.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Roi:
    x: int
    y: int
    width: int
    height: int

    def validate(self, mode_width: int, mode_height: int) -> None:
        if self.width < 1 or self.height < 1:
            raise ValueError(f"ROI must have a positive size: {self}")
        if self.x < 0 or self.y < 0 or self.x + self.width > mode_width or self.y + self.height > mode_height:
            raise ValueError(f"ROI {self} exceeds mode {mode_width}×{mode_height}")

    @property
    def shape(self) -> tuple[int, int]:
        return (self.height, self.width)

    @classmethod
    def full(cls, width: int, height: int) -> "Roi":
        return cls(0, 0, width, height)


# number of pixels and bytes of one MIPI CSI-2 packed group
_PACK = {10: (4, 5), 12: (2, 3)}


def _rows(buf: np.ndarray, height: int, stride: int) -> np.ndarray:
    buf = np.asarray(buf).reshape(-1).view(np.uint8)
    if buf.size < height * stride:
        raise ValueError(f"buffer {buf.size} B < {height}×{stride} B")
    return buf[: height * stride].reshape(height, stride)


def unpack_csi2p_rows(rows: np.ndarray, bits: int, gx0: int, gx1: int) -> np.ndarray:
    """Unpack groups ``gx0..gx1`` from rows of a packed buffer (uint8, shape (h, stride))."""
    px, nb = _PACK[bits]
    h = rows.shape[0]
    b = rows[:, gx0 * nb: gx1 * nb].reshape(h, gx1 - gx0, nb).astype(np.uint16)
    out = np.empty((h, (gx1 - gx0) * px), np.uint16)
    if bits == 12:
        out[:, 0::2] = (b[:, :, 0] << 4) | (b[:, :, 2] & 0x0F)
        out[:, 1::2] = (b[:, :, 1] << 4) | (b[:, :, 2] >> 4)
    else:
        for i in range(4):
            out[:, i::4] = (b[:, :, i] << 2) | ((b[:, :, 4] >> (2 * i)) & 0x3)
    return out


def unpack_csi2p(buf, width: int, height: int, bits: int, stride: int) -> np.ndarray:
    """Whole packed frame → uint16 (compatible with ``tools/f1_raw.py``)."""
    px, _ = _PACK[bits]
    return unpack_csi2p_rows(_rows(buf, height, stride), bits, 0, width // px)


def decode_into(out: np.ndarray, buf, *, width: int, height: int, stride: int, bits: int,
                packed: bool, roi: Roi, chunk_bytes: int = 1 << 20) -> np.ndarray:
    """Decode the ROI from a RAW buffer into ``out`` (uint16, shape ``roi.shape``)."""
    roi.validate(width, height)
    if out.shape != roi.shape or out.dtype != np.uint16:
        raise ValueError(f"out {out.shape}/{out.dtype} does not match ROI {roi.shape}/uint16")
    rows = _rows(buf, height, stride)[roi.y: roi.y + roi.height]
    if not packed or bits == 8:
        if bits == 8:
            if stride < width:
                raise ValueError("stride < width")
            out[...] = rows[:, roi.x: roi.x + roi.width]
        else:
            if stride < 2 * width or stride % 2:
                raise ValueError("stride does not match the 16-bit unpacked format")
            px = rows.view("<u2")
            out[...] = px[:, roi.x: roi.x + roi.width]
        return out
    px, nb = _PACK[bits]
    if stride * 8 < width * bits:
        raise ValueError("stride < packed row width")
    gx0 = roi.x // px
    gx1 = -(-(roi.x + roi.width) // px)
    off = roi.x - gx0 * px
    # in row blocks: temporary arrays only ~chunk_bytes instead of 3× the whole frame (F6: Zero, 512 MB)
    step = max(1, chunk_bytes // max(1, (gx1 - gx0) * px * 2))
    for y0 in range(0, roi.height, step):
        part = unpack_csi2p_rows(rows[y0: y0 + step], bits, gx0, gx1)
        out[y0: y0 + step] = part[:, off: off + roi.width]
    return out


def pack_csi2p(img: np.ndarray, bits: int, stride: int) -> np.ndarray:
    """Inverse of ``unpack_csi2p`` – only for tests and the simulator (width divisible by the group)."""
    px, nb = _PACK[bits]
    h, w = img.shape
    if w % px:
        raise ValueError("width is not a multiple of the group")
    a = img.astype(np.uint16)
    out = np.zeros((h, stride), np.uint8)
    g = out[:, : w // px * nb].reshape(h, w // px, nb)
    if bits == 12:
        g[:, :, 0] = a[:, 0::2] >> 4
        g[:, :, 1] = a[:, 1::2] >> 4
        g[:, :, 2] = (a[:, 0::2] & 0xF) | ((a[:, 1::2] & 0xF) << 4)
    else:
        low = np.zeros((h, w // 4), np.uint16)
        for i in range(4):
            g[:, :, i] = a[:, i::4] >> 2
            low |= (a[:, i::4] & 0x3) << (2 * i)
        g[:, :, 4] = low
    return out.reshape(-1)
