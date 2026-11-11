"""Alpaca ImageBytes – binary ImageArray transfer (``Accept: application/imagebytes``).

Metadata header version 1: 11 × Int32 little-endian (44 B)::

    0 MetadataVersion = 1        6 TransmissionElementType (UInt16 = 8)
    1 ErrorNumber                7 Rank = 2
    2 ClientTransactionID        8 Dimension1 = width (NumX)
    3 ServerTransactionID        9 Dimension2 = height (NumY)
    4 DataStart = 44            10 Dimension3 = 0
    5 ImageElementType (Int32 = 2)

Data: X-major axis order as in JSON ``Value[x][y]`` – y changes fastest,
i.e. the bytes of ``pixels.T`` in C order. Logically Int32 (ImageArray), UInt16 on the wire
(values 0–4095 fit), little-endian. Serialized in column blocks,
so no full transposed copy of the frame is created.

Errors (e.g. no image) are returned by the server as **JSON** even to a client with ``Accept:
application/imagebytes``: the ASCOM.Alpaca client in ConformU 4.5.3 did not read a binary error
response (with types 0 it reported "ImageArrayElementType is 0", with filled-in types
it parsed it as an image), whereas it handles a JSON error correctly, and every ImageBytes client
must handle JSON (fallback path for servers without ImageBytes). ``error_response`` remains
for completeness of the format and for tests.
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
    """Does the client accept ImageBytes? (the Accept header may contain several types and parameters)."""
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
    """(Content-Length, generator) for a uint16 frame (height, width)."""
    if pixels.ndim != 2 or pixels.dtype != np.uint16:
        raise ValueError("expected 2D uint16")
    h, w = pixels.shape
    head = header(0, client_tid, server_tid, ELEMENT_INT32, ELEMENT_UINT16, 2, w, h)
    ncols = max(1, block_bytes // (2 * h))

    def gen():
        yield head
        for x0 in range(0, w, ncols):
            block = pixels[:, x0:x0 + ncols].T          # (n, h) – columns
            yield np.ascontiguousarray(block, dtype="<u2").tobytes()

    return HEADER_SIZE + 2 * w * h, gen()


def error_response(error_number: int, message: str, client_tid: int, server_tid: int) -> bytes:
    """Binary error response per the format (not used by the server – errors go out as JSON)."""
    return header(error_number, client_tid, server_tid, ELEMENT_UNKNOWN, ELEMENT_UNKNOWN, 0, 0, 0) + \
        message.encode("utf-8")


def decode(data: bytes) -> tuple[dict, np.ndarray | str]:
    """For tests and the reference client: (header, pixels (height, width) or error text)."""
    hd = parse_header(data)
    body = data[hd["DataStart"]:]
    if hd["ErrorNumber"]:
        return hd, body.decode("utf-8")
    dt = {ELEMENT_UINT16: "<u2", ELEMENT_INT16: "<i2", ELEMENT_INT32: "<i4", ELEMENT_UINT32: "<u4",
          ELEMENT_BYTE: "u1"}[hd["TransmissionElementType"]]
    w, h = hd["Dimension1"], hd["Dimension2"]
    arr = np.frombuffer(body, dt).reshape(w, h)        # X-major
    return hd, arr.T
