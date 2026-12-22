"""Mission state machine.

step() takes one sensor frame and returns one command. It does no I/O and never
sleeps, so the simulator and the real craft run exactly the same code.

If step() ever raises, the caller must stop sending commands: the lost heartbeat
makes the microcontroller stop the motors and release the weight.
"""
from enum import Enum
from typing import Callable, Optional

from ..config import VehicleConfig
from ..geo import NE, bearing_deg, dist, to_latlon
from ..hal.interfaces import Command, SensorFrame
from ..nav.controllers import DepthController, HeadingController, follow_line, surge_for
from ..nav.estimator import Estimator
from .model import Mission
from .planner import Plan, summary
from .validator import health_problems, validate


class State(str, Enum):
    IDLE = "IDLE"
    VALIDATED = "VALIDATED"
    COUNTDOWN = "COUNTDOWN"
    DIVE = "DIVE"
    SURVEY_LEG = "SURVEY_LEG"
    SURFACE_FIX = "SURFACE_FIX"
    RETURN_HOME = "RETURN_HOME"
    ABORT = "ABORT"
    RECOVERY = "RECOVERY"


UNDER_WAY = {State.DIVE, State.SURVEY_LEG, State.SURFACE_FIX}
AT_REST = {State.IDLE, State.VALIDATED, State.RECOVERY}


