"""Turns an area into dives: back-and-forth lines cut into short submerged runs."""
import hashlib
import json
import math
from dataclasses import dataclass

from ..config import VehicleConfig
from ..geo import NE, LatLon, bearing_deg, dist, to_latlon, to_local
from .model import Mission


@dataclass(frozen=True)
class Plan:
    origin: LatLon  # home; all local coordinates are relative to it
    dives: tuple[tuple[NE, ...], ...]
    distance_m: float
    submerged_m: float
    duration_s: float
    battery_pct: float
    video_mb: float
    digest: str


def _rotate(p: NE, angle: float) -> NE:
    c, s = math.cos(angle), math.sin(angle)
    return NE(c * p.n + s * p.e, -s * p.n + c * p.e)


def survey_lines(area: list[NE], spacing: float) -> list[tuple[NE, NE]]:
    """Parallel lines inside the polygon, along its longest edge."""
    edges = list(zip(area, area[1:] + area[:1]))
    a, b = max(edges, key=lambda edge: dist(*edge))
    angle = math.radians(bearing_deg(a, b))
    poly = [_rotate(p, angle) for p in area]  # lines now run along n
    low, high = min(p.e for p in poly), max(p.e for p in poly)
    count = max(1, math.ceil((high - low) / spacing))
    step = (high - low) / count
    lines = []
    for i in range(count):
        e = low + (i + 0.5) * step
        cuts = sorted(
            p.n + (e - p.e) / (q.e - p.e) * (q.n - p.n)
            for p, q in zip(poly, poly[1:] + poly[:1])
            if (p.e <= e) != (q.e <= e)
        )
        segments = [(NE(x, e), NE(y, e)) for x, y in zip(cuts[::2], cuts[1::2]) if y - x > 0.5]
        if i % 2:
            segments = [(y, x) for x, y in reversed(segments)]
        lines += [(_rotate(x, -angle), _rotate(y, -angle)) for x, y in segments]
    return lines


def split_into_dives(lines: list[tuple[NE, NE]], max_run: float) -> list[tuple[NE, ...]]:
    dives: list[list[NE]] = []
    run = 0.0
    for start, end in lines:
        # Join to the previous line only if the hop and some useful survey fit.
        hop = dist(dives[-1][-1], start) if dives else math.inf
        if run + hop + min(5.0, dist(start, end)) <= max_run:
            dives[-1].append(start)
            run += hop
        else:
            dives.append([start])
            run = 0.0
        here, left = start, dist(start, end)
        while left > 1e-6:
            part = min(left, max_run - run)
            here = NE(here.n + (end.n - here.n) * part / left, here.e + (end.e - here.e) * part / left)
            dives[-1].append(here)
            run += part
            left -= part
            if left > 1e-6:
                dives.append([here])
                run = 0.0
    return [tuple(d) for d in dives]


def make_plan(mission: Mission, cfg: VehicleConfig, start: LatLon | None = None) -> Plan:
    origin = mission.home
    area = [to_local(origin, p) for p in mission.area]
    lines = survey_lines(area, mission.leg_spacing_m)
    here = to_local(origin, start) if start else NE(0, 0)
    if lines and dist(here, lines[-1][1]) < dist(here, lines[0][0]):
        lines = [(b, a) for a, b in reversed(lines)]
    dives = split_into_dives(lines, cfg.max_submerged_run_m)

    submerged = surface = 0.0
    for dive in dives:
        surface += dist(here, dive[0])
        submerged += sum(dist(a, b) for a, b in zip(dive, dive[1:]))
        here = dive[-1]
    surface += dist(here, NE(0, 0))
    distance = submerged + surface
    # Each dive: down, up, a GPS fix and time to turn.
    per_dive = 2 * mission.depth_m / cfg.vertical_speed + cfg.fix_hold_s + 25
    duration = 1.2 * distance / cfg.cruise_speed + len(dives) * per_dive
    battery = duration / 3600 * cfg.cruise_power_w / cfg.battery_wh * 100
    rate = cfg.video_mb_per_s_1080p if mission.camera.resolution == "1080p" else cfg.video_mb_per_s_720p
    video = 1.5 * submerged / cfg.cruise_speed * rate
    route = [[[round(p.n, 2), round(p.e, 2)] for p in d] for d in dives]
    digest = hashlib.sha256(json.dumps([mission.mission_id, mission.depth_m, route]).encode()).hexdigest()[:16]
    return Plan(origin, tuple(dives), distance, submerged, duration, battery, video, digest)


def summary(mission: Mission, plan: Plan) -> dict:
    """What the sub understood, in the form the app shows before Launch."""

    def point(p: NE) -> list[float]:
        ll = to_latlon(plan.origin, p)
        return [round(ll.lat, 6), round(ll.lon, 6)]

    return {
        "mission_id": mission.mission_id,
        "plan": plan.digest,
        "route": [[point(p) for p in d] for d in plan.dives],
        "depth_m": mission.depth_m,
        "dives": len(plan.dives),
        "distance_m": round(plan.distance_m),
        "duration_s": round(plan.duration_s),
        "battery_pct": round(plan.battery_pct, 1),
        "video_mb": round(plan.video_mb),
    }
