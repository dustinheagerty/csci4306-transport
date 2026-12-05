#!/usr/bin/env python3
"""Measures what the canvas protocol sees at TRANSPORT_LOSS=0.1 over the stub vs over transport.py.
A client sends 400 PAINT messages for 400 distinct cells; the host counts how many arrive."""
import json, multiprocessing as mp, os, sys, time

N = 400


def run(which):
    os.environ["TRANSPORT_LOSS"] = "0.1"
    if which == "stub":
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "stub"))
    from transport import Transport
    host = Transport()
    host.bind(0)
    port = host.port

    rx, tx = mp.get_context('fork').Pipe(False)

    def client():
        t = Transport()
        s = t.connect("127.0.0.1", port)
        for i in range(N):
            t.send(s, b"P" + bytes([i % 36, i // 36, 1 + i % 8]))
            t.recv(timeout=0.002)
        end = time.time() + (3 if which == "stub" else 20)
        while time.time() < end:
            t.recv(timeout=0.02)
        if which != 'stub':
            tx.send(t.stats(s))

    kid = mp.get_context("fork").Process(target=client, daemon=True)
    kid.start()
    cells, end = set(), time.time() + (6 if which == "stub" else 30)
    while time.time() < end and len(cells) < N:
        m = host.recv(timeout=0.02)
        if m and m[1][:1] == b"P":
            cells.add((m[1][1], m[1][2]))
    stats = {} if which == "stub" else (rx.recv() if rx.poll(25) else {})
    kid.kill()
    return {"sent": N, "cells_arrived": len(cells), "blank": N - len(cells), "host_stats": stats}


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else None
    if which:
        print(json.dumps(run(which)))
    else:
        import subprocess
        out = {w: json.loads(subprocess.check_output([sys.executable, __file__, w])) for w in ("stub", "real")}
        json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "stub_vs_transport.json"), "w"), indent=1)
        print(json.dumps(out, indent=1))
