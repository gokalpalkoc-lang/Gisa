"""Boundary between mission code and hardware (real or simulated)."""
from dataclasses import dataclass
from typing import Optional, Protocol

from ..geo import LatLon


@dataclass(frozen=True)
class GpsFix:
    pos: LatLon
    error_m: float


@dataclass(frozen=True)
class SensorFrame:
    """One sample. None means the sensor has no valid reading right now."""

    t: float  # monotonic seconds
    depth_m: Optional[float]
    heading_deg: Optional[float]
    altitude_m: Optional[float]
    gps: Optional[GpsFix]
    battery_pct: float
    storage_free_mb: float
    leak: bool = False
    weight_released: bool = False
    # Set when the microcontroller has taken over; motors stay off until reset.
    mcu_fault: Optional[str] = None
    mcu_ok: bool = True


@dataclass(frozen=True)
class Command:
    """Normalised -1..1. surge: forward, yaw: clockwise, heave: down."""

    surge: float = 0.0
    yaw: float = 0.0
    heave: float = 0.0
    release_weight: bool = False
    strobe: bool = False
    lights: bool = False
    recording: bool = False
    advertise: bool = False


class Vehicle(Protocol):
    def read(self) -> SensorFrame: ...

    def write(self, command: Command) -> None:
        """Apply a command. Each call is also the heartbeat."""
