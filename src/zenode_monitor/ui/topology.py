"""Topology: how the running nodes are wired through their topics.

Nodes and topics are boxes, laid out left to right from publisher to
subscriber (see ``topology.py``). Edges are drawn on a canvas behind the boxes;
the whole picture pans and zooms.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import flet as ft
import flet.canvas as cv

from .. import topology
from ..topology import Edge, Graph, Layout, Vertex
from . import widgets as w
from .overview import Page, waiting_for_nodes
from .topics import short_key

if TYPE_CHECKING:
    from .shell import App

BOX_W = 176
NODE_H = 48
TOPIC_H = 30
WAYPOINT_H = 6
"""Room a long edge takes where it crosses a column."""
COL_GAP = 64
ROW_GAP = 14
LANE_GAP = 14
"""Spacing of the lanes under the picture that back edges run along."""
PAD = 24
ARROW = 7
OFFLINE_OPACITY = 0.45
MIN_FIT = 0.55
"""Fitting never zooms out further than this; below it the labels are unreadable."""
ALL = "__all__"
"""Focus dropdown key for "show every node"."""

Rect = tuple[float, float, float, float]


@dataclass
class Picture:
    rects: dict[str, Rect]
    """(x, y, width, height) of every vertex and waypoint."""
    lanes: dict[Edge, float]
    """The y of the lane each back edge runs along, under everything else."""
    width: float
    height: float


def place(lay: Layout, graph: Graph) -> Picture:
    """Where everything goes in pixels.

    Columns are centred on each other so a short column sits beside the middle
    of a tall one.
    """

    def height(v: str) -> float:
        if topology.is_waypoint(v):
            return WAYPOINT_H
        return NODE_H if graph.vertices[v].kind == topology.NODE else TOPIC_H

    col_h = [sum(height(v) for v in col) + ROW_GAP * (len(col) - 1) for col in lay.columns]
    total_h = max(col_h, default=0)
    rects: dict[str, Rect] = {}
    for i, col in enumerate(lay.columns):
        x = PAD + i * (BOX_W + COL_GAP)
        y = PAD + (total_h - col_h[i]) / 2
        for v in col:
            rects[v] = (x, y, BOX_W, height(v))
            y += height(v) + ROW_GAP
    lanes = {e: PAD + total_h + LANE_GAP * (i + 1) for i, e in enumerate(lay.back)}
    n = len(lay.columns)
    width = PAD * 2 + n * BOX_W + max(n - 1, 0) * COL_GAP
    return Picture(rects, lanes, width, PAD * 2 + total_h + LANE_GAP * len(lay.back))


def edge_path(pic: Picture, edge: Edge, route: list[str]) -> tuple[list[Any], list[Any]]:
    """The curve of an edge, from the right side of its source to the left side of
    its target through its waypoints, and its arrowhead."""
    src, dst = pic.rects[edge[0]], pic.rects[edge[1]]
    x, y = src[0] + src[2], src[1] + src[3] / 2
    x2, y2 = dst[0], dst[1] + dst[3] / 2
    curve: list[Any] = [cv.Path.MoveTo(x, y)]
    if edge in pic.lanes:
        # Down to its lane, back along it under everything, up into the target.
        lane, r = pic.lanes[edge], COL_GAP / 2
        curve += [
            cv.Path.CubicTo(x + r, y, x + r, lane, x, lane),
            cv.Path.LineTo(x2, lane),
            cv.Path.CubicTo(x2 - r, lane, x2 - r, y2, x2 - ARROW, y2),
        ]
    else:
        for waypoint in route:
            wx, wy, ww, wh = pic.rects[waypoint]
            curve += [_bend(x, y, wx, wy + wh / 2), cv.Path.LineTo(wx + ww, wy + wh / 2)]
            x, y = wx + ww, wy + wh / 2
        curve.append(_bend(x, y, x2 - ARROW, y2))
    head = [
        cv.Path.MoveTo(x2, y2),
        cv.Path.LineTo(x2 - ARROW, y2 - ARROW / 2),
        cv.Path.LineTo(x2 - ARROW, y2 + ARROW / 2),
        cv.Path.Close(),
    ]
    return curve, head


def _bend(x1: float, y1: float, x2: float, y2: float) -> Any:
    """An S-curve that leaves and arrives horizontally."""
    b = (x2 - x1) / 2
    return cv.Path.CubicTo(x1 + b, y1, x2 - b, y2, x2, y2)


class TopologyPage(Page):
    def __init__(self, app: App) -> None:
        super().__init__(app)
        self.focus: str | None = None
        self.graph: Graph | None = None
        self.dots: dict[str, ft.Container] = {}
        self.edges: dict[Edge, tuple[cv.Path, cv.Path]] = {}
        self._status_shown: dict[str, str] = {}
        self._viewport: tuple[float, float] | None = None
        self._fit_pending = True
        self._moved = False
        """The user panned or zoomed since the last fit; resizing then leaves the view alone."""

        self.focus_dd = ft.Dropdown(
            label="Focus",
            dense=True,
            text_size=13,
            width=240,
            value=ALL,
            options=[ft.DropdownOption(key=ALL, text="All nodes")],
            on_select=self._on_focus,
        )
        self.system = ft.Switch(label="System topics", value=False, on_change=self._on_system)
        self.summary = w.muted("")
        self.canvas = cv.Canvas([])
        self.picture = ft.Stack([self.canvas], left=0, top=0)
        # The picture sits inside a stage at least as big as the view, so fitting
        # can centre it without depending on how the viewer pans.
        self.stage = ft.Stack([self.picture])
        self.viewer = ft.InteractiveViewer(
            content=self.stage,
            constrained=False,
            min_scale=0.2,
            max_scale=2.5,
            boundary_margin=ft.Margin.all(600),
            on_interaction_start=self._on_interaction,
            expand=True,
        )
        self.empty = ft.Container(expand=True, visible=False)
        legend = ft.Row(
            [
                ft.Container(width=22, height=0, border=ft.Border.only(top=ft.BorderSide(2, w.AMBER))),
                w.muted("nobody publishes it", size=11),
            ],
            spacing=6,
            tight=True,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            tooltip="A topic in amber is subscribed to, but no running node publishes a matching key.",
        )
        self.body = ft.Column(
            [
                ft.Row(
                    [
                        self.focus_dd,
                        self.system,
                        self.summary,
                        ft.Container(expand=True),
                        legend,
                        ft.IconButton(ft.Icons.ZOOM_OUT, tooltip="Zoom out", on_click=self._zoom_out),
                        ft.IconButton(ft.Icons.ZOOM_IN, tooltip="Zoom in", on_click=self._zoom_in),
                        ft.IconButton(ft.Icons.FIT_SCREEN_OUTLINED, tooltip="Fit to view", on_click=self._fit),
                    ],
                    spacing=12,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Container(
                    ft.Stack([self.viewer, self.empty], expand=True),
                    expand=True,
                    border=ft.Border.all(1, w.LINE),
                    border_radius=12,
                    clip_behavior=ft.ClipBehavior.HARD_EDGE,
                    on_size_change=self._on_resize,
                    size_change_interval=100,
                ),
            ],
            spacing=12,
            expand=True,
        )
        self.root = ft.Container(expand=True)

    def reset(self) -> None:
        self.focus = None
        self.graph = None
        self._fit_pending = True
        self.focus_dd.value = ALL
        self.focus_dd.options = [ft.DropdownOption(key=ALL, text="All nodes")]

    def select(self, focus: str | None) -> None:
        """Show only ``focus`` and its direct neighbours, or every node for ``None``."""
        self.focus = focus
        self.focus_dd.value = focus or ALL
        self.graph = None
        self._fit_pending = True

    # -- controls ----------------------------------------------------------------

    def _on_focus(self, e: Any = None) -> None:
        self.select(None if self.focus_dd.value in (None, ALL) else self.focus_dd.value)
        self._redraw()

    def _on_system(self, e: Any = None) -> None:
        self.graph = None
        self._fit_pending = True
        self._redraw()

    def _redraw(self) -> None:
        self.refresh(None)
        self.root.update()

    def _on_interaction(self, e: Any = None) -> None:
        self._moved = True

    async def _zoom_in(self, e: Any = None) -> None:
        self._moved = True
        await self.viewer.zoom(1.25)

    async def _zoom_out(self, e: Any = None) -> None:
        self._moved = True
        await self.viewer.zoom(0.8)

    def _on_resize(self, e: Any) -> None:
        self._viewport = (e.width, e.height)
        if not self._moved:
            self.app.page.run_task(self._fit)

    async def _fit(self, e: Any = None) -> None:
        """Show the whole picture, or as much as fits at a readable size."""
        pw, ph = self.picture.width, self.picture.height
        if self._viewport is None or not pw or not ph:
            return
        self._moved = False
        vw, vh = self._viewport
        scale = max(min(vw / pw, vh / ph, 1.0), MIN_FIT)
        self.stage.width, self.stage.height = max(pw, vw / scale), max(ph, vh / scale)
        self.picture.left = (self.stage.width - pw) / 2
        self.picture.top = (self.stage.height - ph) / 2
        self.stage.update()
        await self.viewer.reset()
        if scale < 1.0:
            await self.viewer.zoom(scale)  # keeps the top-left corner in place

    # -- refresh -----------------------------------------------------------------

    def refresh(self, dirty: set[str] | None) -> list[ft.Control] | None:
        # Heartbeats mark "nodes" dirty every couple of seconds; the wiring only
        # changes with "topics" (a node came, went or re-described itself).
        if dirty is not None and not dirty & {"topics", "status"}:
            return []
        store = self.store
        if not store.nodes:
            self.root.content = waiting_for_nodes(self.app)
            return None
        whole = dirty is None or self.root.content is not self.body
        self.root.content = self.body

        if dirty is None or "topics" in dirty:
            self._refresh_focus_options()
            graph = topology.build_graph(store, bool(self.system.value), self.focus)
            if self.focus is not None and not graph.vertices:
                self.select(None)  # a node this store has never seen
                graph = topology.build_graph(store, bool(self.system.value))
            if graph != self.graph:
                self._build(graph)
                whole = True
                # Fit when the user changed what is shown, not when a node joins and
                # would undo where they had panned to.
                if self._fit_pending and self._viewport is not None:
                    self.app.page.run_task(self._fit)
                self._fit_pending = False
        changed = self._refresh_status()
        if whole:
            return None
        return changed

    def _refresh_focus_options(self) -> None:
        names = sorted(self.store.nodes)
        self.focus_dd.options = [ft.DropdownOption(key=ALL, text="All nodes")] + [
            ft.DropdownOption(key=n, text=n) for n in names
        ]

    def _refresh_status(self) -> list[ft.Control]:
        changed = []
        for name, dot in self.dots.items():
            node = self.store.nodes.get(name)
            status = node.status if node else "offline"
            if self._status_shown.get(name) != status:
                self._status_shown[name] = status
                dot.bgcolor = w.STATUS_COLOR[status]
                dot.tooltip = w.STATUS_LABEL[status]
                changed.append(dot)
        return changed

    # -- drawing -----------------------------------------------------------------

    def _build(self, graph: Graph) -> None:
        self.graph = graph
        self.dots.clear()
        self._status_shown.clear()
        nodes = [v for v in graph.vertices.values() if v.kind == topology.NODE]
        offline = sum(1 for v in nodes if not v.alive)
        topics = len(graph.vertices) - len(nodes)
        self.summary.value = (
            f"{len(nodes)} node{'s' if len(nodes) != 1 else ''}"
            + (f" ({offline} offline)" if offline else "")
            + f" · {topics} topic{'s' if topics != 1 else ''}"
        )

        if not graph.vertices:
            self.empty.content = w.empty_state(ft.Icons.HUB_OUTLINED, "Nothing to show")
            self.empty.visible, self.viewer.visible = True, False
            return
        self.empty.visible, self.viewer.visible = False, True

        lay = topology.layout(graph)
        pic = place(lay, graph)
        self.edges = {}
        shapes: list[cv.Shape] = []
        for edge in graph.edges:
            curve, head = edge_path(pic, edge, lay.routes.get(edge, []))
            style = _edge_style(graph, edge)
            pair = (cv.Path(curve, paint=_edge_paint(style)), cv.Path(head, paint=_head_paint(style)))
            self.edges[edge] = pair
            shapes += pair
        self.canvas.shapes = shapes
        self.canvas.width, self.canvas.height = pic.width, pic.height

        boxes: list[ft.Control] = []
        for vid, v in graph.vertices.items():
            x, y, bw, bh = pic.rects[vid]
            box = self._node_box(v) if v.kind == topology.NODE else self._topic_box(v)
            box.left, box.top, box.width, box.height = x, y, bw, bh
            boxes.append(box)
        self.picture.controls = [self.canvas, *boxes]
        self.picture.width, self.picture.height = pic.width, pic.height
        self.picture.left = self.picture.top = 0
        self.stage.width, self.stage.height = pic.width, pic.height

    def _node_box(self, v: Vertex) -> ft.Container:
        dot = self.dots[v.name] = w.dot()
        if not v.alive:
            detail = "offline"
        elif v.services:
            detail = f"serves {len(v.services)} service{'s' if len(v.services) != 1 else ''}"
        else:
            detail = "node"
        title = f"Open node {v.name}" + ("" if v.alive else " (offline; wired as it last announced)")
        tooltip = "\n".join([title, *(f"  {short_key(s, self.store.namespace)}" for s in v.services)])
        return ft.Container(
            content=ft.Row(
                [
                    dot,
                    ft.Column(
                        [
                            w.mono(v.name, size=13, weight=ft.FontWeight.W_600, no_wrap=True, overflow=ft.TextOverflow.ELLIPSIS),
                            w.muted(detail, size=11, no_wrap=True),
                        ],
                        spacing=1,
                        expand=True,
                    ),
                ],
                spacing=10,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            padding=ft.Padding.symmetric(horizontal=12),
            bgcolor=w.PANEL,
            border=ft.Border.all(1, w.LINE),
            border_radius=10,
            opacity=1.0 if v.alive else OFFLINE_OPACITY,
            tooltip=tooltip,
            ink=True,
            on_click=lambda e, name=v.name: self.app.open_node(name),
            on_hover=lambda e, vid=v.id: self._highlight(vid, _hovered(e)),
        )

    def _topic_box(self, v: Vertex) -> ft.Container:
        entry = self.store.topics.get(v.name)
        schema = entry.schema_name if entry else ""
        color = w.AMBER if not v.matched else None
        tooltip = v.name + (f"\n{schema}" if schema else "")
        if not v.matched:
            tooltip += "\nNo running node publishes a matching key."
        if not v.alive:
            tooltip += "\nOnly offline nodes use this topic."
        return ft.Container(
            content=w.mono(
                short_key(v.name, self.store.namespace),
                size=12,
                color=color,
                no_wrap=True,
                overflow=ft.TextOverflow.ELLIPSIS,
            ),
            alignment=ft.Alignment.CENTER_LEFT,
            padding=ft.Padding.symmetric(horizontal=12),
            bgcolor=ft.Colors.SURFACE_CONTAINER_HIGH,
            border=ft.Border.all(1, color or w.LINE),
            border_radius=TOPIC_H / 2,
            opacity=1.0 if v.alive else OFFLINE_OPACITY,
            tooltip=tooltip,
            ink=True,
            on_click=lambda e, key=v.name: self.app.open_topic(key),
            on_hover=lambda e, vid=v.id: self._highlight(vid, _hovered(e)),
        )

    def _highlight(self, vid: str, on: bool) -> None:
        """Pick out the edges of the box under the mouse."""
        if self.graph is None:
            return
        for (s, t), (curve, head) in self.edges.items():
            if vid not in (s, t):
                continue
            style = _edge_style(self.graph, (s, t))
            curve.paint = _edge_paint(style, on)
            head.paint = _head_paint(style, on)
        self.canvas.update()


def _hovered(e: Any) -> bool:
    return e.data in (True, "true")


NORMAL, UNMATCHED, OFFLINE = "normal", "unmatched", "offline"


def _edge_style(graph: Graph, edge: Edge) -> str:
    src, dst = graph.vertices[edge[0]], graph.vertices[edge[1]]
    if not (src.alive and dst.alive):
        return OFFLINE
    return NORMAL if src.matched else UNMATCHED


_EDGE_COLOR = {NORMAL: ft.Colors.OUTLINE, UNMATCHED: w.AMBER, OFFLINE: w.LINE}
_EDGE_DASH = {NORMAL: None, UNMATCHED: [5, 4], OFFLINE: [2, 4]}


def _edge_paint(style: str, highlight: bool = False) -> ft.Paint:
    return ft.Paint(
        color=ft.Colors.PRIMARY if highlight else _EDGE_COLOR[style],
        stroke_width=2.4 if highlight else 1.4,
        style=ft.PaintingStyle.STROKE,
        stroke_cap=ft.StrokeCap.ROUND,
        stroke_dash_pattern=_EDGE_DASH[style],
    )


def _head_paint(style: str, highlight: bool = False) -> ft.Paint:
    return ft.Paint(color=ft.Colors.PRIMARY if highlight else _EDGE_COLOR[style], style=ft.PaintingStyle.FILL)
