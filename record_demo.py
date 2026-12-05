#!/usr/bin/env python3
"""Records demo.cast (asciicast v2) by running the REAL stack in pseudo-terminals:
   1. conformance checklist at loss 0 / 0.1 / 0.2
   2. canvas over our transport at TRANSPORT_LOSS=0   (client's screen, scripted painting)
   3. canvas at TRANSPORT_LOSS=0.1 TRANSPORT_DELAY=17.5 (client's screen, then the host's screen)
Play it:  asciinema play demo.cast      (or upload with: asciinema upload demo.cast)
"""
import fcntl
import json
import os
import pty
import select
import signal
import struct
import subprocess
import sys
import termios
import time

HERE = os.path.dirname(os.path.abspath(__file__))
COLS, ROWS = 80, 24
events, clock = [], [0.0]


def emit(text, dt=0.0):
    clock[0] += dt
    events.append([round(clock[0], 4), "o", text])


def caption(lines, pause=2.5):
    emit("\x1b[0m\x1b[2J\x1b[H\x1b[?25h")
    for ln in lines:
        for ch in ln:
            emit(ch, 0.02)
        emit("\r\n", 0.2)
    emit("", pause)


def spawn(argv, env):
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(HERE)
        os.execvpe(argv[0], argv, dict(os.environ, **env, TERM="xterm-256color"))
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))
    return pid, fd


def pump(fds, record, secs, keys=()):
    """Run `secs` seconds; timestamp output of fd `record`, drain the others, send timed keys."""
    keys, start, last = sorted(keys), time.monotonic(), time.monotonic()
    while time.monotonic() - start < secs:
        now = time.monotonic() - start
        while keys and keys[0][0] <= now:
            os.write(fds["client"], keys.pop(0)[1].encode())
        r, _, _ = select.select(list(fds.values()), [], [], 0.02)
        t = time.monotonic()
        for name, fd in fds.items():
            if fd in r:
                try:
                    data = os.read(fd, 65536)
                except OSError:
                    continue
                if fd == record and data:
                    emit(data.decode("utf-8", "replace"), t - last)
                    last = t


def canvas_scene(loss, delay, port, host_after=0):
    env = {"TRANSPORT_LOSS": str(loss), "TRANSPORT_DELAY": str(delay)}
    hpid, hfd = spawn([sys.executable, "canvas.py", "host", str(port)], env)
    time.sleep(0.6)
    bots = [subprocess.Popen([sys.executable, "demo_bot.py", "127.0.0.1", str(port), str(r)],
                             env=dict(os.environ, **env), stdout=subprocess.DEVNULL) for r in (3, 16)]
    cpid, cfd = spawn([sys.executable, "canvas.py", "join", "127.0.0.1", str(port)], env)
    box = "p" + "d" * 10 + "s" * 5 + "a" * 10 + "w" * 5 + "p"            # pen: draw a rectangle
    keys = [(1.5, "3"), (2.0, box[0]), *[(2.2 + 0.12 * i, c) for i, c in enumerate(box[1:-1])],
            (2.2 + 0.12 * len(box), "p"), (6.5, "1"), (6.8, "ddddd"), (7.2, " "), (7.5, "dd"), (7.9, " "),
            (8.3, "2"), (8.5, "ssss"), (9.0, "p"), (9.1, "aaaaaa"), (9.9, "p")]
    fds = {"host": hfd, "client": cfd}
    pump(fds, cfd, 15, keys)
    if host_after:
        caption(["--- the HOST's screen: one stats entry per connected peer ---"], 2.0)
        pump(fds, hfd, host_after)
    os.write(cfd, b"q")
    pump(fds, cfd, 1.0)
    for b in bots:
        b.kill()
    for p in (cpid, hpid):
        try:
            os.kill(p, signal.SIGKILL)
        except OSError:
            pass
    os.waitpid(cpid, 0)
    os.waitpid(hpid, 0)


def main():
    caption(["Reliable transport over UDP + shared drawing canvas (CSCI 4306)", "",
             "Part 1: conformance checklist at TRANSPORT_LOSS = 0, 0.1, 0.2"], 3)
    emit("\x1b[0m\x1b[2J\x1b[H")
    pid, fd = spawn([sys.executable, "conformance_test.py"], {})
    last = time.monotonic()
    while True:
        r, _, _ = select.select([fd], [], [], 0.1)
        t = time.monotonic()
        if r:
            try:
                data = os.read(fd, 65536)
            except OSError:
                break
            if not data:
                break
            emit(data.decode("utf-8", "replace"), min(t - last, 1.5))
            last = t
    os.waitpid(pid, 0)
    emit("", 3)
    caption(["Part 2: canvas, TRANSPORT_LOSS=0", "  (host + 2 painting bots + this client; 'p' = pen)"], 2.5)
    canvas_scene(0, 0, 9101)
    caption(["Part 3: canvas, TRANSPORT_LOSS=0.1 TRANSPORT_DELAY=17.5", "",
             "  Watch the status line: resent and dropped climb while the canvas stays correct."], 3)
    canvas_scene(0.1, 17.5, 9102, host_after=7)
    caption(["Done.  Everything above ran over our own transport.py (UDP, no TCP)."], 3)
    out = os.path.join(HERE, "demo.cast")
    with open(out, "w") as f:
        f.write(json.dumps({"version": 2, "width": COLS, "height": ROWS, "timestamp": int(time.time()),
                            "title": "Reliable UDP transport + shared canvas"}) + "\n")
        for e in events:
            f.write(json.dumps(e) + "\n")
    print("wrote %s (%.0f s)" % (out, clock[0]))


if __name__ == "__main__":
    main()
