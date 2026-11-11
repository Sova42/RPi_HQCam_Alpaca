"""Common Alpaca layer: errors, transaction IDs, request parameters, responses.

Alpaca Device API v1 rules (same as AlpycaDevice):
* parameter names in the query (GET) are case-insensitive, in the form (PUT) exact,
* ``ClientID`` and ``ClientTransactionID`` must be uint32, otherwise HTTP 400,
* device error = HTTP 200 with ``ErrorNumber`` / ``ErrorMessage``; protocol error = HTTP 400 with text.
"""
from __future__ import annotations

import itertools
import json
import threading

import falcon

# ASCOM error codes
NOT_IMPLEMENTED = 0x400
INVALID_VALUE = 0x401
VALUE_NOT_SET = 0x402
NOT_CONNECTED = 0x407
INVALID_OPERATION = 0x40B
ACTION_NOT_IMPLEMENTED = 0x40C
DRIVER_ERROR = 0x500

UINT32_MAX = 0xFFFFFFFF


class AlpacaError(Exception):
    """Device error returned in the response body (HTTP 200)."""

    def __init__(self, number: int, message: str):
        super().__init__(message)
        self.number = number
        self.message = message


class NotImplementedAlpaca(AlpacaError):
    def __init__(self, what: str):
        super().__init__(NOT_IMPLEMENTED, f"{what} is not implemented")


class InvalidValue(AlpacaError):
    def __init__(self, message: str):
        super().__init__(INVALID_VALUE, message)


class ValueNotSet(AlpacaError):
    def __init__(self, message: str):
        super().__init__(VALUE_NOT_SET, message)


class NotConnected(AlpacaError):
    def __init__(self, message: str = "device is not connected"):
        super().__init__(NOT_CONNECTED, message)


class InvalidOperation(AlpacaError):
    def __init__(self, message: str):
        super().__init__(INVALID_OPERATION, message)


class ActionNotImplemented(AlpacaError):
    def __init__(self, action: str):
        super().__init__(ACTION_NOT_IMPLEMENTED, f"action {action!r} is not supported")


class DriverError(AlpacaError):
    def __init__(self, message: str, number: int = DRIVER_ERROR):
        super().__init__(number, message)


class BadRequest(Exception):
    """Protocol error → HTTP 400 with a text body."""


_stid = itertools.count(1)
_stid_lock = threading.Lock()


def next_server_transaction_id() -> int:
    with _stid_lock:
        return (next(_stid) - 1) % UINT32_MAX + 1


class Params:
    """Request parameters; GET with case-insensitive names, PUT exact."""

    def __init__(self, values: dict[str, str], case_sensitive: bool):
        self.case_sensitive = case_sensitive
        if case_sensitive:
            self.values = dict(values)
        else:
            self.values = {k.lower(): v for k, v in values.items()}

    @classmethod
    def from_request(cls, req: falcon.Request) -> "Params":
        if req.method == "PUT":
            vals = {}
            ctype = (req.content_type or "").split(";")[0].strip().lower()
            if ctype == "application/x-www-form-urlencoded":
                media = req.get_media(default_when_empty={})
                vals = {k: (v[-1] if isinstance(v, list) else v) for k, v in (media or {}).items()}
            elif req.content_length:
                raise BadRequest(f"PUT expects application/x-www-form-urlencoded, not {ctype!r}")
            return cls(vals, True)
        return cls({k: (v[-1] if isinstance(v, list) else v) for k, v in req.params.items()}, False)

    def raw(self, name: str) -> str | None:
        return self.values.get(name if self.case_sensitive else name.lower())

    def require(self, name: str) -> str:
        v = self.raw(name)
        if v is None:
            raise BadRequest(f"missing parameter {name}")
        return v

    def int(self, name: str) -> int:
        v = self.require(name)
        try:
            return int(v.strip())
        except ValueError:
            raise BadRequest(f"parameter {name}={v!r} is not an integer") from None

    def float(self, name: str) -> float:
        v = self.require(name)
        try:
            f = float(v.strip())
        except ValueError:
            raise BadRequest(f"parameter {name}={v!r} is not a number") from None
        if f != f or f in (float("inf"), float("-inf")):
            raise BadRequest(f"parameter {name}={v!r} is not a finite number")
        return f

    def bool(self, name: str) -> bool:
        v = self.require(name).strip().lower()
        if v == "true":
            return True
        if v == "false":
            return False
        raise BadRequest(f"parameter {name}={v!r} is not true/false")

    def str(self, name: str) -> str:
        return self.require(name)

    def transaction(self) -> tuple[int, int]:
        """(ClientID, ClientTransactionID); missing = 0, invalid → BadRequest."""
        out = []
        for name in ("ClientID", "ClientTransactionID"):
            v = self.raw(name)
            if v is None or v == "":
                out.append(0)
                continue
            try:
                n = int(v)
            except ValueError:
                raise BadRequest(f"{name}={v!r} is not uint32") from None
            if not 0 <= n <= UINT32_MAX:
                raise BadRequest(f"{name}={v!r} is out of uint32 range")
            out.append(n)
        return out[0], out[1]


def envelope(client_tid: int, error: AlpacaError | None = None, **value) -> dict:
    d = {}
    if "Value" in value:
        d["Value"] = value["Value"]
    d["ClientTransactionID"] = client_tid
    d["ServerTransactionID"] = next_server_transaction_id()
    d["ErrorNumber"] = error.number if error else 0
    d["ErrorMessage"] = error.message if error else ""
    return d


def send_json(resp: falcon.Response, body: dict) -> None:
    resp.status = falcon.HTTP_200
    resp.content_type = "application/json; charset=utf-8"
    resp.text = json.dumps(body, ensure_ascii=False)


def send_bad_request(resp: falcon.Response, message: str) -> None:
    resp.status = falcon.HTTP_400
    resp.content_type = "text/plain; charset=utf-8"
    resp.text = message
