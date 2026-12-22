"""Run one simulated mission: python -m sim.run [--fault leak@200] [--csv track.csv]"""
import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "sub"))

from gisa.config import VehicleConfig  # noqa: E402
from gisa.geo import NE, LatLon, to_latlon  # noqa: E402
from gisa.mission.executive import Executive, State  # noqa: E402
from gisa.mission.model import parse_mission  # noqa: E402
from sim.world import FAULTS, World  # noqa: E402

DT = 0.1


def mission_json(origin: LatLon, corners=((20, 0), (50, 0), (50, 20), (20, 20)), **changes) -> str:
    def point(p):
        ll = to_latlon(origin, NE(*p))
        return {"lat": ll.lat, "lon": ll.lon}

    return json.dumps(
        {
            "version": 1,
            "mission_id": "sim-mission-1",
            "area": [point(p) for p in corners],
            "home": point((0, 0)),
            "depth_m": 3.0,
            "leg_spacing_m": 5.0,
            "max_duration_s": 3600,
            "camera": {"resolution": "1080p", "fps": 30, "lights": True},
        }
        | changes
    )


def fly(world: World, text: str, cfg: VehicleConfig | None = None, on_step=None, settle_s: float = 60):
    """Submit, launch and run to recovery. Returns (executive, event log)."""
    log: list[tuple[float, str, dict]] = []
    ex = Executive(cfg or world.cfg, lambda event, data: log.append((world.t, event, data)))
    ex.step(world.read())
    understood, problems = ex.submit(parse_mission(text))
    if not understood:
        raise ValueError(problems)
    problems = ex.launch(understood["mission_id"], understood["plan"])
    if problems:
        raise ValueError(problems)
    limit, done_at = 4 * 3600, None
    while world.t < limit:
        world.advance(DT)
        if not world.fault("pi_crash"):
            world.write(command := ex.step(world.read()))
            if on_step:
                on_step(world, ex, command)
        if done_at is None and (ex.state is State.RECOVERY or world.fault("pi_crash")):
            done_at = world.t
        if done_at is not None and world.t - done_at > settle_s:
            break
    return ex, log


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fault", action="append", default=[], metavar="NAME@SECONDS", help=", ".join(sorted(FAULTS)))
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--current", type=float, nargs=2, default=(0.0, 0.0), metavar=("NORTH", "EAST"))
    ap.add_argument("--csv", type=Path)
    args = ap.parse_args()
    faults = {name: float(t or 0) for name, _, t in (f.partition("@") for f in args.fault)}
    world = World(seed=args.seed, faults=faults, current=NE(*args.current))
    rows = []
    ex, log = fly(
        world,
        mission_json(world.home),
        on_step=lambda w, e, c: rows.append(
            (round(w.t, 1), e.state.value, w.pos.n, w.pos.e, w.depth, w.battery_pct, e.est.pos.n if e.est else "", e.est.pos.e if e.est else "")
        ),
    )
    for t, event, data in log:
        print(f"{t:7.1f}s  {event:20} {data}")
    print(
        f"\n{ex.outcome}: {ex.reason or 'no problems'} | ended {world.pos.n:.1f} m N, {world.pos.e:.1f} m E of home, "
        f"depth {world.depth:.2f} m | max depth {world.max_depth:.1f} m | battery {world.battery_pct:.0f}%"
    )
    if args.csv:
        with args.csv.open("w", newline="") as fh:
            out = csv.writer(fh)
            out.writerow(["t", "state", "north", "east", "depth", "battery", "est_north", "est_east"])
            out.writerows(rows)


if __name__ == "__main__":
    main()
