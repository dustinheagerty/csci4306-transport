"""transport.py -- reliable, ordered, message-oriented delivery over ONE UDP socket.

Single-threaded.  All timers (retransmission, simulated delay, keep-alive) are
serviced inside send() and recv(); an application that stops calling both stops
retransmitting.  Go-Back-N with a cumulative ACK.  TRANSPORT_WINDOW=1 gives plain
stop-and-wait; the default window is 8.

Environment (read once, in the constructor):
  TRANSPORT_LOSS   0..1   fraction of outgoing datagrams discarded   (default 0)
  TRANSPORT_DELAY  ms     one-way hold time for each outgoing datagram (default 0)
  TRANSPORT_WINDOW int    messages allowed in flight                 (default 8)

Wire format (10-byte header, network byte order):
  ver|type : 1 byte   high nibble = version (1), low nibble = type
  flags    : 1 byte   reserved, always 0 (keeps the checksum 16-bit aligned)
  seq      : 4 bytes  DATA/KEEP: sequence number of this message (starts at 1)
                      ACK: next sequence number the sender of the ACK expects
                      SYN/SYNACK: random connection nonce
  length   : 2 bytes  payload length (0..1024)
  checksum : 2 bytes  Internet checksum of header (checksum=0) + payload
Types: 1 SYN, 2 SYNACK, 3 DATA, 4 ACK, 5 FIN, 6 KEEP (sequenced keep-alive, not delivered)
"""
import heapq
import os
import random
import select
import socket
import struct
import time
from collections import deque

VERSION = 1
SYN, SYNACK, DATA, ACK, FIN, KEEP = 1, 2, 3, 4, 5, 6
HDR = struct.Struct("!BBIHH")
MAX_MSG = 1024
RTO_INIT, RTO_MIN, RTO_MAX = 0.2, 0.05, 0.4   # seconds
KEEP_IDLE = 2.0                               # idle seconds before a keep-alive probe
MAX_QUEUE = 2048                              # send() applies back-pressure beyond this


