"""Signed messages and their chunking. See protocol/ble.md; the app mirrors this file."""
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass

MAX_MESSAGE = 64 * 1024
FIRST, LAST = 1, 2
FIELDS = {"session", "seq", "type", "body", "mac"}


class WireError(ValueError):
    pass


@dataclass(frozen=True)
class Message:
    session: str
    seq: int
    type: str
    body: str  # JSON text, signed exactly as sent


def mac(key: bytes, direction: str, m: Message) -> str:
    text = "\n".join((direction, m.session, str(m.seq), m.type, m.body))
    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()


def encode(key: bytes, direction: str, m: Message) -> bytes:
    return json.dumps(
        {"session": m.session, "seq": m.seq, "type": m.type, "body": m.body, "mac": mac(key, direction, m)},
        separators=(",", ":"),
    ).encode()


def decode(data: bytes) -> tuple[Message, str]:
    """Checks structure only. Returns the message and its unverified mac."""
    try:
        raw = json.loads(data)
    except (ValueError, RecursionError):
        raise WireError("not JSON") from None
    if not isinstance(raw, dict) or set(raw) != FIELDS:
        raise WireError("wrong fields")
    if type(raw["seq"]) is not int or not 0 <= raw["seq"] < 2**31:
        raise WireError("bad seq")
    if not all(isinstance(raw[k], str) for k in FIELDS - {"seq"}):
        raise WireError("bad field type")
    try:
        "".join(raw[k] for k in FIELDS - {"seq"}).encode()
    except UnicodeEncodeError:
        raise WireError("bad text") from None
    return Message(raw["session"], raw["seq"], raw["type"], raw["body"]), raw["mac"]


def verified(key: bytes, direction: str, m: Message, received: str) -> bool:
    return hmac.compare_digest(mac(key, direction, m).encode(), received.encode())


def chunks(data: bytes, size: int) -> list[bytes]:
    """Split into packets of at most `size`: flags byte, counter byte, payload."""
    room = size - 2
    parts = [data[i : i + room] for i in range(0, len(data), room)] or [b""]
    last = len(parts) - 1
    return [bytes([FIRST * (i == 0) | LAST * (i == last), i % 256]) + p for i, p in enumerate(parts)]


class Reassembler:
    def __init__(self):
        self._buffer: bytearray | None = None
        self._next = 0

    def feed(self, packet: bytes) -> bytes | None:
        """Returns a complete message, or None. Anything out of order drops the message."""
        if len(packet) < 2:
            self._buffer = None
            return None
        if packet[0] & FIRST:
            self._buffer, self._next = bytearray(), 0
        if self._buffer is None or packet[1] != self._next % 256:
            self._buffer = None
            return None
        self._buffer += packet[2:]
        self._next += 1
        if len(self._buffer) > MAX_MESSAGE:
            self._buffer = None
            return None
        if packet[0] & LAST:
            data, self._buffer = bytes(self._buffer), None
            return data
        return None


def new_key() -> bytes:
    return secrets.token_bytes(32)


def derive(key: bytes, purpose: str) -> str:
    """Secrets both sides can compute, so they are never sent over the air."""
    return hmac.new(key, f"derive:{purpose}".encode(), hashlib.sha256).hexdigest()[:32]
