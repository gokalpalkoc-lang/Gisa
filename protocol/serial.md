# Pi to safety controller (draft for Phase 3)

USB serial. One line per message: `<type>,<fields>*<CRC-16 in hex>`. Bad lines are dropped.

| Direction | Message | Rate |
|---|---|---|
| Pi to Pico | `C,seq,surge,yaw,heave,release,strobe,lights` with motion from -1000 to 1000 | 10 Hz |
| Pico to Pi | `S,seq,depth_cm,battery_mv,current_ma,leak,weight_released,fault` | 10 Hz |

A valid `C` is the heartbeat. The controller mixes motion into individual motors, because the mix depends on the thruster layout (Phase 0).

## Required behaviour

`_microcontroller()` in `sim/world.py` is the reference, and the firmware must match it.

- On any fault: stop the motors, release the weight, and **stay in that state until a person resets it**.
- Faults: no valid `C` for 2 s, leak, deeper than 10 m, battery critical.
- The weight is held by power, so losing power also releases it.
- The heartbeat check starts with the first `C`, so the sub can sit on a bench while the Pi boots.
- The depth sensor connects to the controller, not the Pi, so the depth limit works without the Pi.
- After a crash, the Pi must wait at least 5 s before restarting. That guarantees the fault is already locked in.
