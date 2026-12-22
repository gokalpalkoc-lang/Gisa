import asyncio
import json
import os
import socket
import stat
import struct
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from gisa.comms.session import Session
from gisa.comms.wifi_transfer import FootageServer
from gisa.comms.wire import Message, Reassembler, WireError, chunks, decode, derive, encode, verified
from gisa.config import VehicleConfig
from gisa.journal import Journal
from gisa.mission.executive import Executive, State
from gisa.pairing import load_or_create
from gisa.payload.arm import ArmSocket, SimulatedArm, Tool
from sim.run import mission_json
from sim.world import World

ROOT = Path(__file__).resolve().parents[2]
VECTORS = json.loads((ROOT / "protocol/vectors/wire.json").read_text())
KEY = bytes.fromhex(VECTORS["key"])


def test_vectors_are_current():
    sys.path.insert(0, str(ROOT / "protocol"))
    from make_vectors import build

    assert build() == VECTORS


def accepted(v):
    try:
        m, received = decode(v["text"].encode())
    except WireError:
        return False
    return verified(KEY, v["direction"], m, received)


def test_shared_vectors():
    assert all(accepted(v) for v in VECTORS["valid"])
    assert [v["why"] for v in VECTORS["invalid"] if accepted(v)] == []


def test_chunks_survive_loss_and_restart():
    data = os.urandom(1000)
    packets = chunks(data, 180)
    assert max(map(len, packets)) <= 180
    r = Reassembler()
    for p in packets[:2] + packets[3:]:  # one lost
        assert r.feed(p) is None
    assert [r.feed(p) for p in packets][-1] == data
    assert r.feed(b"") is None and r.feed(b"\x02\x05x") is None
    first, *rest = chunks(bytes(200_000), 180)
    assert r.feed(first) is None and all(r.feed(p) is None for p in rest)


class Phone:
    """Talks to a Session directly, as the app would."""

    def __init__(self, key=KEY, **world):
        self.world, self.now, self.up, self.inbox = World(**world), 0.0, True, []
        self.key, self.ex = key, Executive(VehicleConfig())
        self.ex.step(self.world.read())
        self.session = Session(KEY, self.ex, self._receive, clock=lambda: self.now)
        self.id, self.seq = "", 0

    def _receive(self, data):
        if self.up:
            m, received = decode(data)
            assert verified(KEY, "sub", m, received)
            self.inbox.append((m.type, json.loads(m.body)))
            self.id = m.session
        return self.up

    def hello(self):
        self.seq = 0
        self.session.handle(encode(self.key, "app", Message("ab" * 8, 0, "hello", "{}")))
        return self.last()

    def ask(self, kind, body="{}"):
        self.sent = encode(self.key, "app", Message(self.id, self.seq, kind, body))
        self.seq += 1
        self.session.handle(self.sent)
        return self.last()

    def last(self):
        return self.inbox.pop() if self.inbox else None

    def mission(self):
        return self.ask("mission", mission_json(self.world.home))

    def launch(self, u):
        return self.ask("launch", json.dumps({"mission_id": u["mission_id"], "plan": u["plan"]}))


def test_handshake():
    p = Phone()
    assert p.hello()[0] == "welcome"
    kind, u = p.mission()
    assert kind == "understood" and p.ex.state is State.VALIDATED
    assert p.launch(u)[0] == "launch_ack" and p.ex.state is State.COUNTDOWN


def test_wrong_key_gets_no_answer():
    p = Phone(key=b"x" * 32)
    p.hello()
    assert p.mission() is None and p.ex.state is State.IDLE


def test_replayed_messages_are_ignored():
    p = Phone()
    p.hello()
    _, u = p.mission()
    p.launch(u)
    launch = p.sent
    p.ask("cancel")
    p.session.handle(launch)  # same session
    assert p.ex.state is State.IDLE
    p.hello()
    p.mission()
    p.session.handle(launch)  # new session
    assert p.ex.state is State.VALIDATED


@pytest.mark.parametrize("how", ["closed", "silence", "new hello"])
def test_lost_link_before_launch_discards_mission(how):
    p = Phone()
    p.hello()
    p.mission()
    if how == "closed":
        p.session.closed()
    elif how == "silence":
        p.now = 11
        p.session.tick()
    else:
        p.hello()
    assert p.ex.state is State.IDLE


def test_undelivered_launch_ack_does_not_launch():
    p = Phone()
    p.hello()
    _, u = p.mission()
    p.up = False
    p.launch(u)
    assert p.ex.state is State.IDLE


@pytest.mark.parametrize("body", ["", "[]", "{}", "null", '{"mission_id":1,"plan":2}', "[" * 50_000])
def test_malformed_launch(body):
    p = Phone()
    p.hello()
    p.mission()
    assert p.ask("launch", body)[0] == "rejected" and p.ex.state is State.VALIDATED


def test_malformed_mission_and_unknown_request():
    p = Phone()
    p.hello()
    assert p.ask("mission", "{}")[0] == "rejected"
    for kind in ("nonsense", "hello_", "", "_init__"):
        assert p.ask(kind)[0] == "error"


def test_footage_refused_during_a_mission():
    p = Phone()
    p.hello()
    p.launch(p.mission()[1])
    assert p.ask("footage")[0] == "error"


# ---- footage ----


@pytest.fixture
def server(tmp_path):
    root = tmp_path / "missions"
    (root / "m1").mkdir(parents=True)
    (root / "m1" / "a b.bin").write_bytes(b"0123456789")
    (tmp_path / "pairing.key").write_text("secret")
    s = FootageServer(root, KEY, "gisa", host="127.0.0.1", port=0, hotspot=False)
    s.base = f"http://127.0.0.1:{s.start()['port']}"
    yield s
    s.stop()