class Executive:
    def __init__(self, cfg: VehicleConfig, log: Callable[[str, dict], None] = lambda event, data: None):
        self.cfg, self._log = cfg, log
        self.state = State.IDLE
        self.mission: Optional[Mission] = None
        self.plan: Optional[Plan] = None
        self.outcome: Optional[str] = None  # completed | aborted
        self.reason: Optional[str] = None
        self.est: Optional[Estimator] = None
        self.frame: Optional[SensorFrame] = None
        self._clear_run()

    def _clear_run(self) -> None:
        self._heading = HeadingController()
        self._depth = DepthController()
        self._entered = self._launched = 0.0
        self._dive = 0
        self._leg = 1
        self._line_start = NE(0, 0)
        self._last_surge = 0.0
        self._fix_since: Optional[float] = None
        self._surfaced_at: Optional[float] = None
        self._ascent: Optional[tuple[float, float]] = None  # start time, allowed seconds
        self._release = False
        self._gps_seen = 0.0
        self._go_home = True
        self._ceiling: Optional[float] = None  # shallower depth after a near-bottom climb
        self._bottom_hits = 0
        self._surprises = 0
        self._best_home = (float("inf"), 0.0)
        self._lost_since: dict[str, float] = {}

    # ---- requests from the app ----

    def submit(self, mission: Mission) -> tuple[Optional[dict], list[str]]:
        """Returns (what was understood, []) or (None, reasons for rejecting)."""
        if self.state not in AT_REST:
            return None, ["A mission is already running"]
        if self.frame is None:
            return None, ["Sensors are not ready"]
        plan, problems = validate(mission, self.frame, self.cfg)
        if plan is None:
            self._log("rejected", {"mission_id": mission.mission_id, "problems": problems})
            return None, problems
        self.mission, self.plan = mission, plan
        self.outcome = self.reason = None
        self._enter(State.VALIDATED)
        return summary(mission, plan), []

    def launch(self, mission_id: str, digest: str) -> list[str]:
        if self.state is not State.VALIDATED or not self.mission or not self.plan:
            return ["No checked mission is waiting"]
        if mission_id != self.mission.mission_id or digest != self.plan.digest:
            return ["Launch does not match the checked mission"]
        problems = health_problems(self.frame, self.cfg)
        if problems:
            return problems
        self._clear_run()
        self._enter(State.COUNTDOWN)
        return []

    def cancel(self) -> bool:
        """Withdraw a mission that has not started moving."""
        if self.state not in (State.VALIDATED, State.COUNTDOWN):
            return False
        self._enter(State.IDLE)
        self.mission = self.plan = None
        return True

    def link_lost(self) -> None:
        """A link that drops before Launch is acknowledged never starts a mission."""
        if self.state is State.VALIDATED:
            self.cancel()

    def abort(self, reason: str, go_home: bool = True) -> bool:
        if self.state not in UNDER_WAY and self.state is not State.RETURN_HOME:
            return False
        self._abort(reason, go_home)
        return True

    def recover_after_restart(self) -> None:
        """The software restarted mid-mission: surface, wait and signal."""
        self.outcome, self.reason = "aborted", "Onboard software restarted during the mission"
        self._enter(State.RECOVERY)

    def countdown_left(self) -> float:
        if self.state is not State.COUNTDOWN or not self.frame:
            return 0.0
        return max(0.0, self.cfg.countdown_s - (self.frame.t - self._entered))

    def status(self) -> dict:
        f = self.frame
        out = {
            "state": self.state.value,
            "mission_id": self.mission.mission_id if self.mission else None,
            "dive": min(self._dive + 1, len(self.plan.dives)) if self.plan else 0,
            "dives": len(self.plan.dives) if self.plan else 0,
            "countdown_s": round(self.countdown_left()),
            "outcome": self.outcome,
            "reason": self.reason,
        }
        if f:
            out |= {
                "battery_pct": round(f.battery_pct),
                "depth_m": None if f.depth_m is None else round(f.depth_m, 1),
                "leak": f.leak,
                "pos": [round(f.gps.pos.lat, 6), round(f.gps.pos.lon, 6)] if f.gps else None,
            }
        return out

    # ---- control loop ----

    def step(self, frame: SensorFrame) -> Command:
        self.frame = frame
        if self.est:
            self.est.update(frame.t, frame.heading_deg, self._last_surge, frame.gps)
        if self.state in UNDER_WAY:
            self._check_failsafes(frame)
        elif self.state is State.RETURN_HOME and self._disabled(frame):
            self._abort(self._disabled(frame), go_home=False)
        command = getattr(self, f"_step_{self.state.value.lower()}")(frame)
        self._last_surge = 0.0 if frame.mcu_fault else command.surge
        return command

    def _enter(self, state: State) -> None:
        if self.frame:
            self._entered = self.frame.t
        self._log("state", {"from": self.state.value, "to": state.value, "reason": self.reason})
        self.state = state
        self._fix_since = None

    def _abort(self, reason: str, go_home: bool) -> None:
        self.outcome, self.reason, self._go_home = "aborted", reason, go_home
        self._ascent = self._surfaced_at = None
        self._enter(State.ABORT)

    def _finish(self) -> None:
        self.outcome = self.outcome or "completed"
        self._enter(State.RECOVERY)

    def _in_state(self) -> float:
        return self.frame.t - self._entered

    def _disabled(self, f: SensorFrame) -> Optional[str]:
        """Faults after which the sub should float and wait, not travel."""
        if f.leak:
            return "Leak detected"
        if f.mcu_fault:
            return f"Safety controller took over: {f.mcu_fault}"
        if not f.mcu_ok:
            return "Safety controller is not responding"
        if f.battery_pct <= self.cfg.critical_battery_pct:
            return "Battery critical"
        return None

    def _missing(self, name: str, value) -> bool:
        """True once a sensor has been silent for longer than the timeout."""
        if value is not None:
            self._lost_since.pop(name, None)
            return False
        since = self._lost_since.setdefault(name, self.frame.t)
        return self.frame.t - since > self.cfg.sensor_timeout_s

    def _check_failsafes(self, f: SensorFrame) -> None:
        cfg = self.cfg
        disabled = self._disabled(f)
        if disabled:
            return self._abort(disabled, go_home=False)
        if f.weight_released:
            return self._abort("Drop weight was released", go_home=True)
        for name, value in (("Depth sensor", f.depth_m), ("Compass", f.heading_deg)):
            if self._missing(name, value):
                return self._abort(f"{name} stopped working", go_home=True)
        submerged = self.state in (State.DIVE, State.SURVEY_LEG)
        if f.depth_m is not None and f.depth_m > self.mission.depth_m + cfg.max_depth_overshoot_m:
            self._release = True  # sinking: the motors are already losing
            self._log("weight", {"reason": "Sinking below the planned depth"})
            return self._abort("Sinking below the planned depth", go_home=True)
        if self._missing("Bottom sonar", f.altitude_m) and submerged:
            return self._abort("Bottom sonar stopped working", go_home=True)
        home_s = dist(self.est.pos, NE(0, 0)) / cfg.cruise_speed
        home_pct = home_s / 3600 * cfg.cruise_power_w / cfg.battery_wh * 100
        if f.battery_pct <= max(cfg.return_reserve_pct, cfg.critical_battery_pct + 5 + 2 * home_pct):
            return self._abort("Battery reached its return reserve", go_home=True)
        if f.t - self._launched > self.mission.max_duration_s:
            return self._abort("Mission time limit reached", go_home=True)
        if f.storage_free_mb < 200 and submerged:
            return self._abort("Storage is full", go_home=True)

    def _surfaced(self, f: SensorFrame) -> bool:
        # A fix proves we are at the surface even if the depth sensor is wrong.
        return f.gps is not None or (f.depth_m is not None and f.depth_m <= self.cfg.surface_depth_m)

    def _check_really_surfaced(self, f: SensorFrame) -> None:
        """No GPS for a long time may mean the depth sensor is wrong and we are underwater.

        A sonar reading is required so the weight never drops after the sub is lifted out.
        """
        if f.gps is not None:
            self._gps_seen = f.t
        waited = f.t - max(self._entered, self._gps_seen)
        if waited > self.cfg.gps_timeout_s and f.altitude_m is not None and not self._release:
            self._release = True
            self._log("weight", {"reason": "No GPS, may still be underwater"})

    def _ascend(self, f: SensorFrame) -> Command:
        """Drive up; if that takes too long, release the weight."""
        if self._ascent is None:
            depth = f.depth_m if f.depth_m is not None else self.cfg.hard_depth_limit_m
            self._ascent = (f.t, 20 + 2 * depth / self.cfg.vertical_speed)
        started, allowed = self._ascent
        if f.t - started > allowed and not self._release:
            self._release = True
            self._log("weight", {"reason": "Ascent took too long"})
            if self.state not in (State.ABORT, State.RECOVERY):  # never set off again after arriving
                self._abort("Could not surface with motors", go_home=True)
        return Command(heave=-1.0, release_weight=self._release)

    def _steer(self, f: SensorFrame, heading: float, heave: float, move: bool = True, **extra) -> Command:
        if f.heading_deg is None:
            return Command(heave=heave, release_weight=self._release, **extra)
        return Command(
            surge=surge_for(f.heading_deg, heading, self.cfg.cruise_surge) if move else 0.0,
            yaw=self._heading.update(f.t, f.heading_deg, heading),
            heave=heave,
            release_weight=self._release,
            **extra,
        )

    # ---- one handler per state ----

    def _step_idle(self, f: SensorFrame) -> Command:
        return Command(advertise=True)

    _step_validated = _step_idle

    def _step_countdown(self, f: SensorFrame) -> Command:
        problems = health_problems(f, self.cfg)
        # A brief GPS gap is acceptable here; the first surface fix waits for one.
        problems = [p for p in problems if "GPS" not in p]
        if problems:
            self.outcome, self.reason = "aborted", problems[0]
            self._enter(State.IDLE)
            return Command(advertise=True)
        if self._in_state() >= self.cfg.countdown_s:
            start = f.gps.pos if f.gps else self.mission.home
            self.est = Estimator(self.cfg, self.plan.origin, start)
            self._launched = f.t
            self._surfaced_at = None
            self._enter(State.SURFACE_FIX)
        return Command(strobe=True, advertise=True)

    def _step_surface_fix(self, f: SensorFrame) -> Command:
        """Reach the surface, get a fix, then travel to the next dive point."""
        if not self._surfaced(f):
            self._surfaced_at = None
            return self._ascend(f)
        self._ascent = None
        if self._surfaced_at is None:
            self._surfaced_at = f.t
            self._line_start = self.est.pos
        if self._fix_since is None:
            if f.gps and f.gps.error_m <= self.cfg.max_gps_error_m:
                self._fix_since = f.t
                self._line_start = self.est.pos
                if self._check_surprise():
                    return Command(advertise=True)
            elif f.t - self._surfaced_at > self.cfg.gps_timeout_s:
                self._abort("No GPS fix at the surface", go_home=True)
            return Command(strobe=True, advertise=True)
        if f.t - self._fix_since < self.cfg.fix_hold_s:
            self._line_start = self.est.pos
            return Command(strobe=True, advertise=True)
        if f.gps and f.depth_m is not None and f.depth_m > self.cfg.surface_depth_m + 0.5:
            self._abort("Depth sensor disagrees with GPS", go_home=True)
            return Command(advertise=True)
        if self._dive >= len(self.plan.dives):
            self._enter(State.RETURN_HOME)
            return Command(advertise=True)
        if f.t - self.est.last_fix_t > self.cfg.surface_dead_reckoning_s:
            self._fix_since, self._surfaced_at = None, f.t  # stop and wait for GPS
            return Command(strobe=True, advertise=True)
        target = self.plan.dives[self._dive][0]
        allowed = 60 + 3 * dist(self._line_start, target) / self.cfg.cruise_speed
        if f.t - self._fix_since > allowed:
            self._abort("Not making progress on the surface", go_home=True)
            return Command(advertise=True)
        heading, _ = follow_line(self._line_start, target, self.est.pos, 0.0)
        if dist(self.est.pos, target) < self.cfg.surface_radius_m:
            self._ceiling, self._bottom_hits, self._leg = None, 0, 1
            self._depth.reset()
            self._enter(State.DIVE)
            return Command()
        if dist(self.est.pos, target) < 6:  # close in directly; the line may be overshot
            heading = bearing_deg(self.est.pos, target)
        return self._steer(f, heading, 0.0, strobe=True, advertise=True)

    def _check_surprise(self) -> bool:
        """A fix far from where we thought we were means we were stuck or swept away."""
        surprise = self.est.last_surprise_m
        self.est.last_surprise_m = 0.0
        if surprise <= self.cfg.max_fix_surprise_m:
            self._surprises = 0
            return False
        self._surprises += 1
        self._log("position_surprise", {"metres": round(surprise, 1)})
        if self._surprises < 2:
            return False
        self._abort("Not making progress underwater", go_home=True)
        return True

    def _hold_depth(self, f: SensorFrame) -> Optional[float]:
        """Heave needed for the mission depth, kept clear of the bottom. None if aborted."""
        cfg = self.cfg
        if f.depth_m is None:
            return -0.3  # brief dropout: drift upward, never down
        target = self.mission.depth_m if self._ceiling is None else min(self.mission.depth_m, self._ceiling)
        if f.altitude_m is not None:
            if f.altitude_m < cfg.critical_altitude_m:
                shallower = max(0.3, f.depth_m - cfg.climb_m)
                if self._ceiling is None or shallower < self._ceiling - 0.3:
                    self._bottom_hits += 1
                    self._log("too_close_to_bottom", {"altitude_m": round(f.altitude_m, 2)})
                    if self._bottom_hits > 1:
                        self._abort("Too close to the bottom", go_home=True)
                        return None
                    self._ceiling = shallower
                return -1.0
            target = min(target, f.depth_m + f.altitude_m - cfg.min_altitude_m)
        else:
            target = min(target, f.depth_m)  # never descend blind
        return self._depth.update(f.t, f.depth_m, max(0.3, target))

    def _at_depth(self, f: SensorFrame) -> bool:
        if f.depth_m is None:
            return False
        near_bottom = f.altitude_m is not None and f.altitude_m <= self.cfg.min_altitude_m + self.cfg.depth_tolerance_m
        return f.depth_m >= self.mission.depth_m - self.cfg.depth_tolerance_m or (near_bottom and f.depth_m > 0.3)

    def _step_dive(self, f: SensorFrame) -> Command:
        heave = self._hold_depth(f)
        if heave is None:
            return self._ascend(f)
        dive = self.plan.dives[self._dive]
        heading = bearing_deg(dive[0], dive[1])
        if self._at_depth(f):
            self._line_start = self.est.pos
            self._enter(State.SURVEY_LEG)
        elif self._in_state() > 30 + 3 * self.mission.depth_m / self.cfg.vertical_speed:
            self._abort("Could not reach the planned depth", go_home=True)
            return self._ascend(f)
        return self._steer(f, heading, heave, move=False)

    def _step_survey_leg(self, f: SensorFrame) -> Command:
        heave = self._hold_depth(f)
        if heave is None:
            return self._ascend(f)
        dive = self.plan.dives[self._dive]
        length = sum(dist(a, b) for a, b in zip(dive, dive[1:]))
        if self._in_state() > 60 + 2 * length / self.cfg.cruise_speed:
            self._abort("Leg took too long", go_home=True)
            return self._ascend(f)
        end = dive[self._leg]
        heading, reached = follow_line(self._line_start, end, self.est.pos, self.cfg.waypoint_radius_m)
        if reached:
            self._line_start = end
            self._leg += 1
            if self._leg >= len(dive):
                self._dive += 1
                self._ascent = self._surfaced_at = None
                self._enter(State.SURFACE_FIX)
                return self._ascend(f)
        return self._steer(f, heading, heave, recording=True, lights=self.mission.camera.lights)

    def _step_return_home(self, f: SensorFrame) -> Command:
        if not self._surfaced(f):
            return self._ascend(f)
        self._ascent = None
        away = dist(self.est.pos, NE(0, 0))
        if away < self.cfg.home_radius_m:
            self._finish()
            return Command(strobe=True, advertise=True)
        if self.est.last_fix_t is None or f.t - self.est.last_fix_t > self.cfg.surface_dead_reckoning_s:
            self._best_home = (away, f.t)  # waiting for GPS is not lack of progress
            return Command(strobe=True, advertise=True, release_weight=self._release)
        best, since = self._best_home
        if away < best - 2:
            self._best_home = (away, f.t)
        elif f.t - since > self.cfg.no_progress_s:
            self.outcome, self.reason = "aborted", self.reason or "Could not reach home"
            self._enter(State.RECOVERY)
            return Command(strobe=True, advertise=True)
        return self._steer(f, bearing_deg(self.est.pos, NE(0, 0)), 0.0, strobe=True, advertise=True)

    def _step_abort(self, f: SensorFrame) -> Command:
        disabled = self._disabled(f)
        if disabled and self._go_home:
            self._go_home, self.reason = False, f"{self.reason}; {disabled}"
        if not self._surfaced(f):
            return self._ascend(f)
        self._check_really_surfaced(f)
        hold = Command(strobe=True, advertise=True, release_weight=self._release)
        if not self._go_home:
            self._enter(State.RECOVERY)
        elif f.gps and f.gps.error_m <= self.cfg.max_gps_error_m and f.heading_deg is not None:
            if self._fix_since is None:
                self._fix_since = f.t
            elif f.t - self._fix_since >= self.cfg.fix_hold_s:
                self._best_home = (float("inf"), f.t)
                self._enter(State.RETURN_HOME)
        return hold

    def _step_recovery(self, f: SensorFrame) -> Command:
        if not self._surfaced(f):
            return self._ascend(f)
        self._check_really_surfaced(f)
        return Command(strobe=True, advertise=True, release_weight=self._release)

    def position(self):
        return to_latlon(self.plan.origin, self.est.pos) if self.est and self.plan else None
