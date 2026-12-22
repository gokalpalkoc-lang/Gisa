"""Heading, depth and line-following control."""
import math

from ..geo import NE, bearing_deg, dist, wrap180


def clamp(x: float, limit: float = 1.0) -> float:
    return max(-limit, min(limit, x))


class HeadingController:
    def __init__(self, kp: float = 0.02, kd: float = 0.02):
        self.kp, self.kd = kp, kd
        self._last: tuple[float, float] | None = None

    def update(self, t: float, heading: float, target: float) -> float:
        rate = 0.0
        if self._last and 0 < t - self._last[0] < 1:
            rate = wrap180(heading - self._last[1]) / (t - self._last[0])
        self._last = (t, heading)
        return clamp(self.kp * wrap180(target - heading) - self.kd * rate)


class DepthController:
    """PI control; the integral learns the constant push needed against buoyancy."""

    def __init__(self, kp: float = 1.2, ki: float = 0.15):
        self.kp, self.ki = kp, ki
        self.integral = 0.0
        self._t: float | None = None

    def reset(self) -> None:
        self.integral, self._t = 0.0, None

    def update(self, t: float, depth: float, target: float) -> float:
        dt = min(1.0, t - self._t) if self._t is not None else 0.0
        self._t = t
        error = target - depth
        if abs(error) < 1.0:  # avoid wind-up on long moves
            self.integral = clamp(self.integral + self.ki * error * dt, 0.6)
        return clamp(self.kp * error + self.integral)


def follow_line(start: NE, end: NE, pos: NE, radius: float, lookahead: float = 4.0) -> tuple[float, bool]:
    """Returns (heading to steer, reached the end)."""
    length = dist(start, end)
    if length < 1e-6:
        return bearing_deg(pos, end), True
    un, ue = (end.n - start.n) / length, (end.e - start.e) / length
    along = (pos.n - start.n) * un + (pos.e - start.e) * ue
    if along >= length or dist(pos, end) < radius:
        return bearing_deg(start, end), True
    aim = min(length, max(0.0, along) + lookahead)
    return bearing_deg(pos, NE(start.n + un * aim, start.e + ue * aim)), False


def surge_for(heading: float, target: float, cruise: float) -> float:
    """Slow down while turning."""
    return cruise * max(0.0, math.cos(math.radians(wrap180(target - heading)))) ** 2
