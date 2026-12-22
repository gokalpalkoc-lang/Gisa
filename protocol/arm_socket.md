# Arm socket

Attach and remove tools only when the socket is dry. The logic is in `sub/gisa/payload/arm.py`.

| Pin | Purpose |
|---|---|
| 1 | Switched, fused power |
| 2 | Ground |
| 3, 4 | RS-485 A and B |
| 5 | Tool ID |
| 6 | Spare |

The ID pin has a pull-up in the sub and a resistor in each tool, so a tool is recognised **before** power is applied. Power turns on after a known ID has been steady for 1 s. Too much current turns it off until the tool is removed.

| ID voltage / supply | Tool | Current limit |
|---|---|---|
| above 0.95 | empty | off |
| 0.25 | gripper | 3 A |
| 0.50 | water sampler | 2 A |
| anything else | unknown | off |

The connector, voltage and current limits are placeholders until the arm is chosen.
