#!/usr/bin/env python3
"""Shared terminal drawing canvas.  Application protocol v1 -- see PROTOCOL.md.

  python3 canvas.py host PORT          # holds the canvas, relays paints, shows peer stats
  python3 canvas.py join HOST PORT     # paint:  arrows/WASD move, space paint, 1-8 color,
                                       #         0/e erase, p pen down/up, q quit

Imports nothing but transport.py (no socket, no struct).  One thread: keyboard ->
recv(timeout=0.05) -> redraw, so the transport's timers are serviced every pass.
"""
import os
import select
import shutil
import sys
import termios
import time
import tty

from transport import Transport

PROTO_VERSION = 1
COLS, ROWS = 36, 20
NCOLORS = 8
J, W, P, L, E = b"J", b"W", b"P", b"L", b"E"
ERR_VERSION, ERR_BAD_FIELD, ERR_NOT_JOINED = 1, 2, 3
ERR_TEXT = {ERR_VERSION: "version mismatch", ERR_BAD_FIELD: "bad message", ERR_NOT_JOINED: "not joined"}
BG = [None, 41, 42, 43, 44, 45, 46, 47, 40]          # color id 1..8 -> ANSI background; 0 = blank
NAMES = ["blank", "red", "green", "yellow", "blue", "magenta", "cyan", "white", "black"]


class Board:
    def __init__(self):
        self.cells = bytearray(COLS * ROWS)

    def set(self, x, y, c):
        self.cells[y * COLS + x] = c


class Screen:
    """Buffers escape sequences and only emits cells / rows that changed."""

    def __init__(self):
        self.shadow, self.buf = {}, []

    def clear(self):
        self.shadow.clear()
        sys.stdout.write("\x1b[0m\x1b[2J\x1b[?25l")
        sys.stdout.flush()

    def cell(self, x, y, color, cursor=False):
        key = (color, cursor)
        if self.shadow.get((x, y)) == key:
            return
        self.shadow[(x, y)] = key
        pos = "\x1b[%d;%dH" % (y + 1, 2 * x + 1)
        if color == 0:
            body = "\x1b[0;7m[]" if cursor else "\x1b[0;2m. "
        else:
            fg = "30" if color == 7 else "1;37"
            body = "\x1b[%dm%s" % (BG[color], ("\x1b[%sm[]" % fg) if cursor else "  ")
        self.buf.append(pos + body + "\x1b[0m")

    def text(self, row, s):
        s = s[:79].ljust(79)
        if self.shadow.get(("t", row)) == s:
            return
        self.shadow[("t", row)] = s
        self.buf.append("\x1b[%d;1H\x1b[0m%s" % (row, s))

    def flush(self):
        if self.buf:
            sys.stdout.write("".join(self.buf))
            sys.stdout.flush()
            self.buf = []


def read_keys():
    """Non-blocking keyboard read; arrow keys (ESC [ A-D) are decoded."""
    if not select.select([sys.stdin], [], [], 0)[0]:
        return []
    data, keys, i = os.read(sys.stdin.fileno(), 64), [], 0
    arrows = {b"A": "up", b"B": "down", b"C": "right", b"D": "left"}
    while i < len(data):
        if data[i:i + 2] == b"\x1b[" and data[i + 2:i + 3] in arrows:
            keys.append(arrows[data[i + 2:i + 3]])
            i += 3
        else:
            keys.append(chr(data[i]))
            i += 1
    return keys


def check_size():
    size = shutil.get_terminal_size()
    if size.columns < 72 or size.lines < 22:
        sys.exit("Terminal is %dx%d; need at least 72x22 (an 80x24 window works)." % (size.columns, size.lines))


def peer_line(t, pids, compact=False):
    parts = []
    for p in pids:
        try:
            s = t.stats(p)
        except KeyError:
            continue
        if compact:
            parts.append("#%d %.0fms re%d dr%d" % (p, s["rtt_ms"], s["resent"], s["dropped"]))
        else:
            parts.append("#%d rtt %.1fms resent %d dropped %d" % (p, s["rtt_ms"], s["resent"], s["dropped"]))
    return parts


def terminal_loop(body):
    """Raw keyboard mode with the terminal restored in a finally block."""
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        body()
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
        sys.stdout.write("\x1b[0m\x1b[?25h\x1b[2J\x1b[H")
        sys.stdout.flush()


