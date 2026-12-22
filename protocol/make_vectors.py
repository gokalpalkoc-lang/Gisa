"""Regenerates protocol/vectors, used by both the sub's and the app's tests."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "sub"))
from gisa.comms.wire import Message, chunks, derive, encode  # noqa: E402

KEY = bytes(range(32))


def build() -> dict:
    session = "00112233445566778899aabbccddeeff"
    status = Message(session, 3, "status", "{}")
    unicode = Message(session, 4, "error", json.dumps({"message": "Göl çok derin"}, ensure_ascii=False))
    good = encode(KEY, "app", status).decode()
    long = bytes(i % 251 for i in range(500))
    return {
        "key": KEY.hex(),
        "derived": {p: derive(KEY, p) for p in ("wifi", "http")},
        "valid": [
            {"direction": "app", "text": good},
            {"direction": "sub", "text": encode(KEY, "sub", unicode).decode()},
        ],
        "invalid": [
            {"why": "wrong direction", "direction": "sub", "text": good},
            {"why": "changed seq", "direction": "app", "text": good.replace('"seq":3', '"seq":4')},
            {"why": "changed type", "direction": "app", "text": good.replace("status", "launch")},
            {"why": "wrong key", "direction": "app", "text": encode(b"x" * 32, "app", status).decode()},
            {"why": "missing field", "direction": "app", "text": good.replace(',"type":"status"', "")},
            {"why": "text seq", "direction": "app", "text": good.replace('"seq":3', '"seq":"3"')},
            {"why": "not json", "direction": "app", "text": good[:-5]},
        ],
        "chunks": {"size": 180, "message": long.hex(), "packets": [c.hex() for c in chunks(long, 180)]},
    }


if __name__ == "__main__":
    (ROOT / "vectors" / "wire.json").write_text(json.dumps(build(), indent=2, ensure_ascii=False) + "\n")
