from zenode.msgs import EntityInfo, NodeInfo, ServiceInfo

from zenode_monitor import topology
from zenode_monitor.state import Store
from zenode_monitor.topology import Graph, Vertex, build_graph, layout, node_id, topic_id


def store(**nodes: dict) -> Store:
    """``store(a={"pub": ["t"], "sub": ["u"]})``: nodes that are up, with their topics."""
    s = Store()
    for name, spec in nodes.items():
        s.on_presence(name, True)
        info = NodeInfo(
            node=name,
            publishes=[EntityInfo(key=k) for k in spec.get("pub", [])],
            subscribes=[EntityInfo(key=k) for k in spec.get("sub", [])],
            serves=[ServiceInfo(key=k) for k in spec.get("serves", [])],
        )
        s.on_info(info.model_dump_json().encode())
    return s


def N(name: str) -> str:
    return node_id(name)


def T(key: str) -> str:
    return topic_id(key)


def graph(*edges: tuple[str, str]) -> Graph:
    ids = sorted({v for e in edges for v in e})
    vertices = {v: Vertex(v, v.split(":")[0], v.split(":", 1)[1]) for v in ids}
    return Graph(vertices, sorted(set(edges)))


def column_of(columns: list[list[str]]) -> dict[str, int]:
    return {v: i for i, col in enumerate(columns) for v in col}


def crossings(columns: list[list[str]], edges: list[tuple[str, str]]) -> int:
    col = column_of(columns)
    row = {v: i for c in columns for i, v in enumerate(c)}
    spans = [(row[s], row[t], col[s]) for s, t in edges if col[t] == col[s] + 1]
    return sum(
        1
        for i, (a1, b1, c1) in enumerate(spans)
        for a2, b2, c2 in spans[i + 1 :]
        if c1 == c2 and (a1 - a2) * (b1 - b2) < 0
    )


# -- build_graph -----------------------------------------------------------------


def test_fan_out_and_fan_in():
    s = store(a={"pub": ["ns/t"]}, b={"sub": ["ns/t"], "pub": ["ns/u"]}, c={"sub": ["ns/t", "ns/u"]})
    g = build_graph(s)
    assert g.edges == sorted([
        (N("a"), T("ns/t")),
        (T("ns/t"), N("b")),
        (T("ns/t"), N("c")),
        (N("b"), T("ns/u")),
        (T("ns/u"), N("c")),
    ])
    assert g.vertices[N("a")].kind == topology.NODE
    assert g.vertices[T("ns/t")].kind == topology.TOPIC


def test_topic_nobody_publishes_is_unmatched():
    g = build_graph(store(a={"sub": ["ns/nobody"]}))
    assert g.vertices[T("ns/nobody")].matched is False
    assert g.edges == [(T("ns/nobody"), N("a"))]


def test_wildcard_subscription_is_drawn_from_the_keys_it_matches():
    s = store(
        a={"pub": ["ns/sensors/front/range", "ns/sensors/rear/range"]},
        b={"sub": ["ns/sensors/*/range", "ns/cmd/*"]},
    )
    g = build_graph(s)
    assert T("ns/sensors/*/range") not in g.vertices
    assert (T("ns/sensors/front/range"), N("b")) in g.edges
    assert (T("ns/sensors/rear/range"), N("b")) in g.edges
    # Matching nothing, the wildcard stays, marked unmatched.
    assert g.vertices[T("ns/cmd/*")].matched is False


def test_system_topics_hidden_unless_asked():
    s = store(a={"pub": ["ns/node/a/health", "ns/t"]})
    assert T("ns/node/a/health") not in build_graph(s).vertices
    assert T("ns/node/a/health") in build_graph(s, include_system=True).vertices


def test_services_listed_on_their_node_without_system_ones():
    g = build_graph(store(a={"serves": ["ns/reset", "ns/arm", "ns/node/a/trace"]}))
    assert g.vertices[N("a")].services == ("ns/arm", "ns/reset")


