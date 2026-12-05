#!/usr/bin/env python3
"""Conformance checklist for transport.py (cases 1-8) plus the 100-message burst measurement.

  python3 conformance_test.py                 # all 8 cases at TRANSPORT_LOSS = 0, 0.1, 0.2
  python3 conformance_test.py --remote HOST PORT   # also run case 8 against a classmate's VM
  python3 conformance_test.py --serve PORT         # classmate side of case 8 (echo host)
  python3 conformance_test.py --burst              # 100 messages back to back, window 1 vs 8
  TRANSPORT_LOSS=0.1 python3 conformance_test.py --single   # one loss setting only

The test process is the host; echo clients run as child processes (processes, not threads).
"""
import json
import multiprocessing as mp
import os
import re
import signal
import subprocess
import sys
import time

from transport import Transport

HERE = os.path.dirname(os.path.abspath(__file__))
CTX = mp.get_context("fork")
RESULTS = []


def report(case, name, ok, detail=""):
    RESULTS.append({"case": case, "name": name, "status": "PASS" if ok else "FAIL", "detail": detail})
    print("%s case %s: %s %s" % ("PASS" if ok else "FAIL", case, name, ("(" + detail + ")") if detail else ""), flush=True)


def skip(case, name, why):
    RESULTS.append({"case": case, "name": name, "status": "SKIP", "detail": why})
    print("SKIP case %s: %s (%s)" % (case, name, why), flush=True)


# ------------------------------------------------------------------ helpers
def echo_client(port, idx):
    t = Transport()
    srv = t.connect("127.0.0.1", port)
    t.send(srv, b"hello%d" % idx)                   # lets the host tell the children apart
    while True:
        m = t.recv(timeout=0.05)
        if m:
            t.send(m[0], m[1])


def sink_client(port, n):
    t = Transport()
    srv = t.connect("127.0.0.1", port)
    got = 0
    while got < n:
        if t.recv(timeout=0.05):
            got += 1
    t.send(srv, b"done")
    for _ in range(40):
        t.recv(timeout=0.05)


def serve(port):
    t = Transport()
    t.bind(port)
    print("echo host listening on UDP %d" % port, flush=True)
    while True:
        m = t.recv(timeout=0.05)
        if m:
            t.send(m[0], m[1])


def start(n):
    host = Transport()
    host.bind(0)
    kids = [CTX.Process(target=echo_client, args=(host.port, i), daemon=True) for i in range(n)]
    for k in kids:
        k.start()
    host.who, end = {}, time.time() + 10             # child index -> peer id
    while len(host.who) < n and time.time() < end:
        m = host.recv(timeout=0.02)
        if m and m[1].startswith(b"hello"):
            host.who[int(m[1][5:])] = m[0]
    return host, kids


def stop(host, kids):
    for k in kids:
        try:
            os.kill(k.pid, signal.SIGCONT)
        except OSError:
            pass
        k.kill()
    host.sock.close()


def exchange(host, plan, timeout=90, settle=0.4):
    """Send plan[peer] (a list of messages) to each peer; collect what echoes back."""
    got = {p: [] for p in plan}
    for p, msgs in plan.items():
        for m in msgs:
            host.send(p, m)
    end = time.time() + timeout
    while time.time() < end and any(len(got[p]) < len(plan[p]) for p in plan):
        m = host.recv(timeout=0.02)
        if m:
            got.setdefault(m[0], []).append(m[1])
    end = time.time() + settle                      # nothing extra (duplicates) may follow
    while time.time() < end:
        m = host.recv(timeout=0.02)
        if m:
            got.setdefault(m[0], []).append(m[1])
    return got


def ping_ms(host):
    try:
        out = subprocess.run(["ping", "-c", "5", "-q", host], capture_output=True, text=True, timeout=30).stdout
        return float(re.search(r"= [\d.]+/([\d.]+)/", out).group(1))
    except Exception:
        return None


# -------------------------------------------------------------------- cases
def cases_1_to_6():
    host, kids = start(1)
    p = host.who[0]
    got = exchange(host, {p: [b"\x42"]})
    report(1, "1-byte message arrives unchanged", got[p] == [b"\x42"])
    big = bytes(range(256)) * 4
    got = exchange(host, {p: [big]})
    report(2, "1024-byte message arrives unchanged", len(big) == 1024 and got[p] == [big])
    before = host.stats(p)["sent"]
    try:
        host.send(p, b"x" * 1025)
        raised = False
    except ValueError:
        raised = True
    got = exchange(host, {p: []}, settle=0.4)
    report(3, "1025-byte message raises ValueError, nothing sent",
           raised and host.stats(p)["sent"] == before and got[p] == [])
    plan = [b"%04d" % i + b"x" * (i % 40) for i in range(1000)]
    t0 = time.time()
    got = exchange(host, {p: plan})
    st = host.stats(p)
    report(4, "1000 messages back to back, in order, once each", got[p] == plan,
           "%.1fs, resent %d, dropped %d" % (time.time() - t0, st["resent"], st["dropped"]))
    ms = []
    for _ in range(5):
        a = time.monotonic()
        r = host.recv(timeout=0.05)
        ms.append((time.monotonic() - a) * 1000)
    report(6, "recv(timeout=0.05) with no traffic returns None in ~50 ms",
           r is None and all(40 <= x <= 90 for x in ms), "%.0f-%.0f ms" % (min(ms), max(ms)))
    stop(host, kids)


def case_5():
    host, kids = start(3)
    pids = sorted(host.who.values())
    plan = {q: [("peer%d-%03d" % (q, i)).encode() for i in range(100)] for q in pids}
    got = exchange(host, plan)
    report(5, "three peers at once; each receives only its own messages",
           len(pids) == 3 and all(got[q] == plan[q] for q in pids), "peers %s" % pids)
    stop(host, kids)


