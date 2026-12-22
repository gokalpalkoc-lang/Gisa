"""The mission handshake, independent of Bluetooth or TCP."""
import json
import logging
import re
import secrets
import time
from typing import Callable, Optional

from ..mission.executive import AT_REST, Executive
from ..mission.model import MissionError, parse_mission
from .wire import Message, WireError, decode, encode, verified

log = logging.getLogger(__name__)
TO_SUB, TO_APP = "app", "sub"  # direction is part of the signature


class Session:
    """One phone at a time. handle() takes a message and sends replies through `send`.

    `send` returns False when the link is gone. `footage` starts the download server
    without blocking and calls back with its details, or None if it failed.
    """

    LINK_TIMEOUT_S = 10.0

    def __init__(
        self,
        key: bytes,
        executive: Executive,
        send: Callable[[bytes], bool],
        footage: Callable[[Callable[[Optional[dict]], None]], None] = lambda done: done(None),
        clock: Callable[[], float] = time.monotonic,
    ):
        self._key, self._ex, self._send, self._footage, self._clock = key, executive, send, footage, clock
        self._session: Optional[str] = None
        self._in = self._out = 0
        self._last_heard = 0.0

    @property
    def active(self) -> bool:
        return self._session is not None

    def closed(self) -> None:
        """The transport lost its connection."""
        self._session = None
        self._ex.link_lost()

    def tick(self) -> None:
        if self.active and self._clock() - self._last_heard > self.LINK_TIMEOUT_S:
            self.closed()

    def reply(self, kind: str, **body) -> bool:
        if not self.active:
            return False
        m = Message(self._session, self._out, kind, json.dumps(body, separators=(",", ":")))
        self._out += 1
        return self._send(encode(self._key, TO_APP, m))

    def handle(self, data: bytes) -> None:
        try:
            m, received = decode(data)
        except WireError as e:
            log.warning("ignored malformed message: %s", e)
            return
        if m.type == "hello":
            return self._hello(m)
        if not self.active or m.session != self._session or not verified(self._key, TO_SUB, m, received):
            log.warning("ignored unauthenticated message")
            return
        if m.seq < self._in:
            log.warning("ignored repeated message")
            return
        self._in = m.seq + 1
        self._last_heard = self._clock()
        handler = getattr(self, f"_on_{m.type}", None)
        if handler is None:
            self.reply("error", message="Unknown request")
        else:
            handler(m.body)

    def _hello(self, m: Message) -> None:
        # Unsigned: it only starts a session. The random part stops old messages being replayed.
        if not re.fullmatch(r"[0-9a-f]{16}", m.session):
            return
        self._ex.link_lost()
        self._session = secrets.token_hex(8) + m.session
        self._in = self._out = 0
        self._last_heard = self._clock()
        self.reply("welcome", name=self._ex.cfg.name, status=self._ex.status())

    def _on_status(self, _: str) -> None:
        self.reply("status", **self._ex.status())

    def _on_mission(self, body: str) -> None:
        try:
            understood, problems = self._ex.submit(parse_mission(body))
        except MissionError as e:
            understood, problems = None, [str(e)]
        if understood:
            self.reply("understood", **understood)
        else:
            self.reply("rejected", problems=problems)

    def _on_launch(self, body: str) -> None:
        try:
            raw = json.loads(body)
            mission_id, plan = raw["mission_id"], raw["plan"]
        except (ValueError, KeyError, TypeError, RecursionError):
            return self._refuse(["Launch request is malformed"])
        problems = self._ex.launch(mission_id, plan)
        if problems:
            return self._refuse(problems)
        if not self.reply("launch_ack", countdown_s=self._ex.cfg.countdown_s):
            self._ex.cancel()  # the phone never heard us, so do not go

    def _refuse(self, problems: list[str]) -> None:
        self.reply("rejected", problems=problems)

    def _on_cancel(self, _: str) -> None:
        self.reply("cancelled", ok=self._ex.cancel())

    def _on_abort(self, _: str) -> None:
        self.reply("aborting", ok=self._ex.abort("Aborted from the phone"))

    def _on_footage(self, _: str) -> None:
        if self._ex.state not in AT_REST:
            return self.reply("error", message="Footage is available after the mission")
        session = self._session

        def done(details: Optional[dict]) -> None:
            if self._session != session:
                return
            if details is None:
                self.reply("error", message="Could not start the footage download")
            else:
                self.reply("footage", **details)

        self._footage(done)
