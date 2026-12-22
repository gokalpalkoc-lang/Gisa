"""Every row of the failsafe table, then randomized missions."""
import random

import pytest

from gisa.config import VehicleConfig
from gisa.geo import NE, dist
from gisa.mission.executive import State
from sim.run import fly, mission_json
from sim.world import FAULTS, World

HOME = NE(0, 0)
CFG = VehicleConfig()


def run(world, **changes):
    return fly(world, mission_json(world.home, **changes))


def on_surface(world):
    return world.depth <= 0.25


def test_clean_survey_completes_at_home():
    world = World()
    covered = []
    ex, _ = fly(
        world,
        mission_json(world.home),
        on_step=lambda w, e, c: covered.append(w.pos) if c.recording else None,
    )
    assert ex.outcome == "completed" and on_surface(world)
    assert dist(world.pos, HOME) < 8
    grid = [NE(n, e) for n in range(21, 50, 2) for e in range(1, 20, 2)]
    seen = sum(min(dist(p, c) for c in covered[::5]) < 4 for p in grid)
    assert seen / len(grid) > 0.95


# mcu: does the microcontroller act alone, home: does the sub travel home afterwards
@pytest.mark.parametrize(
    "fault,reason,mcu,home",
    [
        ("leak", "Leak", True, False),
        ("battery_critical", "atter", True, False),
        ("battery_low", "return reserve", False, True),
        ("sink", "Sinking", False, True),
        ("altimeter_loss", "Bottom sonar", False, True),
        ("depth_loss", "Depth sensor", False, True),
        ("depth_frozen", "Depth sensor", False, True),
        ("snagged", "progress", False, True),
        ("heave_failure", "planned depth", False, True),
        ("storage_full", "Storage", False, True),
        ("gps_loss", "GPS", False, False),
        ("compass_loss", "Compass", False, False),
    ],
)
def test_fault_underwater(fault, reason, mcu, home):
    world = World(faults={fault: 130})
    ex, _ = run(world)
    assert ex.outcome == "aborted" and reason in ex.reason
    assert on_surface(world)
    assert (world.mcu_fault is not None and world.weight_released) or not mcu
    if home:
        assert ex.state is State.RECOVERY and dist(world.pos, HOME) < 10


def test_pi_crash_is_rescued_by_the_microcontroller_alone():
    world = World(faults={"pi_crash": 130})
    run(world)
    assert world.mcu_fault == "heartbeat lost" and world.weight_released and on_surface(world)


def test_sinking_releases_the_weight_quickly():
    world = World(faults={"sink": 130})
    _, log = run(world)
    assert next(t for t, event, _ in log if event == "weight") - 130 < 30
    assert world.max_depth < CFG.hard_depth_limit_m


def test_hard_depth_limit():
    world = World(bottom_m=30)
    world.depth = 10.1
    world.advance(0.1)
    assert world.mcu_fault == "depth limit" and world.weight_released


def test_mission_time_limit():
    world = World(speed_scale=0.5)  # slower than planned
    ex, _ = run(world, max_duration_s=800)
    assert ex.outcome == "aborted" and dist(world.pos, HOME) < 10


def test_follows_a_rising_bottom_without_touching():
    world = World(bottom_m=4.0, bottom_slope=0.04)
    ex, _ = run(world)
    assert ex.outcome == "completed" and not world.hit_bottom


def test_waits_for_gps_then_goes_home():
    world = World(faults={"gps_loss": 130})

    def restore(w, ex, c):
        if w.t > 500:
            w.faults.clear()

    ex, _ = fly(world, mission_json(world.home), on_step=restore)
    assert ex.reason == "No GPS fix at the surface"
    assert ex.state is State.RECOVERY and dist(world.pos, HOME) < 10


def test_current_too_strong_to_return_gives_up_and_signals():
    world = World()

    def storm(w, ex, c):
        if w.t > 130:
            w.current = NE(0.6, 0)
        assert c.strobe or ex.state is not State.RECOVERY

    ex, _ = fly(world, mission_json(world.home), on_step=storm)
    assert ex.outcome == "aborted" and ex.state is State.RECOVERY and on_surface(world)


@pytest.mark.parametrize("seed", range(150))
def test_random_missions_always_end_on_the_surface(seed):
    r = random.Random(seed)
    faults = {f: r.uniform(35, 600) for f in r.sample(sorted(FAULTS), r.choice([0, 0, 1, 1, 2, 3]))}
    n, e = r.uniform(5, 60), r.uniform(-60, 60)
    world = World(
        seed=seed,
        start=NE(r.uniform(-5, 5), r.uniform(-5, 5)),
        bottom_m=r.uniform(3, 14),
        bottom_slope=r.uniform(-0.02, 0.02),
        current=NE(r.uniform(-0.1, 0.1), r.uniform(-0.1, 0.1)),
        speed_scale=r.uniform(0.75, 1.2),
        compass_bias_deg=r.uniform(-10, 10),
        faults=faults,
    )
    corners = ((n, e), (n + r.uniform(10, 50), e), (n + r.uniform(10, 50), e + r.uniform(8, 25)), (n, e + 15))
    submerged_loose = []

    def watch(w, ex, c):
        if w.depth > 0.5 and c.advertise and w.t - ex._entered > 5 and not w.fault("depth_frozen"):
            submerged_loose.append((w.t, ex.state))

    ex, log = fly(world, mission_json(world.home, corners, depth_m=r.uniform(1, 7)), on_step=watch)
    detail = (faults, ex.outcome, ex.reason, ex.state, world.pos)
    assert on_surface(world), detail
    assert not submerged_loose, submerged_loose[:3]
    if "pi_crash" not in faults:
        assert ex.state is State.RECOVERY or "gps_loss" in faults or "compass_loss" in faults, detail
    if not faults:
        assert ex.outcome == "completed" and dist(world.pos, HOME) < 20, detail
        assert not world.weight_released, detail
