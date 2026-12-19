"""A stand-in for dsd-neo, speaking the interface `decode/p25voice.py` expects.

It does what dsd-neo's v2.14.1 documentation and source say the real program
does on the arguments BetterSDR gives it, and nothing else:

* `-i iqtcp:HOST:PORT:RATE:FMT` - connects to the IQ server as a client,
  waits up to ten seconds for the first connection, and reconnects at once
  whenever the connection is closed. Each connection is logged on stderr as
  `connected N`, so a test can count them.
* `-o -` - writes 16-bit audio at 8 kHz to stdout: one sample for every six
  complex samples read at 48 kHz, a 1 kHz tone at a quarter of full scale.
  One channel with `-f1`; two with `-f2` or `-fs` (DMR), the call in both
  ears. The mode flags it was given are logged on stderr as `mode -fs -xr`.
* `--api PORT --api-token-file FILE` - newline JSON on 127.0.0.1: a welcome
  line, `auth` checked against the file, `subscribe`, `slots_onoff_set`, and
  `call` telemetry every 0.1 s, active while IQ has arrived in the last half
  second. The talkgroup it reports is `FAKE_DSDNEO_TG`, and `FAKE_DSDNEO_ENC=1`
  makes the call encrypted - in which case, like dsd-neo with no key, it
  writes silence instead of the tone. In DMR the call is on
  `FAKE_DSDNEO_SLOT` (default 0) and carries colour code `FAKE_DSDNEO_CC`
  (default 1), the way dsd-neo reports it (`receive_kind` 1); with
  `FAKE_DSDNEO_ALIAS` set, an `event` row carries that talker alias.

`FAKE_DSDNEO_EXIT=N` makes it exit at once with code N, after a line on
stderr. Standard library only: it runs as its own process.
"""

from __future__ import annotations

import json
import math
import os
import socket
import struct
import sys
import threading
import time

_last_iq = 0.0
_mask = 3


def _parse(argv: list[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    at = 0
    while at < len(argv):
        arg = argv[at]
        if arg in ("-f1", "-f2", "-fs", "-mq", "-xr"):
            found[arg] = "1"
        elif arg.startswith("-") and at + 1 < len(argv):
            found[arg] = argv[at + 1]
            at += 1
        at += 1
    return found


def _api(port: int, token: str, talkgroup: int, encrypted: bool, dmr: bool) -> None:
    server = socket.create_server(("127.0.0.1", port))
    while True:
        conn, _ = server.accept()
        threading.Thread(
            target=_api_session,
            args=(conn, token, talkgroup, encrypted, dmr),
            daemon=True,
        ).start()


def _send(conn: socket.socket, message: dict) -> None:
    conn.sendall(json.dumps(message).encode() + b"\n")


def _api_session(
    conn: socket.socket, token: str, talkgroup: int, encrypted: bool, dmr: bool
) -> None:
    global _mask
    slot_number = int(os.environ.get("FAKE_DSDNEO_SLOT", "0") or 0) if dmr else 0
    colour = int(os.environ.get("FAKE_DSDNEO_CC", "1") or 1)
    alias = os.environ.get("FAKE_DSDNEO_ALIAS", "") if dmr else ""
    _send(conn, {"type": "welcome", "version": 1})
    authed = subscribed = False
    conn.settimeout(0.1)
    buffer = b""
    while True:
        try:
            chunk = conn.recv(4096)
            if not chunk:
                return
            buffer += chunk
        except TimeoutError:
            pass
        except OSError:
            return
        while b"\n" in buffer:
            line, buffer = buffer.split(b"\n", 1)
            request = json.loads(line)
            ident, cmd = request.get("id"), request.get("cmd")
            params = request.get("params") or {}
            if cmd == "auth":
                authed = params.get("token") == token
                _send(conn, {"id": ident, "ok": authed})
            elif not authed:
                _send(conn, {"id": ident, "ok": False, "error": "unauthorized"})
            elif cmd == "subscribe":
                subscribed = True
                _send(conn, {"id": ident, "ok": True})
            elif cmd == "slots_onoff_set":
                _mask = int(params.get("value", 3))
                sys.stderr.write(f"slots {_mask}\n")
                sys.stderr.flush()
                _send(conn, {"id": ident, "ok": True, "status": "queued"})
        if subscribed:
            active = time.monotonic() - _last_iq < 0.5
            slot = {
                "slot": slot_number,
                "state": 2 if active else 3,
                "tg_id": talkgroup,
                "src_id": 7,
                "enc": encrypted,
            }
            if dmr:
                slot.update(
                    protocol_label="DMR",
                    receive_kind=1,
                    receive_value=colour,
                    receive_known=True,
                )
            try:
                if alias and active:
                    row = {"slot": slot_number, "alias": alias, "receive_kind": 1}
                    _send(conn, {"type": "event", "seq": 1, "row": row})
                _send(conn, {"type": "call", "seq": 1, "slots": [slot]})
            except OSError:
                return


def main() -> int:
    global _last_iq
    if os.environ.get("FAKE_DSDNEO_EXIT"):
        sys.stderr.write("fake decoder giving up\n")
        return int(os.environ["FAKE_DSDNEO_EXIT"])
    args = _parse(sys.argv[1:])
    _, host, port, _rate, _fmt = args["-i"].split(":")[:5]
    dmr = "-fs" in args
    channels = 2 if "-f2" in args or dmr else 1
    flags = [flag for flag in ("-f1", "-f2", "-fs", "-mq", "-xr") if flag in args]
    sys.stderr.write("mode " + " ".join(flags) + "\n")
    sys.stderr.flush()
    talkgroup = int(os.environ.get("FAKE_DSDNEO_TG", "0") or 0)
    encrypted = os.environ.get("FAKE_DSDNEO_ENC") == "1"
    if "--api" in args:
        with open(args["--api-token-file"], encoding="ascii") as handle:
            token = handle.read().strip()
        threading.Thread(
            target=_api,
            args=(int(args["--api"]), token, talkgroup, encrypted, dmr),
            daemon=True,
        ).start()

    out = sys.stdout.buffer
    phase = 0.0
    carried = 0
    connections = 0
    deadline = time.monotonic() + 10.0
    while True:
        try:
            sock = socket.create_connection((host, int(port)), timeout=1.0)
        except OSError:
            if connections == 0 and time.monotonic() > deadline:
                sys.stderr.write("no IQ connection\n")
                return 1
            time.sleep(0.05)
            continue
        connections += 1
        sys.stderr.write(f"connected {connections}\n")
        sys.stderr.flush()
        sock.settimeout(None)
        while True:
            try:
                chunk = sock.recv(65_536)
            except OSError:
                chunk = b""
            if not chunk:
                break
            _last_iq = time.monotonic()
            # Six complex samples of 48 kHz cs16 - 24 bytes - per 8 kHz frame,
            # counted in bytes so a sample split across two reads is not lost.
            carried += len(chunk)
            frames, carried = divmod(carried, 24)
            samples = []
            for _ in range(frames):
                value = 0 if encrypted else int(8192 * math.sin(phase))
                phase += 2 * math.pi * 1000 / 8000
                samples.extend([value] * channels)
            try:
                out.write(struct.pack(f"<{len(samples)}h", *samples))
                out.flush()
            except OSError:
                return 0
        sock.close()


if __name__ == "__main__":
    sys.exit(main())
