"""Simulated lake, craft and safety microcontroller, with fault injection.

The mission code sees only noisy sensor frames; tests judge it on the true state.
"""
import math
import random
from dataclasses import dataclass, field

from gisa.config import VehicleConfig
from gisa.geo import NE, LatLon, to_latlon
from gisa.hal.interfaces import Command, GpsFix, SensorFrame

FAULTS = {
    "pi_crash",  # commands stop arriving
    "leak",
    "gps_loss",
    "altimeter_loss",
    "depth_loss",
    "depth_frozen",
    "compass_loss",
    "battery_low",  # drops to just under the return reserve
    "battery_critical",
    "heave_failure",  # vertical thruster dead
    "sink",  # flooding: needs the weight dropped to rise
    "snagged",  # held in place horizontally
    "storage_full",
}


@dataclass
class World:
    cfg: VehicleConfig = field(default_factory=VehicleConfig)
    home: LatLon = LatLon(40.0, 32.0)
    seed: int = 0
    start: NE = NE(0, 0)
    bottom_m: float = 9.0
    bottom_slope: float = 0.0  # metres shallower per metre north
    current: NE = NE(0, 0)
    speed_scale: float = 1.0  # true speed / speed assumed by dead reckoning
    compass_bias_deg: float = 0.0
    battery_pct: float = 100.0
    faults: dict[str, float] = field(default_factory=dict)  # name -> start time

    def __post_init__(self):
        unknown = set(self.faults) - FAULTS
        if unknown:
            raise ValueError(f"unknown faults: {unknown}")
        self.rng = random.Random(self.seed)
        self.t = 0.0
        self.pos = self.start
        self.depth = 0.0
        self.max_depth = 0.0
        self.heading = self.rng.uniform(0, 360)
        self.speed = self.v_depth = self.yaw_rate = 0.0
        self.weight_released = False
        self.mcu_fault: str | None = None
        self.storage_mb = 20_000.0
        self.hit_bottom = False
        self._command = Command()
        self._heard = 0.0
        self._gps_ready = 0.0
        self._frozen_depth: float | None = None

    def fault(self, name: str) -> bool:
        return name in self.faults and self.t >= self.faults[name]

    def bottom(self, p: NE | None = None) -> float:
        p = p or self.pos
        return max(0.5, self.bottom_m - self.bottom_slope * p.n)

    # ---- Vehicle interface ----

    def write(self, command: Command) -> None:
        if not self.fault("pi_crash"):
            self._command = command
            self._heard = self.t

    def read(self) -> SensorFrame:
        r, cfg = self.rng, self.cfg
        depth = max(0.0, self.depth + r.gauss(0, 0.02))
        if self.fault("depth_frozen"):
            if self._frozen_depth is None:
                self._frozen_depth = depth
            depth = self._frozen_depth
        if self.depth > 0.3 or self.fault("gps_loss"):
            self._gps_ready = self.t + r.uniform(3, 12)  # time to reacquire
        gps = None
        if self.t >= self._gps_ready:
            seen = NE(self.pos.n + r.gauss(0, 0.8), self.pos.e + r.gauss(0, 0.8))
            gps = GpsFix(to_latlon(self.home, seen), 1.5)
        altitude = self.bottom() - self.depth
        return SensorFrame(
            t=self.t,
            depth_m=None if self.fault("depth_loss") else depth,
            heading_deg=None
            if self.fault("compass_loss")
            else (self.heading + self.compass_bias_deg + r.gauss(0, 0.5)) % 360,
            altitude_m=None if self.fault("altimeter_loss") else max(0.0, altitude + r.gauss(0, 0.03)),
            gps=gps,
            battery_pct=self.battery_pct,
            storage_free_mb=0.0 if self.fault("storage_full") else self.storage_mb,
            leak=self.fault("leak"),
            weight_released=self.weight_released,
            mcu_fault=self.mcu_fault,
        )

    # ---- physics ----

    def _microcontroller(self) -> None:
        """Reference behaviour for the Phase 3 firmware. Faults latch."""
        if self.mcu_fault is None:
            if self.t - self._heard > self.cfg.heartbeat_timeout_s:
                self.mcu_fault = "heartbeat lost"
            elif self.fault("leak"):
                self.mcu_fault = "leak"
            elif self.depth > self.cfg.hard_depth_limit_m:
                self.mcu_fault = "depth limit"
            elif self.battery_pct <= self.cfg.critical_battery_pct:
                self.mcu_fault = "battery critical"
        if self.mcu_fault or self._command.release_weight:
            self.weight_released = True

    def advance(self, dt: float) -> None:
        self.t += dt
        if self.fault("battery_low"):
            self.battery_pct = min(self.battery_pct, self.cfg.return_reserve_pct - 1)
        if self.fault("battery_critical"):
            self.battery_pct = min(self.battery_pct, self.cfg.critical_battery_pct - 1)
        self._microcontroller()
        c = Command() if self.mcu_fault else self._command
        heave = 0.0 if self.fault("heave_failure") else c.heave

        full = self.cfg.speed_at_full_surge * self.speed_scale
        self.speed += (c.surge * full - self.speed) * dt / 2.0
        self.yaw_rate += (c.yaw * 31 - self.yaw_rate) * dt / 0.5
        self.heading = (self.heading + self.yaw_rate * dt) % 360
        h = math.radians(self.heading)
        if not (self.fault("snagged") and self.depth > 0.3):
            self.pos = NE(
                self.pos.n + (self.speed * math.cos(h) + self.current.n) * dt,
                self.pos.e + (self.speed * math.sin(h) + self.current.e) * dt,
            )

        # Terminal-velocity model, positive is down: 0.246 m/s diving, 0.308 m/s rising (KTR table 13).
        # The drop weight is our addition; the KTR design does not have one.
        rise = 0.031 + (0.45 if self.weight_released else 0.0) - (0.45 if self.fault("sink") else 0.0)
        self.v_depth += (heave * 0.277 - rise - self.v_depth) * dt / 1.0
        self.depth = max(0.0, self.depth + self.v_depth * dt)
        if self.depth == 0.0:
            self.v_depth = max(0.0, self.v_depth)
        if self.depth >= self.bottom():
            self.depth, self.v_depth, self.hit_bottom = self.bottom(), 0.0, True
        self.max_depth = max(self.max_depth, self.depth)

        load = 130 + 500 * abs(c.surge) ** 3 + 200 * abs(heave) ** 3 + 20 * c.lights  # motor ratings from KTR figure 16
        self.battery_pct = max(0.0, self.battery_pct - load * dt / 3600 / self.cfg.battery_wh * 100)
        if c.recording:
            self.storage_mb -= 1.5 * dt