def test_offline_nodes_keep_their_last_wiring():
    s = store(a={"pub": ["ns/t", "ns/only_a"]}, b={"sub": ["ns/t"]}, c={"sub": ["ns/only_a"]})
    s.on_presence("a", False)
    s.on_presence("c", False)
    g = build_graph(s)
    assert g.vertices[N("a")].alive is False
    assert g.vertices[N("b")].alive is True
    assert (N("a"), T("ns/t")) in g.edges
    # b still runs and listens on t, but nothing running publishes it any more.
    assert g.vertices[T("ns/t")].alive is True
    assert g.vertices[T("ns/t")].matched is False
    # Only offline nodes touch only_a: dimmed, not flagged as unmatched.
    assert g.vertices[T("ns/only_a")].alive is False
    assert g.vertices[T("ns/only_a")].matched is True
    assert (T("ns/only_a"), N("c")) in g.edges


def test_offline_node_without_descriptor_is_a_lone_box():
    s = Store()
    s.on_presence("ghost", True)
    s.on_presence("ghost", False)
    g = build_graph(s)
    assert g.vertices[N("ghost")].alive is False
    assert g.edges == []


def test_focus_keeps_direct_neighbours_only():
    s = store(a={"pub": ["ns/t1"]}, b={"sub": ["ns/t1"], "pub": ["ns/t2"]}, c={"sub": ["ns/t2"]}, d={"pub": ["ns/x"]})
    assert set(build_graph(s, focus="b").vertices) == {N("a"), T("ns/t1"), N("b"), T("ns/t2"), N("c")}
    assert set(build_graph(s, focus="a").vertices) == {N("a"), T("ns/t1"), N("b")}
    assert set(build_graph(s, focus="d").vertices) == {N("d"), T("ns/x")}
    s.on_presence("a", False)
    assert set(build_graph(s, focus="a").vertices) == {N("a"), T("ns/t1"), N("b")}
    assert build_graph(s, focus="gone") == Graph()


def test_same_system_gives_equal_graphs():
    one = store(a={"pub": ["ns/t"]}, b={"sub": ["ns/t"]})
    two = store(b={"sub": ["ns/t"]}, a={"pub": ["ns/t"]})
    assert build_graph(one) == build_graph(two)


# -- layout ----------------------------------------------------------------------


def test_chain_reads_left_to_right():
    g = graph((N("a"), T("t1")), (T("t1"), N("b")), (N("b"), T("t2")), (T("t2"), N("c")))
    assert layout(g).columns == [[N("a")], [T("t1")], [N("b")], [T("t2")], [N("c")]]


def test_every_edge_points_right_without_cycles():
    s = store(
        cam={"pub": ["ns/image"]},
        det={"sub": ["ns/image"], "pub": ["ns/boxes"]},
        plan={"sub": ["ns/boxes", "ns/config", "ns/map"], "pub": ["ns/cmd"]},
        ui={"pub": ["ns/config"]},
        drive={"sub": ["ns/cmd"]},
    )
    g = build_graph(s)
    col = column_of(layout(g).columns)
    assert all(col[s] < col[t] for s, t in g.edges)
    assert sorted(v for v in col if not topology.is_waypoint(v)) == sorted(g.vertices)


def test_topics_and_sources_sit_next_to_their_reader():
    g = graph(
        (N("a"), T("t1")), (T("t1"), N("b")), (N("b"), T("t2")), (T("t2"), N("c")),
        (N("ui"), T("config")), (T("config"), N("c")),
        (T("nobody"), N("c")),
    )
    col = column_of(layout(g).columns)
    assert col[T("config")] == col[T("nobody")] == col[N("c")] - 1
    assert col[N("ui")] == col[N("c")] - 2


def test_cycle_is_laid_out_with_one_edge_pointing_back():
    g = graph((N("a"), T("t1")), (T("t1"), N("b")), (N("b"), T("t2")), (T("t2"), N("a")))
    columns = layout(g).columns
    col = column_of(columns)
    assert sum(len(c) for c in columns) == 4
    assert sum(col[s] >= col[t] for s, t in g.edges) == 1


