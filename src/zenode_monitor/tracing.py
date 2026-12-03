"""Turning the hops that nodes report for one trace into something readable.

Every zenode node keeps a ring of the messages it recently handled and answers
"which of these belonged to trace X" on ``<ns>/node/<name>/trace``. No node sees
the whole path, so the replies are stitched together here. No Flet imports.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from zenode.msgs.trace import Hop

_TRACE_ID = re.compile(r"[0-9a-f]{32}")
_TRACEPARENT = re.compile(r"[0-9a-f]{2}-([0-9a-f]{32})-[0-9a-f]{16}-([0-9a-f]{2})")


def parse_trace_id(text: str) -> str | None:
    """The 32-hex trace id in ``text``: a bare id or a whole W3C traceparent."""
    text = text.strip().lower()
    if _TRACE_ID.fullmatch(text) and text.strip("0"):
        return text
    match = _TRACEPARENT.fullmatch(text)
    return match.group(1) if match and match.group(1).strip("0") else None


def is_sampled(traceparent: str) -> bool:
    """Whether nodes record hops for this trace. Unsampled traces only carry an id."""
    match = _TRACEPARENT.fullmatch(traceparent.strip().lower())
    return bool(match) and bool(int(match.group(2), 16) & 0x01)


@dataclass
class Row:
    hop: Hop
    depth: int


@dataclass
class Trace:
    """One lookup: what every reachable node knew about a trace at that moment."""

    trace_id: str
    hops: list[Hop] = field(default_factory=list)
    answered: list[str] = field(default_factory=list)
    """Nodes that replied, with or without hops."""
    error: str = ""

    @property
    def nodes(self) -> list[str]:
        """Everyone on the path, senders included, in order of appearance."""
        seen: dict[str, None] = {}
        for hop in sorted(self.hops, key=lambda h: h.ts_ns):
            for name in (hop.source, hop.node):
                if name:
                    seen.setdefault(name)
        return list(seen)

    @property
    def started_ns(self) -> int:
        return min((h.ts_ns for h in self.hops if h.ts_ns), default=0)

    @property
    def duration_ms(self) -> float:
        """From the first message being sent to the last handler returning."""
        timed = [h for h in self.hops if h.ts_ns]
        if not timed:
            return 0.0
        end = max(h.ts_ns / 1e6 + h.age_ms + h.handler_ms for h in timed)
        return max(end - self.started_ns / 1e6, 0.0)

    @property
    def slowest(self) -> Hop | None:
        """The hop with the longest handler, when there is more than one to compare."""
        if len(self.hops) < 2:
            return None
        hop = max(self.hops, key=lambda h: h.handler_ms)
        return hop if hop.handler_ms > 0 else None

    def rows(self) -> list[Row]:
        return arrange(self.hops)


def arrange(hops: list[Hop]) -> list[Row]:
    """Hops as an indented tree, in causal order.

    A hop is "``node`` handled a message that ``source`` sent at ``ts_ns``". Its
    parent is the message that ``source`` was handling when it sent this one:
    the latest earlier hop recorded by ``source``. Hops whose sender recorded
    nothing (the node that started the trace) are roots.
    """
    ordered = sorted(hops, key=lambda h: h.ts_ns)
    children: dict[int, list[int]] = {}
    roots: list[int] = []
    for i, hop in enumerate(ordered):
        parent = None
        for j in range(i - 1, -1, -1):
            if ordered[j].node == hop.source and ordered[j].ts_ns <= hop.ts_ns:
                parent = j
                break
        if parent is None:
            roots.append(i)
        else:
            children.setdefault(parent, []).append(i)

    rows: list[Row] = []
    stack = [(i, 0) for i in reversed(roots)]
    while stack:
        i, depth = stack.pop()
        rows.append(Row(ordered[i], depth))
        stack.extend((c, depth + 1) for c in reversed(children.get(i, [])))
    return rows
