# Gisa

An autonomous submarine that films an area of a lake and returns. A phone sends the mission over Bluetooth; the sub checks it, disconnects and does the rest alone.

**Status:** the mission software and app work together in simulation. **Nothing here has run on a real submarine.** The onboard program refuses to start without `--sim`.

| Folder | Contents |
|---|---|
| `protocol/` | The contract between app, sub, safety controller and arm |
| `sub/` | Onboard Python software and tests |
| `sim/` | Simulated lake, craft and faults |
| `app/` | Android app |
| `docs/` | Hardware audit, pre-dive checklist |

## Set up and test

```sh
python3 -m venv .venv
.venv/bin/pip install -e 'sub[dev,ble,qr]'
(cd sub && ../.venv/bin/python -m pytest -n 8)
(cd app && ./gradlew testDebugUnitTest assembleDebug)   # needs JDK 17 and the Android SDK
```

## Simulate one mission

```sh
.venv/bin/python -m sim.run --current 0.05 0.05 --fault leak@200 --csv track.csv
```

## Phone and simulated sub

Over Bluetooth, on the Pi or a Linux laptop. Use `--home` to place the sub in your lake. Without `--no-hotspot`, downloading footage turns this computer's Wi-Fi into a hotspot.

```sh
.venv/bin/python -m gisa.main --sim --speed 4 --home 39.77,32.792
.venv/bin/python -m gisa.pairing data/pairing.key       # QR code for the app
```

With the Android emulator, add `--tcp 127.0.0.1:7700` and enter `10.0.2.2:7700` as the simulator address when pairing.

Keep `data/pairing.key` private: anyone who has it can command the sub.

## Limits to know

- The sub travels in straight lines on the surface and does not know where land or boats are. Check the route in the app.
- Speeds, battery size and power in `sub/gisa/config.py` come from simulations in the design report; the other settings are guesses. Pool tests must confirm both.
- `docs/hardware-audit.md` lists the vehicle hardware and the design problems to fix before any water test.
