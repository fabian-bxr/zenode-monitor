"""Traces: the path one message took through the system, hop by hop.

Built on the hop rings every node serves, so it works without a collector. It
answers "where did this go and what was slow" for a trace id you already have;
searching and span detail belong to a tracing backend.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import flet as ft

from .. import tracing
from . import widgets as w
from .overview import Page

if TYPE_CHECKING:
    from .shell import App

MAX_HISTORY = 30
MAX_LOGS = 50
INDENT = 22
BAR_WIDTH = 140
NO_HOPS = (
    "Nodes only keep their most recent hops (trace_ring, 4096 by default), record only sampled traces "
    "(trace_ratio), and forget everything when they stop."
)


def _ms(value: float) -> str:
    """Milliseconds, with enough digits that a fast hop does not read as zero."""
    return f"{value:.2f} ms" if value < 10 else f"{value:.1f} ms"


class TracesPage(Page):
    def __init__(self, app: App) -> None:
        super().__init__(app)
        self.selected: str | None = None
        self.traces: dict[str, tracing.Trace] = {}  # most recent lookup first
        self.loading: set[str] = set()
        self.unsampled: set[str] = set()
        self.rows: dict[str, w.ListRow] = {}
        self._logs_shown: tuple = ()

        self.field = ft.TextField(
            hint_text="Trace id (32 hex characters) or a whole traceparent",
            prefix_icon=ft.Icons.SEARCH,
            dense=True,
            text_size=13,
            text_style=ft.TextStyle(font_family=w.MONO, font_family_fallback=w.MONO_FALLBACK),
            border_radius=8,
            content_padding=ft.Padding.symmetric(horizontal=10, vertical=8),
            on_submit=self._on_submit,
            on_change=self._on_change,
            expand=True,
        )
        self.list = ft.ListView([], spacing=2, expand=True)
        self.list_empty = ft.Container(
            w.muted("Traces you look up are kept here until you disconnect.", size=12),
            padding=ft.Padding.symmetric(horizontal=12, vertical=8),
        )
        self.logs_col = ft.Column([], spacing=4)
        self.detail = ft.Container(expand=True)
        self.root = ft.Column(
            [
                ft.Row(
                    [self.field, ft.FilledButton("Look up", icon=ft.Icons.ACCOUNT_TREE_OUTLINED, on_click=self._on_submit)],
                    spacing=10,
                    vertical_alignment=ft.CrossAxisAlignment.START,
                ),
                ft.Row(
                    [
                        ft.Container(ft.Column([self.list_empty, self.list], spacing=0), width=280),
                        ft.VerticalDivider(width=1),
                        ft.Container(self.detail, expand=True, padding=ft.Padding.only(left=16)),
                    ],
                    expand=True,
                    spacing=8,
                ),
            ],
            spacing=12,
            expand=True,
        )

    def reset(self) -> None:
        self.selected = None
        self.traces.clear()
        self.loading.clear()
        self.unsampled.clear()
        self.rows.clear()
        self.list.controls = []
        self.field.value = ""
        self.field.error = None

    # -- lookups -----------------------------------------------------------------

    def select(self, trace_id: str, sampled: bool = True) -> None:
        """Show ``trace_id``, asking the nodes for it."""
        if not sampled:
            self.unsampled.add(trace_id)
        self.selected = trace_id
        self._lookup(trace_id)

    def _on_change(self, e: Any = None) -> None:
        if self.field.error:
            self.field.error = None
            self.field.update()

    def _on_submit(self, e: Any = None) -> None:
        trace_id = tracing.parse_trace_id(self.field.value or "")
        if trace_id is None:
            self.field.error = "Not a trace id. Expected 32 hex characters, as shown on a message or a log record."
            self.field.update()
            return
        self.field.value = ""
        self.select(trace_id)
        self.refresh(None)
        self.root.update()

    def _on_pick(self, trace_id: str) -> None:
        self.selected = trace_id
        self.refresh(None)
        self.root.update()

    def _lookup(self, trace_id: str) -> None:
        if trace_id in self.loading:
            return
        self.loading.add(trace_id)
        self.traces = {trace_id: self.traces.get(trace_id) or tracing.Trace(trace_id), **self.traces}
        for old in list(self.traces)[MAX_HISTORY:]:
            del self.traces[old]

        async def run() -> None:
            try:
                result = await self.app.bus.trace(trace_id)
            finally:
                self.loading.discard(trace_id)
            if trace_id in self.traces:  # still wanted: not disconnected meanwhile
                self.traces[trace_id] = result
                if self.app.current is self:
                    self.refresh(None)
                    self.root.update()

        self.app.page.run_task(run)

    # -- refresh -----------------------------------------------------------------

    def refresh(self, dirty: set[str] | None) -> list[ft.Control] | None:
        if dirty is None:
            self._refresh_list()
            self._build_detail()
            return None
        if "logs" in dirty and self.selected and self._refresh_logs():
            return [self.logs_col]
        return []

    def _refresh_list(self) -> None:
        self.rows = {t: self.rows.get(t) or w.ListRow(t, self._on_pick) for t in self.traces}
        self.list.controls = [r.root for r in self.rows.values()]
        self.list_empty.visible = not self.traces
        for trace_id, row in self.rows.items():
            trace = self.traces[trace_id]
            row.title.value = trace_id
            if trace_id in self.loading and not trace.hops:
                row.subtitle.value = "Asking nodes…"
            elif trace.hops:
                n = len(trace.hops)
                row.subtitle.value = f"{n} hop{'s' if n != 1 else ''} · {_ms(trace.duration_ms)} · {w.clock(trace.started_ns, millis=False)}"
            else:
                row.subtitle.value = "No hops found"
            row.select(trace_id == self.selected)

    def _build_detail(self) -> None:
        trace = self.traces.get(self.selected or "")
        if trace is None:
            self.detail.content = w.empty_state(
                ft.Icons.ACCOUNT_TREE_OUTLINED,
                "Follow one message through the system",
                "Click the trace id on a topic message or a log record, or paste one above. "
                "A trace exists where a topic is declared with trace=True.",
            )
            return
        loading = trace.trace_id in self.loading
        self._logs_shown = ()
        self._refresh_logs()

        header = ft.Row(
            [
                w.mono(trace.trace_id, size=18, weight=ft.FontWeight.W_600, selectable=True),
                ft.IconButton(ft.Icons.COPY, icon_size=16, tooltip="Copy trace id", on_click=lambda e: self.app.copy(trace.trace_id)),
                ft.Container(expand=True),
                ft.ProgressRing(width=16, height=16, stroke_width=2, visible=loading),
                ft.OutlinedButton(
                    "Refresh",
                    icon=ft.Icons.REFRESH,
                    disabled=loading,
                    tooltip="Ask the nodes again, for hops recorded since",
                    on_click=lambda e: self._again(trace.trace_id),
                ),
            ],
            spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        blocks: list[ft.Control] = [header]
        if trace.hops:
            facts = [
                ("Started", w.clock(trace.started_ns) if trace.started_ns else "–"),
                ("Duration", _ms(trace.duration_ms)),
                ("Hops", str(len(trace.hops))),
                ("Path", " → ".join(trace.nodes)),
            ]
            blocks.append(
                ft.Row(
                    [ft.Column([w.muted(k, size=11), ft.Text(v, size=14, selectable=True)], spacing=0) for k, v in facts],
                    spacing=28,
                    wrap=True,
                    run_spacing=8,
                )
            )
            blocks += [w.section("Hops", w.muted(str(len(trace.hops)))), self._hops(trace)]
        elif loading:
            blocks.append(w.muted("Asking every node for its hops of this trace…", size=13))
        else:
            blocks.append(w.panel(self._why_empty(trace), padding=12))
        blocks += [w.section("Log records in this trace"), self.logs_col, ft.Container(height=8)]
        self.detail.content = ft.Column(blocks, spacing=14, scroll=ft.ScrollMode.AUTO, expand=True)

    def _again(self, trace_id: str) -> None:
        self._lookup(trace_id)
        self.refresh(None)
        self.root.update()

    def _why_empty(self, trace: tracing.Trace) -> ft.Control:
        if trace.error:
            icon, color, text = ft.Icons.ERROR_OUTLINE, w.RED, f"The lookup failed: {trace.error}"
        elif not trace.answered:
            icon, color = ft.Icons.INFO_OUTLINE, w.MUTED
            text = "No node answered. Either none is running in this namespace, or the nodes run with trace_ring = 0."
        elif trace.trace_id in self.unsampled:
            icon, color = ft.Icons.INFO_OUTLINE, w.MUTED
            text = (
                "This trace was not sampled, so no node recorded its hops. The id still marks every log record "
                "it caused. Raise trace_ratio on the topic that starts the trace to record more of them."
            )
        else:
            icon, color = ft.Icons.INFO_OUTLINE, w.MUTED
            n = len(trace.answered)
            text = f"{n} node{'s' if n != 1 else ''} answered, none has a hop of this trace. {NO_HOPS}"
        return ft.Row([ft.Icon(icon, color=color, size=18), w.muted(text, size=13, expand=True)], spacing=10)

    # -- hops --------------------------------------------------------------------

    def _hops(self, trace: tracing.Trace) -> ft.Control:
        slowest = trace.slowest
        longest = max((h.handler_ms for h in trace.hops), default=0.0) or 1.0
        head = ft.Row(
            [
                w.muted("Sender → handler", expand=3),
                w.muted("Topic or service", expand=3),
                w.muted("Seq", width=60, text_align=ft.TextAlign.RIGHT),
                w.muted("In flight", width=80, text_align=ft.TextAlign.RIGHT, tooltip="Time between sending and the handler starting"),
                w.muted("Handler", width=80, text_align=ft.TextAlign.RIGHT, tooltip="Time the handler ran"),
                ft.Container(width=BAR_WIDTH),
            ],
            spacing=12,
        )
        rows: list[ft.Control] = [ft.Container(head, padding=ft.Padding.symmetric(horizontal=10)), ft.Divider(height=1)]
        for row in trace.rows():
            hop, slow = row.hop, row.hop is slowest
            color = w.AMBER if slow else None
            path = ft.Row(
                [
                    ft.Container(width=row.depth * INDENT),
                    ft.Icon(ft.Icons.SUBDIRECTORY_ARROW_RIGHT, size=14, color=w.MUTED, visible=row.depth > 0),
                    self._node(hop.source),
                    ft.Icon(ft.Icons.ARROW_RIGHT_ALT, size=16, color=w.MUTED),
                    self._node(hop.node),
                ],
                spacing=4,
                tight=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
            known = hop.key in self.store.topics
            key = w.mono(hop.key, no_wrap=True, overflow=ft.TextOverflow.ELLIPSIS, color=ft.Colors.PRIMARY if known else None, tooltip=hop.key)
            rows.append(
                ft.Container(
                    ft.Row(
                        [
                            ft.Container(path, expand=3, clip_behavior=ft.ClipBehavior.HARD_EDGE),
                            ft.Container(
                                key,
                                expand=3,
                                on_click=(lambda e, k=hop.key: self.app.open_topic(k)) if known else None,
                            ),
                            w.mono(str(hop.seq), width=60, text_align=ft.TextAlign.RIGHT),
                            w.mono(_ms(hop.age_ms), width=80, text_align=ft.TextAlign.RIGHT),
                            w.mono(_ms(hop.handler_ms), width=80, text_align=ft.TextAlign.RIGHT, color=color, weight=ft.FontWeight.W_600 if slow else None),
                            ft.Container(
                                ft.Container(
                                    width=max(BAR_WIDTH * hop.handler_ms / longest, 2),
                                    height=6,
                                    border_radius=3,
                                    bgcolor=color or ft.Colors.PRIMARY,
                                ),
                                width=BAR_WIDTH,
                                alignment=ft.Alignment.CENTER_LEFT,
                                tooltip="Slowest handler in this trace" if slow else None,
                            ),
                        ],
                        spacing=12,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                    border_radius=8,
                    bgcolor=w.alpha(w.AMBER, 0.10) if slow else None,
                )
            )
        return w.panel(ft.Column(rows, spacing=2), padding=8)

    def _node(self, name: str) -> ft.Control:
        if name not in self.store.nodes:
            return w.mono(name or "unknown", color=w.MUTED if not name else None)
        return ft.Container(
            w.mono(name, color=ft.Colors.PRIMARY),
            on_click=lambda e: self.app.open_node(name),
            tooltip=f"Open node {name}",
        )

    # -- logs --------------------------------------------------------------------

    def _refresh_logs(self) -> bool:
        """Returns whether the shown records changed."""
        records = [r for r in self.store.logs if r.trace == self.selected][-MAX_LOGS:]
        shown = (self.selected, len(records), records[-1].ts_ns if records else 0)
        if shown == self._logs_shown and self.logs_col.controls:
            return False
        self._logs_shown = shown
        if not records:
            self.logs_col.controls = [
                w.muted("No log record carries this trace id. Nodes publish WARNING and above by default, and only records emitted after the monitor connected arrive here.", size=13)
            ]
            return True
        self.logs_col.controls = [
            ft.Container(
                ft.Row(
                    [
                        w.mono(w.clock(r.ts_ns), color=w.MUTED),
                        w.mono(f"{r.level:<8}", color=w.LEVEL_COLOR.get(r.level, w.MUTED)),
                        w.mono(r.node, width=110, no_wrap=True, overflow=ft.TextOverflow.ELLIPSIS),
                        w.mono(r.message, expand=True),
                    ],
                    spacing=12,
                    vertical_alignment=ft.CrossAxisAlignment.START,
                ),
                padding=ft.Padding.symmetric(horizontal=4, vertical=2),
                border_radius=4,
                ink=True,
                on_click=lambda e, r=r: self.app.open_log(r),
            )
            for r in records
        ]
        return True