# ----------------------------------------------------------------------- host
def run_host(port):
    check_size()
    t, board, members = Transport(), Board(), set()
    t.bind(port)
    scr, note, painted, quit_ = Screen(), "", [0], [False]

    def reject(pid, code):
        try:
            t.send(pid, E + bytes([code]))
        except ConnectionError:
            pass

    def handle(pid, data):
        kind = data[:1]
        if kind == J:
            if len(data) != 2:
                return reject(pid, ERR_BAD_FIELD)
            if data[1] != PROTO_VERSION:
                reject(pid, ERR_VERSION)
                return t.close(pid)
            members.add(pid)                       # a repeated JOIN just re-sends the canvas
            t.send(pid, W + bytes([PROTO_VERSION, COLS, ROWS]) + bytes(board.cells))
        elif pid not in members:
            reject(pid, ERR_NOT_JOINED)
        elif kind == P:
            if len(data) != 4 or data[1] >= COLS or data[2] >= ROWS or data[3] > NCOLORS:
                return reject(pid, ERR_BAD_FIELD)
            board.set(data[1], data[2], data[3])
            painted[0] += 1
            for q in list(members):                # relay to everyone, sender included
                t.send(q, data)
        elif kind == L:
            members.discard(pid)
            t.close(pid)
        # unknown message types are ignored

    def body():
        scr.clear()
        while not quit_[0]:
            if any(k in ("q", "\x03") for k in read_keys()):
                break
            m, n = t.recv(timeout=0.05), 0
            while m is not None and n < 200:
                try:
                    if m[1]:
                        handle(*m)
                except ConnectionError:
                    pass
                m, n = t.recv(timeout=0), n + 1
            live = set(t.peers())
            members.intersection_update(live)      # peers the transport reports closed have left
            for y in range(ROWS):
                for x in range(COLS):
                    scr.cell(x, y, board.cells[y * COLS + x])
            parts = peer_line(t, sorted(live), compact=True)
            line, shown = "", 0
            for s in parts:
                if len(line) + len(s) + 3 > 66:
                    break
                line += (" | " if line else "") + s
                shown += 1
            if len(parts) > shown:
                line += "  +%d more" % (len(parts) - shown)
            scr.text(21, line or "no peers connected")
            scr.text(22, "HOST :%d painters %d cells %d | per peer: rtt, re=resent, dr=dropped | q quit" % (
                port, len(members), painted[0]))
            scr.flush()

    try:
        terminal_loop(body)
    finally:
        t.close()


# --------------------------------------------------------------------- client
def run_client(host, port):
    check_size()
    t = Transport()
    try:
        server = t.connect(host, port)
    except (ConnectionError, OSError) as e:
        sys.exit("could not reach %s:%d (%s)" % (host, port, e))
    board, scr = Board(), Screen()
    st = {"x": COLS // 2, "y": ROWS // 2, "color": 1, "pen": False, "joined": False, "msg": "joining..."}
    t.send(server, J + bytes([PROTO_VERSION]))

    def paint(c):
        board.set(st["x"], st["y"], c)             # draw now; the host's echo fixes the final order
        t.send(server, P + bytes([st["x"], st["y"], c]))

    def on_key(k):
        dx = dy = 0
        if k in ("up", "w", "W"): dy = -1
        elif k in ("down", "s", "S"): dy = 1
        elif k in ("left", "a", "A"): dx = -1
        elif k in ("right", "d", "D"): dx = 1
        elif k == " ": paint(st["color"])
        elif k in ("0", "e", "E"): paint(0)
        elif k in "12345678" and len(k) == 1: st["color"] = int(k)
        elif k in ("p", "P"): st["pen"] = not st["pen"]
        elif k in ("q", "Q", "\x03"): return True
        if dx or dy:
            st["x"] = min(max(st["x"] + dx, 0), COLS - 1)
            st["y"] = min(max(st["y"] + dy, 0), ROWS - 1)
            if st["pen"]:
                paint(st["color"])
        return False

    def on_message(data):
        kind = data[:1]
        if kind == W and len(data) == 4 + COLS * ROWS and data[1] == PROTO_VERSION \
                and data[2] == COLS and data[3] == ROWS:
            board.cells[:] = data[4:]
            st["joined"], st["msg"] = True, ""
        elif kind == P and len(data) == 4 and data[1] < COLS and data[2] < ROWS and data[3] <= NCOLORS:
            board.set(data[1], data[2], data[3])
        elif kind == E and len(data) == 2:
            st["msg"] = "host says: " + ERR_TEXT.get(data[1], "error %d" % data[1])

    def body():
        scr.clear()
        while True:
            if any(on_key(k) for k in read_keys()):
                return
            m, n = t.recv(timeout=0.05), 0
            while m is not None and n < 200:
                on_message(m[1])
                m, n = t.recv(timeout=0), n + 1
            if server not in t.peers():
                st["msg"] = "host disconnected"
            cursor = st["y"] * COLS + st["x"]
            for i in range(COLS * ROWS):
                scr.cell(i % COLS, i // COLS, board.cells[i], i == cursor)
            net = peer_line(t, [server])
            scr.text(21, "%s | color %d %s | at %d,%d | pen %s %s" % (
                net[0] if net else "host closed", st["color"], NAMES[st["color"]],
                st["x"], st["y"], "ON" if st["pen"] else "off", st["msg"]))
            scr.text(22, "arrows/WASD move  space paint  1-8 color  0 erase  p pen  q quit")
            scr.flush()
            if st["msg"] == "host disconnected":
                time.sleep(1.5)
                return

    try:
        terminal_loop(body)
    finally:
        try:
            t.send(server, L)
        except (ConnectionError, ValueError):
            pass
        t.close()


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) == 2 and a[0] == "host":
        run_host(int(a[1]))
    elif len(a) == 3 and a[0] == "join":
        run_client(a[1], int(a[2]))
    else:
        sys.exit(__doc__)
