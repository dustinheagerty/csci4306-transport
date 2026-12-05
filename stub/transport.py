"""STUB transport: same seven methods, none of the machinery. Use with  PYTHONPATH=stub python3 canvas.py ...
send = one sendto, recv = one recvfrom.  Drops TRANSPORT_LOSS of sends; rtt_ms = 2*TRANSPORT_DELAY; stats are zeros."""
import os, random, select, socket, time


class Transport:
    def __init__(self):
        self.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.loss = float(os.environ.get("TRANSPORT_LOSS", 0))
        self.delay = float(os.environ.get("TRANSPORT_DELAY", 0))
        self.ids, self.addr, self.n = {}, {}, 0

    def _peer(self, a):
        if a not in self.ids:
            self.n += 1
            self.ids[a], self.addr[self.n] = self.n, a
        return self.ids[a]

    def bind(self, port):
        self.s.bind(("", port))
        self.port = self.s.getsockname()[1]

    def connect(self, host, port):
        a = (socket.gethostbyname(host), port)
        p = self._peer(a)
        self.s.sendto(b"", a)          # hello, so the host learns our address
        return p

    def send(self, peer, data):
        if len(data) > 1024:
            raise ValueError("too long")
        if random.random() < self.loss:
            return
        self.s.sendto(data, self.addr[peer])

    def recv(self, timeout=None):
        end = None if timeout is None else time.monotonic() + timeout
        while True:
            left = None if end is None else max(0.0, end - time.monotonic())
            if not select.select([self.s], [], [], left)[0]:
                return None
            data, a = self.s.recvfrom(2048)
            p = self._peer(a)
            if data:
                return p, data

    def peers(self):
        return list(self.addr)

    def close(self, peer=None):
        if peer is None:
            self.s.close()
        else:
            self.addr.pop(peer, None)

    def stats(self, peer):
        return dict(rtt_ms=2 * self.delay, sent=0, received=0, resent=0, dropped=0)
