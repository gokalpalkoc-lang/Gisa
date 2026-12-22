"""Arm socket: decides when the socket may be powered. See protocol/arm_socket.md.

Each tool carries an ID resistor, so it is recognised before any power is applied.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Tool:
    name: str
    id_ratio: float  # ID pin voltage divided by its supply
    max_current_a: float


TOOLS = (Tool("gripper", 0.25, 3.0), Tool("water_sampler", 0.50, 2.0))
EMPTY_ABOVE = 0.95
TOLERANCE = 0.04


class ArmSocket:
    STABLE_S = 1.0

    def __init__(self):
        self.tool: Tool | None = None
        self.fault: str | None = None
        self._seen: Tool | None = None
        self._since = 0.0

    def update(self, t: float, id_ratio: float, current_a: float) -> bool:
        """Returns whether socket power may be on. A fault clears when the tool is removed."""
        if id_ratio > EMPTY_ABOVE:
            self.tool = self.fault = self._seen = None
            return False
        match = next((x for x in TOOLS if abs(id_ratio - x.id_ratio) <= TOLERANCE), None)
        if match is not self._seen:
            self._seen, self._since, self.tool = match, t, None
        if match and self.tool is None and t - self._since >= self.STABLE_S:
            self.tool = match
        if self.tool and current_a > self.tool.max_current_a:
            self.fault = "overcurrent"
        return self.tool is not None and self.fault is None


@dataclass
class SimulatedArm:
    """Electrical stand-in for a tool."""

    tool: Tool = TOOLS[0]
    attached: bool = False
    jammed: bool = False

    def read(self, powered: bool) -> tuple[float, float]:
        if not self.attached:
            return 1.0, 0.0
        return self.tool.id_ratio, (9.0 if self.jammed else 0.4) if powered else 0.0
