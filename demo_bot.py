#!/usr/bin/env python3
"""Headless painter used by the demo recording: joins a host and draws a pattern (protocol v1)."""
import sys
from transport import Transport

host, port, row = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
t = Transport()
srv = t.connect(host, port)
t.send(srv, b"J\x01")
x, color = 0, 2
while True:
    for _ in range(6):                                 # recv() also drives retransmission
        t.recv(timeout=0.05)
    if srv not in t.peers():
        break
    t.send(srv, b"P" + bytes([x % 36, row, color]))
    x += 1
    if x % 36 == 0:
        color = color % 8 + 1
