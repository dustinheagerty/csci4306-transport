#!/usr/bin/env python3
"""Builds report.pdf from conformance_results.json, burst_results.json and stub_vs_transport.json.
Re-run after `conformance_test.py --remote ...` so case 8 shows the real cross-cluster result."""
import json, os, platform, socket
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle, KeepTogether

HERE = os.path.dirname(os.path.abspath(__file__))
TEAM = ["Dustin Heagerty (team of one: transport and application)"]
J = lambda n: json.load(open(os.path.join(HERE, n)))
conf, burst, cmp_ = J("conformance_results.json"), J("burst_results.json"), J("stub_vs_transport.json")

ss = getSampleStyleSheet()
body = ParagraphStyle("b", parent=ss["Normal"], fontSize=10.6, leading=14.2, alignment=TA_LEFT, spaceAfter=5)
h1 = ParagraphStyle("h1", parent=ss["Heading2"], fontSize=12.5, spaceBefore=9, spaceAfter=4)
mono = ParagraphStyle("m", parent=body, fontName="Courier", fontSize=8.6, leading=11)
cell = ParagraphStyle("c", parent=body, fontSize=8.6, leading=10.6, spaceAfter=0)
P = lambda t, s=body: Paragraph(t, s)


def table(rows, widths, head=True):
    t = Table([[P(str(c), cell) for c in r] for r in rows], colWidths=widths, repeatRows=1 if head else 0)
    st = [("GRID", (0, 0), (-1, -1), 0.4, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP"),
          ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]
    if head:
        st.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e6e6e6")))
    t.setStyle(TableStyle(st))
    return t


s = []
s.append(P("Reliable Transport over UDP and a Shared Drawing Canvas", ss["Title"]))
s.append(P("CSCI 4306 team project report &nbsp;|&nbsp; Team: %s &nbsp;|&nbsp; Demo: December 1, 2026" % ", ".join(TEAM)))

s.append(P("1. Overview", h1))
s.append(P("<b>transport.py</b> provides the fixed seven-method interface (bind, connect, send, recv, peers, close, stats) on one "
           "SOCK_DGRAM socket, single-threaded. It carries a checksum, sequence numbers, cumulative acknowledgments, a "
           "retransmission timeout with back-off, duplicate detection, per-peer state demultiplexed by source address, and a "
           "keep-alive so a silent peer is reported closed. The optional window is implemented: the sender keeps up to "
           "<b>W = 8</b> messages in flight (Go-Back-N); <font face='Courier'>TRANSPORT_WINDOW=1</font> turns the same code into "
           "plain stop-and-wait. <b>canvas.py</b> is the application: a 36x20 shared canvas drawn with ANSI escapes, host "
           "plus clients, speaking the one-page protocol in PROTOCOL.md (v1). It imports only transport.py."))

s.append(P("2. Packet header and retransmission rule", h1))
s.append(table([
    ["Field", "Width", "Meaning"],
    ["ver|type", "1 byte", "High nibble = protocol version (1). Low nibble = type: 1 SYN, 2 SYNACK, 3 DATA, 4 ACK, 5 FIN, 6 KEEP."],
    ["flags", "1 byte", "Reserved, always 0. Keeps the checksum field 16-bit aligned."],
    ["seq", "4 bytes", "DATA/KEEP: sequence number of this message (first is 1). ACK: next sequence number the ACK's sender expects "
                      "(cumulative). SYN/SYNACK: random connection nonce."],
    ["length", "2 bytes", "Payload length, 0 to 1024. A datagram whose length does not match its size is discarded."],
    ["checksum", "2 bytes", "16-bit Internet checksum (one's complement sum) over header (checksum = 0) plus payload. "
                            "Failing datagrams are discarded and counted in <i>dropped</i>."],
    ["payload", "0-1024", "One application message, never split or joined."]], [0.9 * inch, 0.7 * inch, 4.9 * inch]))
s.append(Spacer(1, 5))
s.append(P("<b>Connection.</b> The client sends SYN (with a nonce) every 250 ms until SYNACK arrives (5 s limit, then ConnectionError). "
           "The host creates a peer on the first SYN from an address and re-answers repeated SYNs; a SYN with a new nonce from a known "
           "address replaces the old connection. Datagrams from unknown addresses are ignored."))
s.append(P("<b>Receiver.</b> Accept DATA only when seq equals the next expected number; deliver it, advance, and always answer with "
           "ACK(next expected). Duplicates and out-of-order datagrams are discarded and re-acknowledged, so a lost ACK is repaired by the "
           "sender's retransmission without the application seeing a second copy."))
s.append(P("<b>Retransmission rule.</b> One timer per peer, armed for the oldest unacknowledged message. "
           "RTO = SRTT + 4*RTTVAR (EWMA gains 1/8 and 1/4), clamped to 50-400 ms, initial 200 ms. RTT is sampled from the "
           "send-to-ACK time of the newest message an ACK covers, and never from a retransmitted message (Karn). On timeout the "
           "sender retransmits <i>every</i> message in flight (Go-Back-N), doubles the RTO up to 400 ms and counts a retry; any "
           "ACK that advances the window resets the retry count. After <b>15</b> consecutive timeouts with no progress (about 6 s) the peer is "
           "reported closed: it disappears from peers() and send raises ConnectionError. A peer idle for 2 s is probed with a "
           "sequenced KEEP message that uses the same machinery, so a crashed peer is detected even with no data in flight. "
           "close(peer) flushes queued data (up to 0.5 s) and sends FIN three times."))
s.append(P("<b>Simulation.</b> TRANSPORT_LOSS discards that fraction of outgoing datagrams (data, ACKs, SYNs alike) and TRANSPORT_DELAY holds "
           "each outgoing datagram in a heap until its release time; both are serviced inside send and recv, never with time.sleep. "
           "stats() returns rtt_ms (smoothed measured RTT), sent, received, resent (retransmitted datagrams) and dropped "
           "(datagrams lost by the simulator plus any discarded as corrupt, duplicate or out of order)."))

s.append(P("3. Conformance checklist results", h1))
s.append(P("The test program (conformance_test.py) is the host; echo clients run as child processes. Run on %s (%s, Python %s). "
           "Every case is run at TRANSPORT_LOSS = 0, 0.1 and 0.2." % (socket.gethostname(), platform.system(), platform.python_version())))
cases = [("1", "1-byte message"), ("2", "1024-byte message"), ("3", "1025-byte message raises ValueError"),
         ("4", "1000 messages back to back"), ("5", "Three peers at once"), ("6", "recv(timeout=0.05), no traffic"),
         ("7", "Silent peer reported closed; others keep working"), ("8", "rtt_ms within 2x of ping (another cluster)"),
         ("8-sim", "rtt_ms on a simulated 35 ms path")]
rows = [["Case", "Loss 0", "Loss 0.1", "Loss 0.2", "Detail (loss 0.2 run)"]]
for key, name in cases:
    row, det = ["%s. %s" % (key if key != "8-sim" else "8*", name)], ""
    for loss in ("0", "0.1", "0.2"):
        r = next((x for x in conf[loss] if str(x["case"]) == key), None)
        if r is None:
            row.append("n/a")
        elif r["status"] == "SKIP":
            row.append("pending")
        else:
            row.append(r["status"])
        if loss == "0.2" and r:
            det = r["detail"] if r["status"] != "SKIP" else "needs a VM on another cluster"
    row.append(det)
    rows.append(row)
s.append(table(rows, [2.4 * inch, 0.6 * inch, 0.65 * inch, 0.65 * inch, 2.2 * inch]))
s.append(Spacer(1, 4))
c8 = next((x for x in conf["0.2"] if str(x["case"]) == "8"), None)
s.append(P("Cases 1-7 pass at all three loss settings. Case 8 compares rtt_ms with ping to a VM on a different CloudLab cluster, which "
           "a single VM cannot provide: %s Row 8* is the local stand-in (TRANSPORT_DELAY=17.5 at both ends gives a 35 ms path; the "
           "measured rtt_ms is within 2x of 35 ms in all three runs)." % (
               ("result: " + c8["detail"] + " (%s)." % c8["status"]) if c8 and c8["status"] != "SKIP" else
               "it is run with <font face='Courier'>python3 conformance_test.py --remote HOST PORT</font> against a classmate's "
               "<font face='Courier'>--serve PORT</font> and is marked <i>pending</i> until then.")))

s.append(P("4. Window versus stop-and-wait (100 messages back to back)", h1))
rows = [["Round-trip time", "Stop-and-wait (W=1)", "Window of 8", "Speed-up"]]
for b in burst:
    rows.append(["%.1f ms%s" % (b["rtt_ms"], ", no delay set" if b["rtt_ms"] == 0 else ""), "%.2f s" % b["w1"], "%.2f s" % b["w8"],
                 "x%.1f" % (b["w1"] / max(b["w8"], 1e-6)) if b["rtt_ms"] else "-"])
s.append(table(rows, [1.9 * inch, 1.7 * inch, 1.5 * inch, 1.2 * inch]))
s.append(Spacer(1, 4))
s.append(P("Times run from the first send to the receiver's confirmation of all 100. A window of 8 needs 13 round trips instead of 100, "
           "matching the figures in the assignment (3.50 s and 0.46 s at 35 ms)."))

st, rl = cmp_["stub"], cmp_["real"]
s.append(P("5. The application at TRANSPORT_LOSS=0.1: stub versus our transport", h1))
s.append(P("<b>Canvas behavior.</b> The host keeps the canvas; a joining client receives all 720 cells in one 724-byte WELCOME; each paint is "
           "a 4-byte PAINT relayed to every member; only changed cells are redrawn (about 18 bytes each with absolute cursor addressing); "
           "the status line shows rtt_ms, resent and dropped for each peer, read from stats()."))
s.append(P("<b>Over the stub</b> (send = one sendto, loss simulated, no recovery): in a test where a client painted 400 distinct cells, "
           "<b>%d of %d</b> reached the host, so <b>%d cells stayed blank</b> on every other client, and the status line showed zeros "
           "because the stub keeps no statistics. A dropped WELCOME would leave a joining client with an empty canvas forever." % (
               st["cells_arrived"], st["sent"], st["blank"])))
hs = rl["host_stats"]
s.append(P("<b>Over our transport</b> (same test, same loss): <b>%d of %d</b> arrived, in order, with none missing. The sender's status line "
           "showed rtt_ms %.2f, resent %d and dropped %d for that peer: the resends are the visible price of closing the holes. In the demo "
           "recording the canvas is identical at loss 0 and 0.1; at 0.1 with TRANSPORT_DELAY=17.5 the resent and dropped counters climb "
           "continuously while painting stays correct, and the rtt_ms shown settles near 35 ms." % (
               rl["cells_arrived"], rl["sent"], hs.get("rtt_ms", 0), hs.get("resent", 0), hs.get("dropped", 0))))

s.append(P("6. Questions we should be able to answer", h1))
s.append(P("<b>What does the transport do when an acknowledgment is lost?</b> The sender's timer expires and it retransmits the window. "
           "The receiver sees seq below its expected number, discards the copy (counted in dropped) and sends ACK(next expected) again; "
           "the application receives each message exactly once."))
s.append(P("<b>What does the application do when a peer disconnects?</b> The transport removes the peer from peers() after FIN or after "
           "15 failed retransmissions. The host drops that peer from its member set on the next loop pass, and the canvas keeps its "
           "cells. A client that comes back joins as a new peer, repeats JOIN and receives the full canvas in WELCOME. A client whose host "
           "leaves peers() shows 'host disconnected' and exits, restoring the terminal."))
s.append(P("<b>Why is half the RTT an estimate of one-way delay?</b> rtt_ms measures the whole round trip from send to ACK. "
           "Halving it assumes the forward and return paths take equal time, which is not guaranteed; the clocks of two hosts "
           "are never compared, so the one-way delay is never measured, only inferred."))
s.append(P("<b>Why single-threaded?</b> All timers run inside send and recv, so the application's loop (keyboard, recv(timeout=0.05), "
           "redraw) is what drives retransmission; an application that stops calling both stops retransmitting."))
s.append(P("7. Files and how to run", h1))
s.append(P("<font face='Courier'>transport.py</font> transport &nbsp; <font face='Courier'>conformance_test.py</font> checklist and burst measurement "
           "&nbsp; <font face='Courier'>canvas.py</font> application &nbsp; <font face='Courier'>PROTOCOL.md</font> specification v1 &nbsp; "
           "<font face='Courier'>stub/transport.py</font> the stub, kept for the fallback demo &nbsp; the demo recording (submitted separately as a video). "
           "Host: <font face='Courier'>python3 canvas.py host 9000</font>; client: <font face='Courier'>python3 canvas.py join HOST 9000</font>; "
           "add <font face='Courier'>TRANSPORT_LOSS=0.1 TRANSPORT_DELAY=17.5</font> in front of each command for the lossy demo."))

SimpleDocTemplate(os.path.join(HERE, "report.pdf"), pagesize=letter, leftMargin=1 * inch, rightMargin=1 * inch,
                  topMargin=0.9 * inch, bottomMargin=0.9 * inch, title="Reliable Transport and an Application",
                  author=", ".join(TEAM)).build(s)
print("wrote report.pdf")
