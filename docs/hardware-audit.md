# Phase 0: hardware audit

Source: `GISA_KTR_2026.docx` (Critical Design Report, Rev 2). "Not stated" means the report leaves it blank.

| Item | Answer | KTR source |
|---|---|---|
| Computer | Raspberry Pi 4/5 class, exact model not stated | Table 10 |
| Autopilot | Board with IMU, linked to the Pi by USB/MAVLink. **Model not stated** | Table 10, Fig. 3 |
| Thrusters | 4 brushless, each with an ESC. **Models not stated** | Table 10, Fig. 16 |
| - rear | 1, forward, 300 W, about 50 N | Fig. 16, Table 14 |
| - wing | 2, forward, left and right, 100 W each; their difference turns the sub | Fig. 16, 4.3.2.1 |
| - vertical | 1, depth, 200 W, 93 mm behind the centre of gravity | Fig. 16, 4.2.1.3 |
| Socket | 3 wheel motors with their own driver, direct drive | Figs. 3 and 16 |
| Battery | 4S Li-ion, 14.8 V, at least 253 Wh | Table 10 |
| Hull | Flooded printed shell; dry aluminium tube 110 x 300 mm | 4.2 |
| Size, mass, volume | 1240 x 901 x 424 mm, 28.50 kg, 27.86 L | Table 9 |
| Depth | Designed for 300 m by analysis; **no pressure test yet** | Tables 5, 6, 14 |
| Cameras and lights | Front and bottom camera (about 80 degrees), 3 dimmable lights | Table 10 |
| Sensors | 30 bar pressure and temperature, sonar altimeter, leak | Table 10 |
| Surface link | Laptop over Ethernet tether or Wi-Fi. No phone or Bluetooth | 4.4 |
| GPS | **Not in the design** | |
| Drop weight | **Not in the design** | |

**Result: pass.** Two spaced wing thrusters steer and one thruster controls depth.

## Problems found in the design

1. **It sinks in fresh water.** 28.50 kg against 27.86 L gives about -6.3 N in a pool or lake. The quoted +1.06 N only applies to sea water. Rebalance by removing roughly 0.7 to 0.8 kg of lead, then weigh it in the water.
2. **Too little buoyancy for emergencies.** Even in sea water, about 0.1 L of leaked water cancels +1.06 N. Cutting the thrusters on a leak could then leave the sub on the bottom. A drop weight fixes this.
3. **Leak protection depends on the Pi.** Fig. 16 routes the leak sensor through the Pi to the relay, so a crashed Pi means no protection.
4. **The battery breaks its own rule.** The 300 m mission uses 195 Wh, 77% of 253 Wh, but the limit is 70%. That needs about 279 Wh.
5. **The pressure sensor falls short of 300 m.** 300 m is about 31.2 bar absolute. If "30 bar" is an absolute rating, it ends near 288 m. The 30 bar test also leaves no margin.
6. **No position fix.** Without GPS or a velocity sensor, position error grows for the whole dive.
7. **Collisions.** The report's own randomized runs collided in 50% of cases, or 20% with the vertical thruster moved.
