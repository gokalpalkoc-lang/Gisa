"""Mission data, parsed strictly from the app's JSON."""
import json
import math
import re
from dataclasses import dataclass

from ..geo import LatLon

FIELDS = {"version", "mission_id", "area", "home", "depth_m", "leg_spacing_m", "max_duration_s", "camera"}


class MissionError(ValueError):
    pass


@dataclass(frozen=True)
class Camera:
    resolution: str
    fps: int
    lights: bool


@dataclass(frozen=True)
class Mission:
    mission_id: str
    area: tuple[LatLon, ...]
    home: LatLon
    depth_m: float
    leg_spacing_m: float
    max_duration_s: int
    camera: Camera


def _number(value, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MissionError(f"{name} must be a number")
    try:
        value = float(value)
    except OverflowError:
        raise MissionError(f"{name} is out of range") from None
    if not math.isfinite(value):
        raise MissionError(f"{name} must be finite")
    return value


def _integer(value, name: str) -> int:
    value = _number(value, name)
    if value != int(value):
        raise MissionError(f"{name} must be a whole number")
    return int(value)


def _object(value, name: str, fields: set) -> dict:
    if not isinstance(value, dict):
        raise MissionError(f"{name} must be an object")
    if set(value) != fields:
        wrong = ", ".join(sorted(map(str, set(value) ^ fields)))
        raise MissionError(f"{name} has missing or unknown fields: {wrong}")
    return value


def _point(value, name: str) -> LatLon:
    value = _object(value, name, {"lat", "lon"})
    lat, lon = _number(value["lat"], f"{name}.lat"), _number(value["lon"], f"{name}.lon")
    if abs(lat) > 85 or abs(lon) > 180:
        raise MissionError(f"{name} is not a valid position")
    return LatLon(lat, lon)


def parse_mission(text: str) -> Mission:
    try:
        raw = json.loads(text)
    except (ValueError, RecursionError):
        raise MissionError("mission is not valid JSON") from None
    raw = _object(raw, "mission", FIELDS)
    if isinstance(raw["version"], bool) or raw["version"] != 1:
        raise MissionError("unsupported mission version")
    mission_id = raw["mission_id"]
    if not isinstance(mission_id, str) or not re.fullmatch(r"[A-Za-z0-9-]{8,64}", mission_id):
        raise MissionError("mission_id is invalid")
    area = raw["area"]
    if not isinstance(area, list) or not 3 <= len(area) <= 20:
        raise MissionError("area must have 3 to 20 points")
    depth, spacing = _number(raw["depth_m"], "depth_m"), _number(raw["leg_spacing_m"], "leg_spacing_m")
    if depth <= 0 or spacing <= 0:
        raise MissionError("depth_m and leg_spacing_m must be positive")
    duration = _integer(raw["max_duration_s"], "max_duration_s")
    if duration < 60:
        raise MissionError("max_duration_s must be at least 60")
    cam = _object(raw["camera"], "camera", {"resolution", "fps", "lights"})
    if cam["resolution"] not in ("720p", "1080p"):
        raise MissionError("camera.resolution must be 720p or 1080p")
    fps = _integer(cam["fps"], "camera.fps")
    if not 5 <= fps <= 30:
        raise MissionError("camera.fps must be 5 to 30")
    if not isinstance(cam["lights"], bool):
        raise MissionError("camera.lights must be true or false")
    return Mission(
        mission_id,
        tuple(_point(p, f"area[{i}]") for i, p in enumerate(area)),
        _point(raw["home"], "home"),
        depth,
        spacing,
        duration,
        Camera(cam["resolution"], fps, cam["lights"]),
    )
