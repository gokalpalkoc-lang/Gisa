"""Camera control. The camera runs in its own process so a crash there cannot stop navigation.

Only the simulated camera exists so far; the Pi camera worker comes with the hardware (Phase 3).
"""
import json
import logging
import multiprocessing as mp
import time
from pathlib import Path

log = logging.getLogger(__name__)


def simulated_camera(folder: str, settings: dict, stop) -> None:
    """Writes small placeholder segments, each complete before the next starts."""
    index = len(list(Path(folder).glob("segment_*")))
    while not stop.is_set():
        started = time.time()
        stop.wait(2)
        text = json.dumps({"simulated": True, "start": started, "end": time.time(), "camera": settings})
        partial = Path(folder) / ".partial"
        partial.write_text(text)
        partial.rename(Path(folder) / f"segment_{index:04}.json")
        index += 1


class Recorder:
    RESTART_S = 5.0

    def __init__(self, root: Path, worker=simulated_camera):
        self.root, self._worker = root, worker
        self._ctx = mp.get_context("spawn")
        self._process = self._stop = None
        self._started = 0.0

    def update(self, recording: bool, mission_id: str | None, settings: dict) -> None:
        """Call every step. Never raises: losing video must not end a mission."""
        try:
            if recording and mission_id:
                if self._process and not self._process.is_alive():
                    log.error("camera process stopped with code %s", self._process.exitcode)
                    self._process = None
                if self._process is None and time.monotonic() - self._started > self.RESTART_S:
                    self._start(mission_id, settings)
            elif self._process:
                self._stop.set()
                self._process = None
                self._started = 0.0
        except Exception:
            log.exception("camera control failed")

    def _start(self, mission_id: str, settings: dict) -> None:
        self._started = time.monotonic()
        folder = self.root / mission_id
        folder.mkdir(parents=True, exist_ok=True)
        self._stop = self._ctx.Event()
        self._process = self._ctx.Process(target=self._worker, args=(str(folder), settings, self._stop), daemon=True)
        self._process.start()