def _checksum(b):
    if len(b) % 2:
        b += b"\0"
    s = sum(struct.unpack("!%dH" % (len(b) // 2), b))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return (~s) & 0xFFFF


def _env_float(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return float(default)


class _Entry:
    __slots__ = ("seq", "data", "t", "retx")

    def __init__(self, seq, data):
        self.seq, self.data, self.t, self.retx = seq, data, None, False


class _Peer:
    def __init__(self, pid, addr):
        now = time.monotonic()
        self.id, self.addr = pid, addr
        self.established = False
        self.closed = False
        self.nonce = 0
        self.next_seq = 1            # next sequence number to assign
        self.out = deque()           # unacked + unsent entries, oldest first
        self.sent = 0                # how many of `out` are in flight
        self.expected = 1            # next sequence number we will accept
        self.deadline = 0.0
        self.retries = 0
        self.rto = RTO_INIT
        self.srtt = None
        self.rttvar = 0.0
        self.last_heard = now
        self.last_keep = 0.0
        self.n_sent = self.n_recv = self.resent = self.dropped = 0


class Transport:
    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.loss = min(max(_env_float("TRANSPORT_LOSS", 0), 0.0), 1.0)
        self.delay = max(_env_float("TRANSPORT_DELAY", 0), 0.0) / 1000.0
        self.window = max(int(_env_float("TRANSPORT_WINDOW", 8)), 1)
        self.max_retries = 15
        self.by_id, self.by_addr, self.dead = {}, {}, {}
        self.next_id = 1
        self.inbox = deque()
        self.delayed = []            # heap of (release_time, n, addr, packet)
        self._n = 0
        self.listening = False
        self.port = None

    # ------------------------------------------------------------ public API
    def bind(self, port):
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("", port))
        self.port = self.sock.getsockname()[1]
        self.listening = True

    def connect(self, host, port):
        addr = (socket.gethostbyname(host), port)
        p = self._new_peer(addr)
        p.nonce = random.getrandbits(32)
        start = time.monotonic()
        next_syn = 0.0
        while not p.established:
            now = time.monotonic()
            if now - start > 5.0:
                self._drop_peer(p)
                raise ConnectionError("no answer from %s:%d" % addr)
            if now >= next_syn:
                self._emit(addr, self._pkt(SYN, p.nonce, b""), p)
                next_syn = now + 0.25
            self._poll()
            if not p.established:
                self._wait(0.02)
        return p.id

    def send(self, peer, data):
        data = bytes(data)
        if len(data) > MAX_MSG:
            raise ValueError("message is %d bytes; the limit is %d" % (len(data), MAX_MSG))
        p = self.by_id.get(peer)
        if p is None or p.closed:
            raise ConnectionError("peer %r is closed" % (peer,))
        while len(p.out) >= MAX_QUEUE and not p.closed:      # back-pressure
            self._poll()
            self._wait(0.01)
        if p.closed:
            raise ConnectionError("peer %r is closed" % (peer,))
        p.out.append(_Entry(p.next_seq, data))
        p.next_seq += 1
        p.n_sent += 1
        self._poll()

    def recv(self, timeout=None):
        end = None if timeout is None else time.monotonic() + timeout
        while True:
            self._poll()
            if self.inbox:
                return self.inbox.popleft()
            now = time.monotonic()
            if end is not None and now >= end:
                return None
            wait = self._next_wakeup(now)
            if end is not None:
                rem = end - now
                wait = rem if wait is None else min(wait, rem)
            self._wait(wait)

    def peers(self):
        return [i for i, p in self.by_id.items() if p.established and not p.closed]

    def close(self, peer=None):
        if peer is not None:
            p = self.by_id.get(peer)
            if p is not None:
                self._close_peer(p)
            return
        for p in list(self.by_id.values()):
            self._close_peer(p)
        end = time.monotonic() + self.delay + 0.2
        while self.delayed and time.monotonic() < end:
            self._release()
            self._wait(0.005)
        self.sock.close()

    def stats(self, peer):
        p = self.by_id.get(peer) or self.dead.get(peer)
        if p is None:
            raise KeyError(peer)
        return {
            "rtt_ms": round(p.srtt * 1000.0, 3) if p.srtt is not None else 0.0,
            "sent": p.n_sent, "received": p.n_recv,
            "resent": p.resent, "dropped": p.dropped,
            "rto_ms": round(p.rto * 1000.0, 1), "queued": len(p.out),
        }

    # -------------------------------------------------------------- internals
    def _pkt(self, typ, seq, data):
        vt = (VERSION << 4) | typ
        c = _checksum(HDR.pack(vt, 0, seq & 0xFFFFFFFF, len(data), 0) + data)
        return HDR.pack(vt, 0, seq & 0xFFFFFFFF, len(data), c) + data

    def _emit(self, addr, pkt, p=None):
        """Apply simulated loss and delay, then hand the datagram to UDP."""
        if self.loss and random.random() < self.loss:
            if p is not None:
                p.dropped += 1
            return
        if self.delay > 0:
            heapq.heappush(self.delayed, (time.monotonic() + self.delay, self._n, addr, pkt))
            self._n += 1
        else:
            self._sendto(addr, pkt)

    def _sendto(self, addr, pkt):
        try:
            self.sock.sendto(pkt, addr)
        except OSError:
            pass

    def _release(self):
        now = time.monotonic()
        while self.delayed and self.delayed[0][0] <= now:
            _, _, addr, pkt = heapq.heappop(self.delayed)
            self._sendto(addr, pkt)

    def _wait(self, timeout):
        try:
            select.select([self.sock], [], [], timeout)
        except (OSError, ValueError):
            pass

    def _next_wakeup(self, now):
        w = None
        if self.delayed:
            w = self.delayed[0][0] - now
        for p in self.by_id.values():
            if p.sent:
                c = p.deadline - now
            elif not p.out:
                c = max(p.last_heard, p.last_keep) + KEEP_IDLE - now
            else:
                continue
            w = c if w is None else min(w, c)
        return None if w is None else max(w, 0.0)

    def _poll(self):
        """Release due delayed datagrams, drain the socket, run all timers."""
        self._release()
        for _ in range(2000):
            try:
                r, _, _ = select.select([self.sock], [], [], 0)
                if not r:
                    break
                pkt, addr = self.sock.recvfrom(2048)
            except OSError:
                continue
            self._handle(pkt, addr)
        now = time.monotonic()
        for p in list(self.by_id.values()):
            self._service(p, now)

    def _new_peer(self, addr):
        p = _Peer(self.next_id, addr)
        self.next_id += 1
        self.by_id[p.id] = p
        self.by_addr[addr] = p
        return p

    def _drop_peer(self, p):
        p.closed = True
        self.by_id.pop(p.id, None)
        if self.by_addr.get(p.addr) is p:
            del self.by_addr[p.addr]
        self.dead[p.id] = p

    def _close_peer(self, p):
        end = time.monotonic() + 0.5
        while p.out and not p.closed and time.monotonic() < end:
            self._poll()
            self._wait(0.01)
        if not p.closed:
            for _ in range(3):
                self._emit(p.addr, self._pkt(FIN, 0, b""), p)
            self._drop_peer(p)

    def _tx(self, p, e, now):
        typ = KEEP if e.data is None else DATA
        self._emit(p.addr, self._pkt(typ, e.seq, e.data or b""), p)
        if e.t is None:
            e.t = now

    def _service(self, p, now):
        if p.closed or not p.established:
            return
        if not p.out and now - max(p.last_heard, p.last_keep) > KEEP_IDLE:
            p.last_keep = now                       # idle: probe with a sequenced keep-alive
            p.out.append(_Entry(p.next_seq, None))
            p.next_seq += 1
        while p.sent < len(p.out) and p.sent < self.window:
            if p.sent == 0:
                p.deadline = now + p.rto
            self._tx(p, p.out[p.sent], now)
            p.sent += 1
        if p.sent and now >= p.deadline:            # timeout: Go-Back-N
            p.retries += 1
            if p.retries > self.max_retries:
                self._drop_peer(p)                  # clause 1: peer reported closed
                return
            p.rto = min(p.rto * 2, RTO_MAX)
            for i in range(p.sent):
                e = p.out[i]
                e.retx = True
                self._tx(p, e, now)
                p.resent += 1
            p.deadline = now + p.rto

    def _ack(self, p, ackno, now):
        if ackno > p.next_seq:
            return
        last, n = None, 0
        while p.out and p.out[0].seq < ackno:
            last = p.out.popleft()
            n += 1
        if not n:
            return
        p.sent = max(0, p.sent - n)
        p.retries = 0
        if not last.retx and last.t is not None:
            s = now - last.t
            if p.srtt is None:
                p.srtt, p.rttvar = s, s / 2
            else:
                p.rttvar = 0.75 * p.rttvar + 0.25 * abs(p.srtt - s)
                p.srtt = 0.875 * p.srtt + 0.125 * s
        p.rto = RTO_INIT if p.srtt is None else min(max(p.srtt + 4 * p.rttvar, RTO_MIN), RTO_MAX)
        p.deadline = now + p.rto

    def _handle(self, pkt, addr):
        p = self.by_addr.get(addr)
        if len(pkt) < HDR.size:
            return
        vt, _flags, seq, length, _ = HDR.unpack_from(pkt)
        if (vt >> 4) != VERSION or length > MAX_MSG or length != len(pkt) - HDR.size \
                or _checksum(pkt) != 0:
            if p:
                p.dropped += 1                      # corrupt or malformed
            return
        typ, data, now = vt & 15, pkt[HDR.size:], time.monotonic()
        if typ == SYN:
            if not self.listening:
                return
            if p is not None and p.nonce != seq:    # same address, new connection
                self._drop_peer(p)
                p = None
            if p is None:
                p = self._new_peer(addr)
                p.nonce = seq
                p.established = True
            p.last_heard = now
            self._emit(addr, self._pkt(SYNACK, seq, b""), p)
            return
        if p is None:
            return
        p.last_heard = now
        if typ == SYNACK:
            if seq == p.nonce:
                p.established = True
        elif typ == ACK:
            p.established = True
            self._ack(p, seq, now)
        elif typ in (DATA, KEEP):
            p.established = True
            if seq == p.expected:
                p.expected += 1
                if typ == DATA:
                    self.inbox.append((p.id, data))
                    p.n_recv += 1
            else:
                p.dropped += 1                      # duplicate or out of order
            self._emit(addr, self._pkt(ACK, p.expected, b""), p)
        elif typ == FIN:
            self._drop_peer(p)
