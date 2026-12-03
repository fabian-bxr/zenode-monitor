from zenode.msgs.trace import Hop

from zenode_monitor.tracing import Trace, arrange, is_sampled, parse_trace_id

ID = "4bf92f3577b34da6a3ce929d0e0e4736"


def test_parse_trace_id():
    assert parse_trace_id(f"  {ID.upper()} ") == ID
    assert parse_trace_id(f"00-{ID}-00f067aa0ba902b7-01") == ID
    assert parse_trace_id("0" * 32) is None
    assert parse_trace_id("nope") is None
    assert is_sampled(f"00-{ID}-00f067aa0ba902b7-01")
    assert not is_sampled(f"00-{ID}-00f067aa0ba902b7-00")
    assert not is_sampled(ID)


def hop(node, source, ts, handler=1.0, age=0.5):
    return Hop(node=node, key=f"k/{node}", source=source, ts_ns=ts, handler_ms=handler, age_ms=age)


def test_arrange_builds_a_tree_with_fan_out():
    hops = [
        hop("safety", "rangers", 3_000_000),
        hop("logger", "drive", 1_000_000),
        hop("rangers", "drive", 1_000_000, handler=5.0),
        hop("drive", "rangers", 4_000_000),
    ]
    rows = [(r.depth, r.hop.node) for r in arrange(hops)]
    assert rows == [(0, "logger"), (0, "rangers"), (1, "safety"), (1, "drive")]


def test_trace_summary():
    trace = Trace(ID, [hop("b", "a", 1_000_000_000, handler=2.0), hop("c", "b", 1_002_000_000, handler=4.0, age=1.0)])
    assert trace.nodes == ["a", "b", "c"]
    assert trace.started_ns == 1_000_000_000
    assert trace.duration_ms == 7.0  # 2 ms until c's message is sent, 1 ms in flight, 4 ms handled
    assert trace.slowest.node == "c"
    assert Trace(ID).duration_ms == 0.0 and Trace(ID).slowest is None
