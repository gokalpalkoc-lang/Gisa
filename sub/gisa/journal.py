"""Mission log on disk, plus a marker that reveals a restart in mid-mission."""
import json
import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)


class Journal:
    def __init__(self, root: Path):
        self.root = root
        self.footage = root / "missions"
        self.footage.mkdir(parents=True, exist_ok=True)
        self._marker = root / "underway"
        self._file = None

    def interrupted(self) -> bool:
        return self._marker.exists()

    def begin(self, mission_id: str) -> None:
        folder = self.footage / mission_id
        folder.mkdir(exist_ok=True)
        self._file = (folder / "log.jsonl").open("a")
        with self._marker.open("w") as fh:
            fh.write(mission_id)
            fh.flush()
            os.fsync(fh.fileno())

    def end(self) -> None:
        self._marker.unlink(missing_ok=True)
        if self._file:
            self._file.close()
            self._file = None

    def write(self, t: float, event: str, data: dict) -> None:
        if self._file is None:
            return
        try:
            self._file.write(json.dumps({"t": round(t, 1), "event": event} | data) + "\n")
            self._file.flush()
        except OSError:
            log.exception("could not write the mission log")  # never stop a mission for this
