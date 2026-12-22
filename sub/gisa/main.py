"""Onboard program. For now it runs against the simulator:

    python -m gisa.main --sim --tcp 127.0.0.1:7700 --speed 10

The control loop is the heartbeat. If it fails, the process exits, the microcontroller
notices the silence and brings the sub up. Nothing here may block the loop.
"""
import argparse
import asyncio
import dataclasses
import logging
import sys
from pathlib import Path

from .comms.session import Session
from .comms.wifi_transfer import FootageServer
from .config import VehicleConfig
from .hal.interfaces import Vehicle
from .journal import Journal
from .mission.executive import AT_REST, Executive, State
from .pairing import load_or_create, pairing_text
from .perception.recorder import Recorder

log = logging.getLogger("gisa")
STEP_S = 0.1


class App:
    def __init__(self, cfg: VehicleConfig, key: bytes, data: Path, vehicle: Vehicle, footage: FootageServer, make_link,
                 steps_per_tick: int = 1):
        self.cfg, self.vehicle, self.footage = cfg, vehicle, footage
        self._steps = steps_per_tick  # above 1 only to speed up the simulator
        self.journal = Journal(data)
        self.recorder = Recorder(self.journal.footage)
        self.executive = Executive(cfg, self._event)
        self.session = Session(key, self.executive, lambda d: self.link.send(d), self._start_footage)
        self.link = make_link(self.session.handle, self.session.closed)
        self._tasks: set[asyncio.Task] = set()
        self._link_task: asyncio.Task | None = None
        self._link_on = False
        self._last_track = 0.0

    def _event(self, event: str, data: dict) -> None:
        log.info("%s %s", event, data)
        frame = self.executive.frame
        self.journal.write(frame.t if frame else 0.0, event, data)

    def _background(self, coroutine) -> asyncio.Task:
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _start_footage(self, done) -> None:
        async def run():
            try:
                details = await asyncio.to_thread(self.footage.start)
            except Exception:
                log.exception("could not start the footage server")
                details = None
            done(details)

        self._background(run())

    async def _switch_link(self, on: bool) -> None:
        try:
            await asyncio.wait_for(self.link.start() if on else self.link.stop(), 15)
            self._link_on = on
        except Exception:
            log.exception("could not switch the phone link; retrying")
            await asyncio.sleep(2)

    def boot(self) -> None:
        self.vehicle.write(self.executive.step(self.vehicle.read()))
        if self.journal.interrupted():
            self.executive.recover_after_restart()
            self.journal.end()

    def step(self) -> None:
        ex, before = self.executive, self.executive.state
        frame = self.vehicle.read()
        command = ex.step(frame)
        self.vehicle.write(command)
        after = ex.state

        if before is State.COUNTDOWN and after is State.SURFACE_FIX:
            self.journal.begin(ex.mission.mission_id)
            self.session.reply("departing")
            self._background(asyncio.to_thread(self.footage.stop))
        elif before not in AT_REST and after is State.RECOVERY:
            self._event("finished", {"outcome": ex.outcome, "reason": ex.reason})
            self.journal.end()
        if after not in AT_REST and frame.t - self._last_track >= 1:
            self._last_track = frame.t
            pos = ex.position()
            self.journal.write(
                frame.t, "track",
                {"state": after.value, "depth_m": frame.depth_m, "altitude_m": frame.altitude_m,
                 "heading": frame.heading_deg, "battery_pct": round(frame.battery_pct, 1), "pos": pos,
                 "surge": command.surge, "yaw": command.yaw, "heave": command.heave},
            )  # fmt: skip
        camera = dataclasses.asdict(ex.mission.camera) if ex.mission else {}
        self.recorder.update(command.recording, ex.mission.mission_id if ex.mission else None, camera)
        self.session.tick()
        if command.advertise != self._link_on and (self._link_task is None or self._link_task.done()):
            self._link_task = self._background(self._switch_link(command.advertise))

    async def run(self) -> None:
        self.boot()
        loop = asyncio.get_running_loop()
        due = loop.time()
        try:
            while True:
                for _ in range(self._steps):
                    self.step()
                due = max(due + STEP_S, loop.time())
                await asyncio.sleep(due - loop.time())
        finally:
            self.recorder.update(False, None, {})
            await self.link.stop()
            await asyncio.to_thread(self.footage.stop)


class SimulatedVehicle:
    def __init__(self, world):
        self.world = world

    def read(self):
        self.world.advance(STEP_S)
        return self.world.read()

    def write(self, command) -> None:
        self.world.write(command)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sim", action="store_true", help="use the simulated craft (required until Phase 3)")
    ap.add_argument("--speed", type=int, default=1, choices=range(1, 51), metavar="1..50", help="simulation speed")
    ap.add_argument("--fault", action="append", default=[], metavar="NAME@SECONDS")
    ap.add_argument("--home", default="40.0,32.0", help="simulated launch position, lat,lon")
    ap.add_argument("--tcp", metavar="HOST:PORT", help="development link instead of Bluetooth")
    ap.add_argument("--no-hotspot", action="store_true", help="serve footage on the current network")
    ap.add_argument("--data", type=Path, default=Path("data"))
    args = ap.parse_args()
    if not args.sim:
        ap.error("real hardware is not supported yet, use --sim")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from sim.world import World

    from .geo import LatLon

    cfg = VehicleConfig()
    faults = {n: float(t or 0) for n, _, t in (f.partition("@") for f in args.fault)}
    world = World(cfg, home=LatLon(*map(float, args.home.split(","))), faults=faults)
    key = load_or_create(args.data / "pairing.key")
    if args.tcp:
        from .comms.tcp_server import TcpLink

        host, _, port = args.tcp.rpartition(":")

        def make_link(message, close):
            return TcpLink(host, int(port), message, close)
    else:
        host = "0.0.0.0"
        from .comms.ble_server import BleLink

        def make_link(message, close):
            return BleLink(cfg.name, message, close)

    data = args.data
    footage = FootageServer(data / "missions", key, cfg.name, host=host, hotspot=not (args.no_hotspot or args.tcp))
    app = App(cfg, key, data, SimulatedVehicle(world), footage, make_link, args.speed)
    print(f"Pairing code: {pairing_text(cfg.name, key)}", flush=True)
    try:
        asyncio.run(app.run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
