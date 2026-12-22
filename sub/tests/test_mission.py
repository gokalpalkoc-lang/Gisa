import json
import math

import pytest

from gisa.config import VehicleConfig
from gisa.geo import NE, dist
from gisa.mission.executive import Executive, State
from gisa.mission.model import MissionError, parse_mission
from gisa.mission.planner import split_into_dives, survey_lines
from gisa.mission.validator import validate
from sim.run import mission_json
from sim.world import World

CFG = VehicleConfig()


def check(world=None, **changes):
    world = world or World()
    return validate(parse_mission(mission_json(world.home, **changes)), world.read(), CFG)


def test_good_mission_is_accepted():
    plan, problems = check()
    assert problems == [] and plan.dives


@pytest.mark.parametrize(
    "change",
    [
        {"version": 2}, {"version": True}, {"extra": 1}, {"mission_id": "x"}, {"mission_id": "bad id!!!"},
        {"area": []}, {"area": [{"lat": 1, "lon": 2}] * 2}, {"area": [{"lat": 99, "lon": 2}] * 3},
        {"depth_m": "3"}, {"depth_m": -1}, {"depth_m": float("nan")}, {"depth_m": float("inf")}, {"depth_m": True},
        {"depth_m": 10**400}, {"max_duration_s": 59}, {"max_duration_s": 90.5}, {"home": None},
        {"camera": {"resolution": "4k", "fps": 30, "lights": True}},
        {"camera": {"resolution": "720p", "fps": 30, "lights": 1}},
    ],
)  # fmt: skip
def test_malformed_missions_are_refused(change):
    with pytest.raises(MissionError):
        parse_mission(mission_json(World().home, **change))


@pytest.mark.parametrize("text", ["", "[]", "null", "{", "[" * 100_000])
def test_non_mission_text_is_refused(text):
    with pytest.raises(MissionError):
        parse_mission(text)


@pytest.mark.parametrize(
    "change,expected",
    [
        ({"depth_m": 9}, "Depth"),
        ({"leg_spacing_m": 0.1}, "spacing"),
        ({"max_duration_s": 120}, "minute limit"),
        ({"max_duration_s": 999999}, "Time limit"),
        ({"corners": ((20, 0), (900, 0), (900, 20))}, "within 300"),
        ({"corners": ((0, 0), (40, 40), (40, 0), (0, 40))}, "crosses itself"),
    ],
)
def test_unsafe_missions_are_rejected_with_a_reason(change, expected):
    plan, problems = check(**change)
    assert plan is None and any(expected in p for p in problems)


@pytest.mark.parametrize(
    "world,expected",
    [
        (World(battery_pct=26), "battery"),
        (World(faults={"leak": 0}), "Leak"),
        (World(faults={"gps_loss": 0}), "GPS"),
        (World(faults={"compass_loss": 0}), "Compass"),
        (World(faults={"depth_loss": 0}), "Depth sensor"),
        (World(faults={"storage_full": 0}), "storage"),
        (World(start=NE(80, 0)), "to launch"),
    ],
)
def test_unhealthy_sub_rejects_a_good_mission(world, expected):
    plan, problems = check(world)
    assert plan is None and any(expected in p for p in problems)


SHAPES = {
    "square": [NE(0, 0), NE(40, 0), NE(40, 40), NE(0, 40)],
    "triangle": [NE(0, 0), NE(50, 10), NE(10, 45)],
    "concave": [NE(0, 0), NE(60, 0), NE(60, 40), NE(30, 10), NE(0, 40)],
}


def inside(p, poly):
    hit = False
    for a, b in zip(poly, poly[1:] + poly[:1]):
        if (a.e <= p.e) != (b.e <= p.e) and p.n < a.n + (p.e - a.e) / (b.e - a.e) * (b.n - a.n):
            hit = not hit
    return hit


def off_line(p, a, b):
    k = ((p.n - a.n) * (b.n - a.n) + (p.e - a.e) * (b.e - a.e)) / max(1e-9, dist(a, b) ** 2)
    k = max(0, min(1, k))
    return dist(p, NE(a.n + k * (b.n - a.n), a.e + k * (b.e - a.e)))


@pytest.mark.parametrize("name", SHAPES)
def test_lines_cover_the_area(name):
    poly, spacing = SHAPES[name], 5.0
    lines = survey_lines(poly, spacing)
    points = [NE(n + 0.5, e + 0.5) for n in range(60) for e in range(45)]
    points = [p for p in points if inside(p, poly)]
    covered = sum(min(off_line(p, a, b) for a, b in lines) <= spacing * 0.75 for p in points)
    assert covered / len(points) > 0.98


def test_dives_never_exceed_the_underwater_limit():
    for poly in SHAPES.values():
        lines = survey_lines(poly, 5)
        dives = split_into_dives(lines, 25)
        surveyed = sum(dist(a, b) for a, b in lines)
        for dive in dives:
            run = sum(dist(a, b) for a, b in zip(dive, dive[1:]))
            assert 0 < run <= 25 + 1e-6
        assert sum(dist(a, b) for d in dives for a, b in zip(d, d[1:])) >= surveyed - 1e-6


def submitted():
    world = World()
    ex = Executive(CFG)
    ex.step(world.read())
    understood, _ = ex.submit(parse_mission(mission_json(world.home)))
    return world, ex, understood


def test_nothing_moves_before_launch():
    world, ex, _ = submitted()
    for _ in range(3000):
        world.advance(0.1)
        c = ex.step(world.read())
        assert (c.surge, c.yaw, c.heave) == (0, 0, 0)
    assert ex.state is State.VALIDATED


def test_lost_link_before_launch_discards_the_mission():
    _, ex, u = submitted()
    ex.link_lost()
    assert ex.state is State.IDLE
    assert ex.launch(u["mission_id"], u["plan"])


def test_launch_must_match_what_was_shown():
    _, ex, u = submitted()
    assert ex.launch(u["mission_id"], "0" * 16) and ex.launch("other-mission", u["plan"])
    assert ex.state is State.VALIDATED


def test_countdown_can_be_cancelled_but_ignores_a_lost_link():
    _, ex, u = submitted()
    assert ex.launch(u["mission_id"], u["plan"]) == []
    ex.link_lost()
    assert ex.state is State.COUNTDOWN
    assert ex.cancel() and ex.state is State.IDLE


def test_fault_during_countdown_stops_the_launch():
    world, ex, u = submitted()
    ex.launch(u["mission_id"], u["plan"])
    world.faults["leak"] = 0
    world.advance(0.1)
    ex.step(world.read())
    assert ex.state is State.IDLE and ex.reason == "Leak detected"


def test_summary_is_json_and_describes_the_route():
    _, _, u = submitted()
    u = json.loads(json.dumps(u))
    assert u["dives"] == len(u["route"]) and math.isfinite(u["duration_s"])
