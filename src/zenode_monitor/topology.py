"""How the observed system is wired, as a graph, and a left-to-right layout for it.

Nodes and topics are both vertices: a publisher points at its topic and a topic
at its subscribers, so fan-out, fan-in and topics nobody publishes stay visible.
Built from the store's topic index; no Flet imports.
"""

from __future__ import annotations

import heapq
from collections import defaultdict
from dataclasses import dataclass, field

from .state import Store, index_topics, intersects

NODE, TOPIC = "node", "topic"
SWEEPS = 8
"""Ordering passes over the columns, alternating left-to-right and back."""

Edge = tuple[str, str]


def node_id(name: str) -> str:
    return f"{NODE}:{name}"


def topic_id(key: str) -> str:
    return f"{TOPIC}:{key}"


@dataclass(frozen=True)
class Vertex:
    id: str
    kind: str
    name: str
    """Node name or topic key."""
    alive: bool = True
    """False for a node that went offline, and for a topic only offline nodes use."""
    matched: bool = True
    """Topics only: False when no running node publishes a matching key."""
    services: tuple[str, ...] = ()
    """Nodes only: keys of the services it serves, system services left out."""


@dataclass
class Graph:
    vertices: dict[str, Vertex] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)
    """(source, target) pairs, sorted and without duplicates."""


def build_graph(store: Store, include_system: bool = False, focus: str | None = None) -> Graph:
    """The wiring of every node seen since connecting.

    Running nodes are wired by the store's topic index. Nodes that went offline
    keep the topics they last announced, with ``alive=False``, so their place in
    the system stays visible.

    ``focus`` names a node: only it, the topics it touches and the nodes on the
    other end of those topics are kept. An unknown node gives an empty graph.
    """
    every = index_topics(store.nodes.values())
    topics = [t for t in every.values() if include_system or not t.system]
    concrete = [t for t in topics if not t.wildcard]
    # Every concrete key already lists the wildcard subscribers it matches, so a
    # wildcard is only worth a vertex of its own when it matched nothing.
    topics = [t for t in topics if not t.wildcard or not any(intersects(t.key, c.key) for c in concrete)]

    vertices: dict[str, Vertex] = {}
    for node in store.nodes.values():
        serves = node.info.serves if node.info is not None else []
        services = tuple(sorted(s.key for s in serves if not store.is_system_service(s.key)))
        nid = node_id(node.name)
        vertices[nid] = Vertex(nid, NODE, node.name, alive=node.alive, services=services)
    edges: set[Edge] = set()
    for t in topics:
        tid = topic_id(t.key)
        running = store.topics.get(t.key)
        vertices[tid] = Vertex(
            tid, TOPIC, t.key, alive=running is not None, matched=running is None or running.matched
        )
        edges.update((node_id(n), tid) for n in t.publishers)
        edges.update((tid, node_id(n)) for n in t.subscribers)

    if focus is not None:
        fid = node_id(focus)
        if fid not in vertices:
            return Graph()
        near = {t for s, t in edges if s == fid} | {s for s, t in edges if t == fid}
        edges = {(s, t) for s, t in edges if s in near or t in near}
        keep = {fid} | {v for e in edges for v in e}
        vertices = {k: v for k, v in vertices.items() if k in keep}

    return Graph(dict(sorted(vertices.items())), sorted(edges))


WAYPOINT = "via"


def is_waypoint(vid: str) -> bool:
    return vid.startswith(f"{WAYPOINT}:")


@dataclass
class Layout:
    columns: list[list[str]] = field(default_factory=list)
    """Ids per column, left to right, each ordered top to bottom. Besides the
    graph's vertices they hold waypoints: where a long edge crosses a column."""
    routes: dict[Edge, list[str]] = field(default_factory=dict)
    """The waypoints of each edge that points right, in order; empty for an edge
    to the next column."""
    back: list[Edge] = field(default_factory=list)
    """Edges that close a cycle and point to an earlier (or the same) column."""


