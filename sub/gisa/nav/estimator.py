"""Position estimate: GPS on the surface, dead reckoning below it.

The gap between a dead-reckoned position and the next fix is used to estimate
water current, which improves the following dive.
"""
import math

from ..config import VehicleConfig
from ..geo import NE, LatLon, dist, to_local


class Estimator:
    SPEED_LAG_S = 2.0
    MAX_CURRENT = 0.25

    def __init__(self, cfg: VehicleConfig, origin: LatLon, start: LatLon):
        self.cfg, self.origin = cfg, origin
        self.pos = to_local(origin, start)
        self.speed = 0.0
        self.current = NE(0.0, 0.0)
        self.last_fix_t: float | None = None
        self.last_surprise_m = 0.0
        self._t: float | None = None

    def update(self, t: float, heading: float | None, surge: float, gps) -> None:
        dt = max(0.0, min(1.0, t - self._t)) if self._t is not None else 0.0
        self._t = t
        self.speed += (surge * self.cfg.speed_at_full_surge - self.speed) * min(1.0, dt / self.SPEED_LAG_S)
        if heading is not None:
            h = math.radians(heading)
            self.pos = NE(
                self.pos.n + (self.speed * math.cos(h) + self.current.n) * dt,
                self.pos.e + (self.speed * math.sin(h) + self.current.e) * dt,
            )
        if gps and gps.error_m <= self.cfg.max_gps_error_m:
            self._apply_fix(t, to_local(self.origin, gps.pos))

    def _apply_fix(self, t: float, fix: NE) -> None:
        gap = t - self.last_fix_t if self.last_fix_t is not None else 0.0
        self.last_fix_t = t
        if gap > 5.0:  # first fix after a dive
            self.last_surprise_m = dist(fix, self.pos)
            if gap > 20.0:
                n = self.current.n + 0.5 * (fix.n - self.pos.n) / gap
                e = self.current.e + 0.5 * (fix.e - self.pos.e) / gap
                scale = min(1.0, self.MAX_CURRENT / max(1e-9, math.hypot(n, e)))
                self.current = NE(n * scale, e * scale)
            self.pos = fix
        else:
            k = 0.2
            self.pos = NE(self.pos.n + k * (fix.n - self.pos.n), self.pos.e + k * (fix.e - self.pos.e))
