"""Bloková JSON serializace ``ImageArray`` bez ``tolist()`` celého snímku.

Alpaca JSON ``ImageArray``: ``{"Type": 2, "Rank": 2, "Value": [[...], ...], ...}``,
kde ``Value[x][y]`` (X-major: vnější index je sloupec). Pixely jsou v paměti
(výška, šířka), takže se serializují po blocích sloupců.

Čísla se kódují vektorově přes tabulku pevné šířky zarovnanou mezerami vlevo
(``" 256,"``) – mezery jsou platné bílé znaky JSON a parser je ignoruje.
Jeden blok má řádově ``block_bytes`` bajtů; celý text nikdy nevzniká najednou.
"""
from __future__ import annotations

import json
from functools import lru_cache
from typing import Iterator

import numpy as np

IMAGE_ELEMENT_INT32 = 2


@lru_cache(maxsize=4)
def _table(width: int) -> np.ndarray:
    n = min(65536, 10 ** width)      # jen hodnoty, které se do šířky vejdou
    text = "".join(f"{v:>{width}}," for v in range(n)).encode("ascii")
    return np.frombuffer(text, np.uint8).reshape(n, width + 1)


def _digits(n: int) -> int:
    return len(str(max(0, int(n))))


def imagearray_json(pixels: np.ndarray, tail: dict, block_bytes: int = 1 << 20) -> Iterator[bytes]:
    """Generátor bajtů JSON odpovědi; ``tail`` = zbytek obálky (ClientTransactionID …)."""
    if pixels.ndim != 2 or pixels.dtype != np.uint16:
        raise ValueError("očekávám 2D uint16")
    h, w = pixels.shape
    width = _digits(pixels.max()) if pixels.size else 1
    tab = _table(width)
    col_bytes = h * (width + 1) + 2
    ncols = max(1, block_bytes // col_bytes)
    head = {"Type": IMAGE_ELEMENT_INT32, "Rank": 2}
    yield (json.dumps(head)[:-1] + ',"Value":[').encode("ascii")
    for x0 in range(0, w, ncols):
        x1 = min(w, x0 + ncols)
        cols = pixels[:, x0:x1].T            # (n, h) – sloupce
        n = x1 - x0
        buf = np.empty((n, col_bytes), np.uint8)
        buf[:, 0] = ord("[")
        buf[:, 1:col_bytes - 1] = tab[cols].reshape(n, -1)
        buf[:, col_bytes - 2] = ord("]")     # přepíše čárku za posledním prvkem sloupce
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
    """(Content-Length, generátor) – délka se spočítá předem, bez serializace."""
    h, w = pixels.shape
    width = _digits(pixels.max()) if pixels.size else 1
    head = len(json.dumps({"Type": IMAGE_ELEMENT_INT32, "Rank": 2})[:-1] + ',"Value":[')
    body = w * (h * (width + 1) + 2) - 1
    rest = json.dumps(tail, ensure_ascii=False)
    end = len(b"]," + rest[1:].encode("utf-8")) if len(tail) else 2
    return head + body + end, imagearray_json(pixels, tail, block_bytes)
