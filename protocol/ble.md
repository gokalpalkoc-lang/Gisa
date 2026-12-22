# Phone to sub protocol

The code is in `sub/gisa/comms/wire.py` and `session.py`, mirrored by `app/.../protocol/Wire.kt` and `link/SubClient.kt`. Both are tested against `vectors/wire.json`. After changing the format, run `python protocol/make_vectors.py`.

## Bluetooth

| | UUID |
|---|---|
| Service (advertised) | `6a1f0001-7b1c-4d53-9c52-6769736130a1` |
| App writes, with response | `6a1f0002-…` |
| Sub notifies | `6a1f0003-…` |

The app must negotiate an MTU of at least 183 before sending. Packets are at most 180 bytes: a flags byte (1 = first, 2 = last), a counter byte, then data. A gap in the counter drops the whole message. Messages are at most 64 KiB.

For development, the same packets travel over TCP, each prefixed by a 2-byte big-endian length.

## Messages

```json
{"session": "…", "seq": 3, "type": "status", "body": "{}", "mac": "…"}
```

`body` is JSON as text, so both sides sign identical bytes. `mac` is the lowercase hex HMAC-SHA256, using the pairing key, of these lines joined with `\n`: direction (`app` or `sub`, the sender), session, seq, type, body.

- The pairing key is 32 random bytes from the QR code: `gisa1:<name>:<64 hex digits>`.
- `hello` carries a random 16-digit hex `session` from the app. `welcome` answers with 16 new random digits followed by the app's. That full value is the session, so old recordings are useless in both directions.
- `seq` rises within a session, separately for each direction. Repeats are ignored.
- Messages that fail a check get no answer.
- Contents are signed but **not encrypted**. Someone nearby could read a mission, but not send or change one.

| App sends | Sub answers |
|---|---|
| `hello` | `welcome` with name and status |
| `status` (every second) | `status` |
| `mission`, see `mission.schema.json` | `understood` with route and estimates, or `rejected` with `problems` |
| `launch` with `mission_id` and `plan` from `understood` | `launch_ack`, or `rejected` |
| `cancel` (before departure) | `cancelled` with `ok` |
| `abort` (surfaced and under way) | `aborting` with `ok` |
| `footage` (only at rest) | `footage` with `ssid`, `url`, `port` |

The sub sends `departing` when the countdown ends, and `error` for anything it cannot do.

A checked mission is discarded if the link closes, or is silent for 10 seconds, before `launch`. If `launch_ack` cannot be sent, the launch is cancelled.

## Footage

The hotspot password and the HTTP token are both derived from the pairing key and never sent over Bluetooth: the first 32 hex digits of HMAC-SHA256(key, `derive:wifi`) and (key, `derive:http`).

`GET /files` lists files. `GET /files/<path>` downloads one and accepts `Range: bytes=N-` to resume. Both need `Authorization: Bearer <token>`.
