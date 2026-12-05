# Shared Canvas Protocol — version 1

Application protocol spoken by `canvas.py` over the `Transport` interface (reliable, ordered, one `send` = one `recv`, max 1024 bytes). The host holds the only authoritative canvas: **36 columns × 20 rows**, one byte per cell. A client talks only to the host; clients never talk to each other.

**Colors.** `0` = blank, `1..8` = red, green, yellow, blue, magenta, cyan, white, black. All integers are unsigned bytes. Coordinates are `x` = column `0..35`, `y` = row `0..19`.

## Messages

| Type | Byte 0 | Layout (after type byte) | Direction | Size |
|---|---|---|---|---|
| JOIN | `J` | `version` | client → host | 2 |
| WELCOME | `W` | `version`, `cols`, `rows`, then `cols*rows` cell bytes (row-major) | host → client | 724 |
| PAINT | `P` | `x`, `y`, `color` | both | 4 |
| LEAVE | `L` | — | client → host | 1 |
| ERROR | `E` | `code` (1 = version mismatch, 2 = bad message/field, 3 = not joined) | host → client | 2 |

## What the receiver does

**Host**
- `JOIN` with the right version: add the peer to the member set and reply `WELCOME` with the whole current canvas. Wrong version: reply `ERROR 1`, then close the peer. Wrong length: `ERROR 2`.
- **Second `JOIN` from a peer already a member:** treated as a request for the canvas; the host re-sends `WELCOME` (idempotent, no duplicate member).
- `PAINT` from a member: validate `x < 36`, `y < 20`, `color <= 8`, length 4. If valid, store it and relay the same `PAINT` to **every** member, the sender included (the echo lets the sender converge to the host's order when two clients paint one cell). If out of range or wrong length: reply `ERROR 2`, change nothing, relay nothing.
- Any message other than `JOIN` from a peer that has not joined: reply `ERROR 3`, ignore it.
- `LEAVE`: remove the member and close the peer.
- **Message after a peer has left:** the transport no longer delivers it (the peer is closed); if one slips through from a peer id that is not a member it is answered with `ERROR 3` or ignored, and never changes the canvas.
- A peer the transport reports closed (silent, crashed) is removed from the member set on the next loop pass. On return it joins again as a new peer and receives `WELCOME`.
- Unknown type byte: ignored.

**Client**
- Sends `JOIN` once connected. Draws nothing until `WELCOME` arrives; accepts it only if `version`, `cols`, `rows` match its own and the length is exactly 724.
- Paints a cell locally on a key press and sends `PAINT`; every `PAINT` received from the host overwrites the cell (host order wins).
- `PAINT` with out-of-range `x`, `y` or `color`, or any wrong length: ignored. `ERROR`: shown on the status line. Unknown type: ignored.
- `LEAVE` is sent on quit. If the host leaves `peers()`, the client shows "host disconnected" and exits.

## Versioning
`version` is 1. Any change to a layout above increments it; `JOIN` carries it, so mismatched halves are rejected with `ERROR 1` instead of misreading each other.
