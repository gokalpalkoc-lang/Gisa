"""Flat-earth local coordinates (north, east in metres), fine below a few km."""
import math
from typing import NamedTuple

M_PER_DEG_LAT = 111_320.0


class LatLon(NamedTuple):
    lat: float
    lon: float


class NE(NamedTuple):
    n: float
    e: float


def to_local(origin: LatLon, p: LatLon) -> NE:
    return NE(
        (p.lat - origin.lat) * M_PER_DEG_LAT,
        (p.lon - origin.lon) * M_PER_DEG_LAT * math.cos(math.radians(origin.lat)),
    )


def to_latlon(origin: LatLon, p: NE) -> LatLon:
    return LatLon(
        origin.lat + p.n / M_PER_DEG_LAT,
        origin.lon + p.e / (M_PER_DEG_LAT * math.cos(math.radians(origin.lat))),
    )


def dist(a: NE, b: NE) -> float:
    return math.hypot(a.n - b.n, a.e - b.e)


def bearing_deg(a: NE, b: NE) -> float:
    return math.degrees(math.atan2(b.e - a.e, b.n - a.n)) % 360


def wrap180(deg: float) -> float:
    return (deg + 180) % 360 - 180