def case_7():
    host, kids = start(2)
    a, b = host.who[0], host.who[1]
    exchange(host, {a: [b"hi"], b: [b"hi"]})
    os.kill(kids[1].pid, signal.SIGSTOP)           # peer b stops answering
    host.send(b, b"are you there?")
    ok_a, i, end = True, 0, time.time() + 40
    while b in host.peers() and time.time() < end:
        got = exchange(host, {a: [b"a%d" % i]}, timeout=10, settle=0.0)
        ok_a = ok_a and got[a] == [b"a%d" % i]
        i += 1
        host.recv(timeout=0.05)
    report(7, "silent peer reported closed; other peers keep working",
           b not in host.peers() and a in host.peers() and ok_a and i > 0,
           "closed after ~%.0fs, %d msgs to the live peer" % (40 - (end - time.time()), i))
    stop(host, kids)


def case_8_simulated():
    """Local sanity check: with TRANSPORT_DELAY=17.5 at both ends, rtt_ms should be near 35."""
    old = os.environ.get("TRANSPORT_DELAY")
    os.environ["TRANSPORT_DELAY"] = "17.5"
    host, kids = start(1)
    p = host.who[0]
    exchange(host, {p: [b"m%02d" % i for i in range(30)]})
    rtt = host.stats(p)["rtt_ms"]
    stop(host, kids)
    if old is None:
        del os.environ["TRANSPORT_DELAY"]
    else:
        os.environ["TRANSPORT_DELAY"] = old
    report("8-sim", "rtt_ms on a simulated 35 ms path is within 2x of 35 ms", 17.5 <= rtt <= 70, "rtt_ms=%.1f" % rtt)


def case_8_remote(hostname, port):
    t = Transport()
    try:
        p = t.connect(hostname, port)
    except ConnectionError as e:
        return report(8, "rtt_ms within 2x of ping (remote %s)" % hostname, False, str(e))
    msgs = [b"r%02d" % i for i in range(30)]
    got = exchange(t, {p: msgs}, timeout=60)
    rtt, ping = t.stats(p)["rtt_ms"], ping_ms(hostname)
    ok = ping is not None and got[p] == msgs and ping / 2 <= rtt <= ping * 2
    report(8, "rtt_ms within 2x of ping (remote %s)" % hostname, ok,
           "rtt_ms=%.1f ping=%s" % (rtt, "n/a" if ping is None else "%.1f" % ping))


# -------------------------------------------------------------------- burst
def burst(delay, window, n=100):
    os.environ["TRANSPORT_DELAY"], os.environ["TRANSPORT_WINDOW"] = str(delay), str(window)
    host = Transport()
    host.bind(0)
    kid = CTX.Process(target=sink_client, args=(host.port, n), daemon=True)
    kid.start()
    while not host.peers():
        host.recv(timeout=0.02)
    p = host.peers()[0]
    t0 = time.monotonic()
    for i in range(n):
        host.send(p, b"%03d" % i)
    while True:
        m = host.recv(timeout=0.01)
        if m and m[1] == b"done":
            break
    secs = time.monotonic() - t0
    host.sock.close()
    kid.kill()
    return secs


def run_burst():
    out = []
    print("100 messages back to back (time until the receiver confirms all 100)")
    for delay in (0, 17.5, 27.5):
        row = {"rtt_ms": 2 * delay}
        for window in (1, 8):
            row["w%d" % window] = round(burst(delay, window), 3)
        out.append(row)
        print("  RTT %5.1f ms   stop-and-wait %.2fs   window of 8 %.2fs   speed-up x%.1f" % (
            row["rtt_ms"], row["w1"], row["w8"], row["w1"] / max(row["w8"], 1e-9)), flush=True)
    json.dump(out, open(os.path.join(HERE, "burst_results.json"), "w"), indent=1)


# --------------------------------------------------------------------- main
def single(remote):
    loss = os.environ.get("TRANSPORT_LOSS", "0")
    print("=== conformance checklist at TRANSPORT_LOSS=%s ===" % loss, flush=True)
    cases_1_to_6()
    case_5()
    case_7()
    case_8_simulated()
    if remote:
        case_8_remote(*remote)
    else:
        skip(8, "rtt_ms within 2x of ping (another cluster)", "run with --remote HOST PORT against a classmate's VM")
    json.dump({"loss": loss, "results": RESULTS}, open(os.path.join(HERE, "results_%s.json" % loss), "w"), indent=1)
    return all(r["status"] != "FAIL" for r in RESULTS)


def main():
    a = sys.argv[1:]
    remote = None
    if "--remote" in a:
        i = a.index("--remote")
        remote = (a[i + 1], int(a[i + 2]))
    if "--serve" in a:
        return serve(int(a[a.index("--serve") + 1]))
    if "--burst" in a:
        return run_burst()
    if "--single" in a:
        sys.exit(0 if single(remote) else 1)
    allok, merged = True, {}
    for loss in ("0", "0.1", "0.2"):
        env = dict(os.environ, TRANSPORT_LOSS=loss)
        cmd = [sys.executable, os.path.abspath(__file__), "--single"] + (["--remote", a[a.index("--remote") + 1], a[a.index("--remote") + 2]] if remote else [])
        allok &= subprocess.run(cmd, env=env).returncode == 0
        merged[loss] = json.load(open(os.path.join(HERE, "results_%s.json" % loss)))["results"]
    json.dump(merged, open(os.path.join(HERE, "conformance_results.json"), "w"), indent=1)
    print("\nALL CASES PASSED at all three loss settings" if allok else "\nSOME CASES FAILED")
    sys.exit(0 if allok else 1)


if __name__ == "__main__":
    main()
