"""Vehicle limits and tuning.

Every number here is a starting guess until pool tests (Phase 5) replace it.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class VehicleConfig:
    name: str = "gisa-01"

    # Mission limits
    max_mission_depth_m: float = 8.0
    hard_depth_limit_m: float = 10.0  # enforced by the microcontroller
    min_mission_depth_m: float = 0.5
    min_leg_spacing_m: float = 1.0
    max_leg_spacing_m: float = 20.0
    max_range_from_home_m: float = 300.0
    max_launch_distance_m: float = 50.0
    max_duration_s: int = 3 * 3600
    max_dives: int = 100

    # Motion
    speed_at_full_surge: float = 0.6  # m/s, used for dead reckoning
    cruise_surge: float = 0.7
    vertical_speed: float = 0.15  # m/s, used for estimates and timeouts
    max_submerged_run_m: float = 40.0  # distance between GPS fixes
    waypoint_radius_m: float = 1.5
    surface_radius_m: float = 2.5
    home_radius_m: float = 4.0

    # Depth and bottom
    surface_depth_m: float = 0.25
    depth_tolerance_m: float = 0.3
    max_depth_overshoot_m: float = 1.5
    min_altitude_m: float = 0.8  # follow the bottom at this distance
    critical_altitude_m: float = 0.35  # climb immediately
    climb_m: float = 1.0

    # GPS
    max_gps_error_m: float = 4.0
    fix_hold_s: float = 3.0
    gps_timeout_s: float = 90.0
    surface_dead_reckoning_s: float = 15.0
    max_fix_surprise_m: float = 15.0

    # Energy
    battery_wh: float = 150.0
    cruise_power_w: float = 60.0
    return_reserve_pct: float = 25.0
    critical_battery_pct: float = 10.0  # enforced by the microcontroller

    # Timing
    countdown_s: float = 30.0
    heartbeat_timeout_s: float = 2.0  # enforced by the microcontroller
    sensor_timeout_s: float = 3.0
    no_progress_s: float = 120.0

    video_mb_per_s_1080p: float = 1.5
    video_mb_per_s_720p: float = 0.8

    @property
    def cruise_speed(self) -> float:
        return self.speed_at_full_surge * self.cruise_surge