def test_control_loop_points_back_on_its_feedback_edge():
    g = graph(
        (N("lidar"), T("scan")), (T("scan"), N("loc")), (N("loc"), T("pose")), (T("pose"), N("plan")),
        (N("teleop"), T("goal")), (T("goal"), N("plan")),
        (N("plan"), T("cmd")), (T("cmd"), N("driver")), (N("driver"), T("odom")), (T("odom"), N("loc")),
    )
    col = column_of(layout(g).columns)
    assert col[N("lidar")] < col[N("loc")] < col[N("plan")] < col[N("driver")]
    assert [(s, t) for s, t in g.edges if col[s] >= col[t]] == [(T("odom"), N("loc"))]
    assert layout(g).back == [(T("odom"), N("loc"))]


def test_long_edge_gets_a_waypoint_in_every_column_it_crosses():
    g = graph((N("a"), T("t1")), (T("t1"), N("b")), (N("b"), T("t2")), (T("t2"), N("c")), (N("a"), T("late")), (T("late"), N("c")))
    lay = layout(g)
    col = column_of(lay.columns)
    via = lay.routes[(N("a"), T("late"))]
    assert [col[w] for w in via] == list(range(col[N("a")] + 1, col[T("late")]))
    assert all(topology.is_waypoint(w) for w in via)
    assert lay.routes[(N("a"), T("t1"))] == []


def test_node_subscribing_to_its_own_topic():
    g = graph((N("a"), T("t")), (T("t"), N("a")))
    assert sum(len(c) for c in layout(g).columns) == 2


def test_ordering_removes_a_crossing():
    # Alphabetical order would put x above y, crossing ta->y and tb->x.
    g = graph((N("a"), T("ta")), (N("b"), T("tb")), (T("ta"), N("y")), (T("tb"), N("x")))
    columns = layout(g).columns
    assert crossings(columns, g.edges) == 0
    assert columns[-1] == [N("y"), N("x")]


def test_isolated_and_empty():
    assert layout(Graph()).columns == []
    g = Graph({N("a"): Vertex(N("a"), topology.NODE, "a")})
    assert layout(g).columns == [[N("a")]]


def test_layout_is_deterministic():
    edges = [(N("a"), T("t")), (T("t"), N("b")), (T("t"), N("c")), (N("c"), T("u")), (T("u"), N("b"))]
    assert layout(graph(*edges)) == layout(graph(*reversed(edges)))


# -- page geometry ---------------------------------------------------------------


def test_boxes_do_not_overlap_and_fit_the_picture():
    from zenode_monitor.ui.topology import place

    s = store(
        imu={"pub": ["ns/imu"]},
        loc={"sub": ["ns/imu", "ns/odom"], "pub": ["ns/pose"]},
        plan={"sub": ["ns/pose", "ns/nobody"], "pub": ["ns/cmd", "ns/plan"]},
        driver={"sub": ["ns/cmd"], "pub": ["ns/odom"]},
        dash={"sub": ["ns/plan", "ns/odom"]},
    )
    g = build_graph(s)
    lay = layout(g)
    pic = place(lay, g)
    assert set(g.vertices) <= set(pic.rects)
    boxes = list(pic.rects.values())
    for i, (x1, y1, w1, h1) in enumerate(boxes):
        assert 0 <= x1 and x1 + w1 <= pic.width and 0 <= y1 and y1 + h1 <= pic.height
        for x2, y2, w2, h2 in boxes[i + 1 :]:
            assert x1 + w1 <= x2 or x2 + w2 <= x1 or y1 + h1 <= y2 or y2 + h2 <= y1
    # The feedback edge runs in a lane under every box, still inside the picture.
    assert lay.back and all(
        max(y + h for _, y, _, h in boxes) < lane < pic.height for lane in pic.lanes.values()
    )
