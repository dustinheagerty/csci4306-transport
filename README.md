# CSCI 4306 — Reliable Transport over UDP + Shared Drawing Canvas
Author: Dustin Heagerty (team of one)

| File | Purpose |
|---|---|
| transport.py | The Transport class (UDP, Go-Back-N window of 8, set TRANSPORT_WINDOW=1 for stop-and-wait) |
| conformance_test.py | Conformance checklist (cases 1-8) at loss 0 / 0.1 / 0.2; `--burst` = 100-message measurement |
| canvas.py | Shared canvas application (`host PORT` / `join HOST PORT`) |
| PROTOCOL.md | Application protocol specification, version 1 |
| stub/transport.py | Stub transport (`PYTHONPATH=stub python3 canvas.py ...`), kept for the fallback demo |
| report.pdf (also separate) | Report; rebuilt by `python3 make_report.py` |

Run: `python3 conformance_test.py` | host: `python3 canvas.py host 9000` | client: `python3 canvas.py join localhost 9000`
Lossy demo: prefix every command with `TRANSPORT_LOSS=0.1 TRANSPORT_DELAY=17.5`.
Case 8 (other cluster): classmate runs `--serve 9000`, you run `--remote HOST 9000`, then `python3 make_report.py`.
