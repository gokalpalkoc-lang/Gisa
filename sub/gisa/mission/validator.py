"""Decides whether the sub can safely accept a mission. Returns every problem found."""
from ..config import VehicleConfig
from ..geo import NE, dist, to_local
from ..hal.interfaces import SensorFrame
from .model import Mission
from .planner import Plan, make_plan


def health_problems(frame: SensorFrame, cfg: VehicleConfig) -> list[str]:
    out = []
    if frame.leak:
        out.append("Leak detected")
    if not frame.mcu_ok:
        out.append("Safety controller is not responding")
    if frame.mcu_fault:
        out.append(f"Safety controller fault: {frame.mcu_fault}")
    if frame.weight_released:
        out.append("Drop weight is not attached")
    if frame.depth_m is None:
        out.append("Depth sensor has no reading")
    elif frame.depth_m > cfg.surface_depth_m:
        out.append("Sub is not at the surface")
    if frame.heading_deg is None:
        out.append("Compass has no reading")
    if frame.gps is None or frame.gps.error_m > cfg.max_gps_error_m:
        out.append("No accurate GPS fix")
    return out


def _cross(o: NE, a: NE, b: NE) -> float:
    return (a.n - o.n) * (b.e - o.e) - (a.e - o.e) * (b.n - o.n)


def _self_intersects(poly: list[NE]) -> bool:
    n = len(poly)
    for i in range(n):
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            a, b, c, d = poly[i], poly[(i + 1) % n], poly[j], poly[(j + 1) % n]
            if _cross(a, b, c) * _cross(a, b, d) < 0 and _cross(c, d, a) * _cross(c, d, b) < 0:
                return True
    return False


def validate(mission: Mission, frame: SensorFrame, cfg: VehicleConfig) -> tuple[Plan | None, list[str]]:
    problems = health_problems(frame, cfg)
    if not cfg.min_mission_depth_m <= mission.depth_m <= cfg.max_mission_depth_m:
        problems.append(f"Depth must be {cfg.min_mission_depth_m:g} to {cfg.max_mission_depth_m:g} m")
    if not cfg.min_leg_spacing_m <= mission.leg_spacing_m <= cfg.max_leg_spacing_m:
        problems.append(f"Line spacing must be {cfg.min_leg_spacing_m:g} to {cfg.max_leg_spacing_m:g} m")
    if mission.max_duration_s > cfg.max_duration_s:
        problems.append(f"Time limit must be at most {cfg.max_duration_s // 60} minutes")

    area = [to_local(mission.home, p) for p in mission.area]
    if max(dist(p, NE(0, 0)) for p in area) > cfg.max_range_from_home_m:
        problems.append(f"Area must be within {cfg.max_range_from_home_m:g} m of home")
    if _self_intersects(area):
        problems.append("Area outline crosses itself")
    if frame.gps and dist(to_local(mission.home, frame.gps.pos), NE(0, 0)) > cfg.max_launch_distance_m:
        problems.append(f"Sub must be within {cfg.max_launch_distance_m:g} m of home to launch")
    if problems:
        return None, problems  # planning needs sane geometry

    plan = make_plan(mission, cfg, frame.gps.pos)
    if not plan.dives:
        return None, ["Area is too small to survey"]
    if len(plan.dives) > cfg.max_dives:
        problems.append(f"Mission needs {len(plan.dives)} dives, the limit is {cfg.max_dives}")
    if plan.duration_s > mission.max_duration_s:
        problems.append(
            f"Mission needs about {plan.duration_s / 60:.0f} minutes, over its {mission.max_duration_s / 60:.0f} minute limit"
        )
    available = frame.battery_pct - cfg.return_reserve_pct
    if plan.battery_pct > available:
        problems.append(f"Mission needs about {plan.battery_pct:.0f}% battery, only {max(0, available):.0f}% is usable")
    if plan.video_mb > frame.storage_free_mb * 0.9:
        problems.append("Not enough free storage for the footage")
    return (None if problems else plan), problems
