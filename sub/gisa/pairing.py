"""The key shared by the sub and its phones, shown as a QR code: python -m gisa.pairing KEYFILE"""
import os
import sys
from pathlib import Path

from .comms.wire import new_key
from .config import VehicleConfig


def load_or_create(path: Path) -> bytes:
    try:
        key = bytes.fromhex(path.read_text().strip())
        if len(key) != 32:
            raise ValueError(f"{path} does not hold a 32-byte key")
        return key
    except FileNotFoundError:
        path.parent.mkdir(parents=True, exist_ok=True)
        key = new_key()
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as fh:
            fh.write(key.hex())
        return key


def pairing_text(name: str, key: bytes) -> str:
    return f"gisa1:{name}:{key.hex()}"


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    text = pairing_text(VehicleConfig().name, load_or_create(Path(sys.argv[1])))
    try:
        import segno

        segno.make(text).terminal(compact=True)
    except ImportError:
        print("(install 'segno' to show a QR code)")
    print(text)


if __name__ == "__main__":
    main()