def layout(graph: Graph) -> Layout:
    """Where every vertex goes, and the lanes long edges take between them.

    Every edge points to a later column, except one per cycle (a control loop, or
    a node that subscribes to what its own subscribers publish), which points back.
    """
    ids = list(graph.vertices)
    if not ids:
        return Layout()
    column = _columns(ids, graph.edges)
    out = Layout([[] for _ in range(max(column.values()) + 1)])
    for v in ids:
        out.columns[column[v]].append(v)
    # A waypoint in each skipped column gets a row of its own like any vertex, so
    # the edge runs through a gap instead of behind the boxes in between.
    links: list[Edge] = []
    for s, t in graph.edges:
        if column[t] <= column[s]:
            out.back.append((s, t))
            continue
        via = [f"{WAYPOINT}:{s}>{t}:{c}" for c in range(column[s] + 1, column[t])]
        for c, w in zip(range(column[s] + 1, column[t]), via):
            out.columns[c].append(w)
        out.routes[(s, t)] = via
        path = [s, *via, t]
        links += zip(path, path[1:])
    _order(out.columns, links)
    return out


def _columns(ids: list[str], edges: list[Edge]) -> dict[str, int]:
    """A column for every vertex: one past its rightmost input, cycles broken greedily.

    Vertices are placed once all their inputs are. When only cycles are left, the
    vertex whose placed inputs sit furthest left goes next, and its edges from
    the cycle turn into back edges. In a control loop (sensors -> localization ->
    planner -> driver -> odometry -> localization) that is the vertex fed from
    outside the loop earliest, so the feedback edge is the one pointing back.

    Afterwards topics and sources move right to sit just before their first
    reader, and empty columns are dropped.
    """
    succ: dict[str, list[str]] = defaultdict(list)
    pred: dict[str, list[str]] = defaultdict(list)
    for s, t in edges:
        succ[s].append(t)
        pred[t].append(s)
    waiting = {v: len(pred[v]) for v in ids}
    ready = [v for v in ids if not waiting[v]]
    heapq.heapify(ready)
    unplaced = set(ids)
    column: dict[str, int] = {}
    order: dict[str, int] = {}

    def stuck_key(v: str) -> tuple[bool, int, str]:
        placed = [column[p] for p in pred[v] if p in column]
        return (not placed, max(placed, default=0), v)

    while unplaced:
        v = heapq.heappop(ready) if ready else min(unplaced, key=stuck_key)
        column[v] = max((column[p] + 1 for p in pred[v] if p in column), default=0)
        order[v] = len(order)
        unplaced.discard(v)
        for w in succ[v]:
            if w in unplaced:
                waiting[w] -= 1
                if not waiting[w]:
                    heapq.heappush(ready, w)

    forward_succ: dict[str, list[str]] = defaultdict(list)
    has_pred: set[str] = set()
    for s, t in edges:
        if order[s] < order[t]:
            forward_succ[s].append(t)
            has_pred.add(t)
    for v in sorted(ids, key=order.__getitem__, reverse=True):
        if forward_succ[v] and (v.startswith(f"{TOPIC}:") or v not in has_pred):
            column[v] = min(column[s] for s in forward_succ[v]) - 1
    used = {c: i for i, c in enumerate(sorted(set(column.values())))}
    return {v: used[c] for v, c in column.items()}


def _order(columns: list[list[str]], edges: list[Edge]) -> None:
    """Reorder each column, in place, by the mean position of its neighbours to
    cut edge crossings. Ties keep the current order, so the result is stable."""
    neighbours: dict[str, list[str]] = defaultdict(list)
    for s, t in edges:
        neighbours[s].append(t)
        neighbours[t].append(s)
    column = {v: i for i, col in enumerate(columns) for v in col}
    pos: dict[str, float] = {}

    def place(col: list[str]) -> None:
        # Centred, so columns of different heights line up around the middle.
        for i, v in enumerate(col):
            pos[v] = i - (len(col) - 1) / 2

    for col in columns:
        place(col)
    for sweep in range(SWEEPS):
        forward = sweep % 2 == 0
        indices = range(1, len(columns)) if forward else range(len(columns) - 2, -1, -1)
        for i in indices:

            def key(v: str, i: int = i) -> tuple[float, float]:
                side = [n for n in neighbours[v] if (column[n] < i if forward else column[n] > i)]
                return (sum(pos[n] for n in side) / len(side) if side else pos[v], pos[v])

            columns[i].sort(key=key)
            place(columns[i])
