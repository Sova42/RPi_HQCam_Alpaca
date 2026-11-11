"""Block-wise JSON serialization of ``ImageArray`` without ``tolist()`` of the whole frame.

Alpaca JSON ``ImageArray``: ``{"Type": 2, "Rank": 2, "Value": [[...], ...], ...}``,
where ``Value[x][y]`` (X-major: the outer index is the column). Pixels are in memory as
(height, width), so they are serialized in column blocks.

Numbers are encoded vectorially through a fixed-width table left-padded with spaces
(``" 256,"``) – spaces are valid JSON whitespace and the parser ignores them.
One block is on the order of ``block_bytes`` bytes; the whole text is never built at once.
"""
from __future__ import annotations

import json
from functools import lru_cache
from typing import Iterator

import numpy as np

IMAGE_ELEMENT_INT32 = 2


@lru_cache(maxsize=4)
def _table(width: int) -> np.ndarray:
    n = min(65536, 10 ** width)      # only values that fit the width
    text = "".join(f"{v:>{width}}," for v in range(n)).encode("ascii")
    return np.frombuffer(text, np.uint8).reshape(n, width + 1)


def _digits(n: int) -> int:
    return len(str(max(0, int(n))))


def imagearray_json(pixels: np.ndarray, tail: dict, block_bytes: int = 1 << 20) -> Iterator[bytes]:
    """Byte generator of the JSON response; ``tail`` = rest of the envelope (ClientTransactionID …)."""
    if pixels.ndim != 2 or pixels.dtype != np.uint16:
        raise ValueError("expected 2D uint16")
    h, w = pixels.shape
    width = _digits(pixels.max()) if pixels.size else 1
    tab = _table(width)
    col_bytes = h * (width + 1) + 2
    ncols = max(1, block_bytes // col_bytes)
    head = {"Type": IMAGE_ELEMENT_INT32, "Rank": 2}
    yield (json.dumps(head)[:-1] + ',"Value":[').encode("ascii")
    for x0 in range(0, w, ncols):
        x1 = min(w, x0 + ncols)
        cols = pixels[:, x0:x1].T            # (n, h) – columns
        n = x1 - x0
        buf = np.empty((n, col_bytes), np.uint8)
        buf[:, 0] = ord("[")
        buf[:, 1:col_bytes - 1] = tab[cols].reshape(n, -1)
        buf[:, col_bytes - 2] = ord("]")     # overwrites the comma after the last element of the column
        buf[:, col_bytes - 1] = ord(",")
        data = buf.tobytes()
        if x1 == w:
            data = data[:-1]
        yield data
    rest = json.dumps(tail, ensure_ascii=False)
    yield b"]," + rest[1:].encode("utf-8") if len(tail) else b"]}"


def imagearray_json_bytes(pixels: np.ndarray, tail: dict) -> bytes:
    return b"".join(imagearray_json(pixels, tail))


def imagearray_json_response(pixels: np.ndarray, tail: dict, block_bytes: int = 1 << 20) -> tuple[int, Iterator[bytes]]:
    """(Content-Length, generator) – the length is computed in advance, without serializing."""
    h, w = pixels.shape
    width = _digits(pixels.max()) if pixels.size else 1
    head = len(json.dumps({"Type": IMAGE_ELEMENT_INT32, "Rank": 2})[:-1] + ',"Value":[')
    body = w * (h * (width + 1) + 2) - 1
    rest = json.dumps(tail, ensure_ascii=False)
    end = len(b"]," + rest[1:].encode("utf-8")) if len(tail) else 2
    return head + body + end, imagearray_json(pixels, tail, block_bytes)