def get(server, path, token=None, **headers):
    headers["Authorization"] = f"Bearer {token or derive(KEY, 'http')}"
    try:
        with urllib.request.urlopen(urllib.request.Request(server.base + path, headers=headers)) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


def test_download_and_resume(server):
    status, body = get(server, "/files")
    (item,) = json.loads(body)
    assert item["size"] == 10
    assert get(server, "/files/" + item["path"]) == (200, b"0123456789")
    assert get(server, "/files/" + item["path"], Range="bytes=4-") == (206, b"456789")
    assert get(server, "/files/" + item["path"], Range="bytes=10-")[0] == 416


def test_download_is_restricted(server):
    assert get(server, "/files", token="wrong")[0] == 401
    for path in ("/files/../pairing.key", "/files/%2e%2e/pairing.key", "/files//etc/passwd", "/files/%00", "/files/m1", "/"):
        assert get(server, path)[0] == 404, path


# ---- small parts ----


def test_key_file_is_private_and_stable(tmp_path):
    path = tmp_path / "k" / "pairing.key"
    key = load_or_create(path)
    assert load_or_create(path) == key and len(key) == 32
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    path.write_text("abcd")
    with pytest.raises(ValueError):
        load_or_create(path)


def test_restart_mid_mission_is_noticed(tmp_path):
    j = Journal(tmp_path)
    j.begin("mission-1")
    assert Journal(tmp_path).interrupted()
    j.end()
    assert not Journal(tmp_path).interrupted()


def test_arm_socket_power():
    socket_, arm = ArmSocket(), SimulatedArm()

    def run(start, seconds, on=False):
        for i in range(int(seconds * 10)):
            on = socket_.update(start + i / 10, *arm.read(on))
        return on

    assert not run(0, 5)
    arm.attached = True
    assert not run(10, 0.5) and run(10.5, 2) and socket_.tool.name == "gripper"
    arm.jammed = True
    assert not run(20, 1, on=True) and socket_.fault == "overcurrent"
    arm.jammed = False
    assert not run(30, 5)  # stays off until removed
    arm.attached = False
    run(40, 1)
    arm.attached = True
    assert run(50, 2)
    arm.tool = Tool("unknown", 0.7, 9)
    assert not run(60, 5)


# ---- the whole program over a socket ----


def test_whole_program_flies_a_mission(tmp_path):
    asyncio.run(asyncio.wait_for(whole_program(tmp_path), 110))


async def whole_program(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = os.environ | {"PYTHONPATH": str(ROOT / "sub")}
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c",
        "import sys, gisa.comms.wifi_transfer as w;"
        "sys.argv=['gisa']+sys.argv[1:];"
        "f=w.FootageServer.__init__;"
        "w.FootageServer.__init__=lambda self,*a,**k:f(self,*a,**(k|{'port':0}));"
        "from gisa.main import main; main()",
        "--sim", "--speed", "50", "--tcp", f"127.0.0.1:{port}", "--data", str(tmp_path),
        env=env,
    )  # fmt: skip
    try:
        for _ in range(100):
            await asyncio.sleep(0.1)
            try:
                link = await asyncio.open_connection("127.0.0.1", port)
                break
            except OSError:
                pass
        key = bytes.fromhex((tmp_path / "pairing.key").read_text())
        state = {"session": "cd" * 8, "seq": 0}
        assembler = Reassembler()

        async def ask(kind, body, link):
            for c in chunks(encode(key, "app", Message(state["session"], state["seq"], kind, body)), 180):
                link[1].write(struct.pack(">H", len(c)) + c)
            state["seq"] += 1
            while True:
                (size,) = struct.unpack(">H", await link[0].readexactly(2))
                if data := assembler.feed(await link[0].readexactly(size)):
                    m, received = decode(data)
                    assert verified(key, "sub", m, received)
                    state["session"] = m.session
                    return m.type, json.loads(m.body)

        await ask("hello", "{}", link)
        state["seq"] = 0
        small = ((8, 0), (28, 0), (28, 8), (8, 8))
        _, u = await ask("mission", mission_json(World().home, small, leg_spacing_m=4), link)
        kind, _ = await ask("launch", json.dumps({"mission_id": u["mission_id"], "plan": u["plan"]}), link)
        assert kind == "launch_ack"
        link[1].close()

        log = tmp_path / "missions" / "sim-mission-1" / "log.jsonl"
        while '"finished"' not in (log.read_text() if log.exists() else ""):
            await asyncio.sleep(0.5)
            assert process.returncode is None
        assert '"completed"' in log.read_text()
        assert list(log.parent.glob("segment_*.json"))
        assert not (tmp_path / "underway").exists()

        link = await asyncio.open_connection("127.0.0.1", port)
        state |= {"session": "cd" * 8, "seq": 0}
        kind, body = await ask("hello", "{}", link)
        assert body["status"]["outcome"] == "completed"
        state["seq"] = 0
        kind, body = await ask("footage", "{}", link)
        assert kind == "footage"
        request = urllib.request.Request(
            f"http://127.0.0.1:{body['port']}/files", headers={"Authorization": f"Bearer {derive(key, 'http')}"}
        )
        files = json.loads(await asyncio.to_thread(lambda: urllib.request.urlopen(request).read()))
        assert any("log.jsonl" in f["path"] for f in files)
    finally:
        process.terminate()
        await process.wait()
