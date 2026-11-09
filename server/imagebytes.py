"""Alpaca ImageBytes – binární přenos ImageArray (``Accept: application/imagebytes``).

Hlavička metadat verze 1: 11 × Int32 little-endian (44 B)::

    0 MetadataVersion = 1        6 TransmissionElementType (UInt16 = 8)
    1 ErrorNumber                7 Rank = 2
    2 ClientTransactionID        8 Dimension1 = šířka (NumX)
    3 ServerTransactionID        9 Dimension2 = výška (NumY)
    4 DataStart = 44            10 Dimension3 = 0
    5 ImageElementType (Int32 = 2)

Data: pořadí os X-major jako u JSON ``Value[x][y]`` – nejrychleji se mění y,
tj. bajty ``pixels.T`` v pořadí C. Logicky Int32 (ImageArray), přenosově UInt16
(hodnoty 0–4095 se vejdou), little-endian. Serializuje se po blocích sloupců,
takže nevzniká celá transponovaná kopie snímku.

Chyby (např. žádný snímek) server vrací jako **JSON** i klientovi s ``Accept:
application/imagebytes``: klient ASCOM.Alpaca v ConformU 4.5.3 binární chybovou
odpověď nepřečetl (s typy 0 hlásil „ImageArrayElementType is 0“, s vyplněnými typy
ji parsoval jako obraz), kdežto JSON chybu zpracuje správně a každý klient ImageBytes
musí JSON umět (záložní cesta u serverů bez ImageBytes). ``error_response`` zůstává
pro úplnost formátu a testy.
"""
from __future__ import annotations

import struct
from typing import Iterator

import numpy as np

MIME = "application/imagebytes"
METADATA_VERSION = 1
HEADER_SIZE = 44

# ASCOM ImageArrayElementTypes
ELEMENT_UNKNOWN, ELEMENT_INT16, ELEMENT_INT32, ELEMENT_DOUBLE, ELEMENT_SINGLE = 0, 1, 2, 3, 4
ELEMENT_UINT64, ELEMENT_BYTE, ELEMENT_INT64, ELEMENT_UINT16, ELEMENT_UINT32 = 5, 6, 7, 8, 9

_HEADER = struct.Struct("<iiIIiiiiiii")


def accepts_imagebytes(accept: str | None) -> bool:
    """Klient přijímá ImageBytes? (hlavička Accept může obsahovat více typů a parametry)."""
    if not accept:
        return False
    return any(part.split(";")[0].strip().lower() == MIME for part in accept.split(","))


def header(error_number: int, client_tid: int, server_tid: int, element_type: int,
           transmission_type: int, rank: int, d1: int, d2: int, d3: int = 0) -> bytes:
    return _HEADER.pack(METADATA_VERSION, error_number, client_tid, server_tid, HEADER_SIZE,
                        element_type, transmission_type, rank, d1, d2, d3)


def parse_header(data: bytes) -> dict:
    v = _HEADER.unpack_from(data, 0)
    keys = ("MetadataVersion", "ErrorNumber", "ClientTransactionID", "ServerTransactionID", "DataStart",
            "ImageElementType", "TransmissionElementType", "Rank", "Dimension1", "Dimension2", "Dimension3")
    return dict(zip(keys, v))


def image_response(pixels: np.ndarray, client_tid: int, server_tid: int,
                   block_bytes: int = 1 << 20) -> tuple[int, Iterator[bytes]]:
    """(Content-Length, generátor) pro uint16 snímek (výška, šířka)."""
    if pixels.ndim != 2 or pixels.dtype != np.uint16:
        raise ValueError("očekávám 2D uint16")
    h, w = pixels.shape
    head = header(0, client_tid, server_tid, ELEMENT_INT32, ELEMENT_UINT16, 2, w, h)
    ncols = max(1, block_bytes // (2 * h))

    def gen():
        yield head
        for x0 in range(0, w, ncols):
            block = pixels[:, x0:x0 + ncols].T          # (n, h) – sloupce
            yield np.ascontiguousarray(block, dtype="<u2").tobytes()

    return HEADER_SIZE + 2 * w * h, gen()


def error_response(error_number: int, message: str, client_tid: int, server_tid: int) -> bytes:
    """Binární chybová odpověď dle formátu (server ji nepoužívá – chyby jdou jako JSON)."""
    return header(error_number, client_tid, server_tid, ELEMENT_UNKNOWN, ELEMENT_UNKNOWN, 0, 0, 0) + \
        message.encode("utf-8")


def decode(data: bytes) -> tuple[dict, np.ndarray | str]:
    """Pro testy a referenčního klienta: (hlavička, pixely (výška, šířka) nebo text chyby)."""
    hd = parse_header(data)
    body = data[hd["DataStart"]:]
    if hd["ErrorNumber"]:
        return hd, body.decode("utf-8")
    dt = {ELEMENT_UINT16: "<u2", ELEMENT_INT16: "<i2", ELEMENT_INT32: "<i4", ELEMENT_UINT32: "<u4",
          ELEMENT_BYTE: "u1"}[hd["TransmissionElementType"]]
    w, h = hd["Dimension1"], hd["Dimension2"]
    arr = np.frombuffer(body, dt).reshape(w, h)        # X-major
    return hd, arr.T
