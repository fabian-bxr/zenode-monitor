# Zenode Monitor

A desktop app for watching a [zenode](https://github.com/hse-deb-robodog/zenode) system on eclipse-zenoh, built with [Flet](https://github.com/flet-dev/flet).

![Overview page with totals and one card per node](docs/screenshots/overview.png)

## Run

```bash
uv sync
uv run zenode-monitor
```

`uv run flet run src/zenode_monitor/main.py` does the same with hot reload.

## Connecting

| Field | Meaning |
|---|---|
| Mode | `peer` finds nodes by multicast or connects to the endpoints you list. `client` connects to a zenoh router and needs an endpoint. |
| Endpoints | Zenoh locators, comma-separated, e.g. `tcp/192.168.1.10:7447`. A bare `host:port` is taken as TCP. |
| Namespace | The `[transport] namespace` the nodes run under. zenode cannot list namespaces, so this must match. |
| Shared memory | Turn on if the nodes publish topics over shared memory. |

"Load zenode.toml" fills the form from a config file's `[transport]` section. A connection with a profile name is saved to `~/.config/zenode-monitor/profiles.json`.

## Pages

- **Overview**: totals and one card per node.
- **Nodes**: state, host, uptime, runtime metrics and `@metric` values with history, published and subscribed topics, services, config (if the node sets `describe_config`), recent logs.
- **Topics**: who publishes and subscribes, plus the live messages of the selected topic with rate and bandwidth. Click a message to keep it open; Pause stops the list.
- **Topology**: how the nodes are wired: every node and topic as a box, from publisher to subscriber, left to right. A node that went offline stays as a greyed-out box with the topics it last announced. A topic that is subscribed to but that no running node publishes is marked in amber (so an offline publisher shows which subscribers it leaves without input), and a feedback loop (a planner driving a motor whose odometry feeds back into localization) is drawn as one edge running back underneath. Focus on one node to see only it and its direct neighbours ("Show in topology" on a node does the same); system topics are hidden unless switched on. Click a box to open the node or topic. Services show up as a count on the node that serves them; who calls them is not announced, so they have no edges.
- **Services**: a request form generated from the service's JSON Schema (or raw JSON), the reply or error, and the calls made this session.
- **Logs**: all nodes' log records, filtered by level, node and text.
- **Traces**: the path of one traced message: every hop from sender to handler as a tree, with time in flight and handler time per hop, the slowest handler marked, and the log records carrying the same trace id. Open one by clicking the trace id on a topic message or a log record, or by pasting an id.

Traces are read from the hop ring each node serves, so no collector is needed. That also sets the limits: a trace can only be looked up by its id, only sampled traces are recorded (`trace_ratio`), and a node forgets its hops when the ring wraps or the node stops. Use a tracing backend (`zenode[otel]` with Jaeger or Tempo) to search traces, see spans or keep history.

## Screenshots

| | |
|---|---|
| **Connect** ![Connection form](docs/screenshots/connect.png) | **Node** ![Node detail with metric charts](docs/screenshots/node.png) |
| **Topic** ![Live messages of a topic](docs/screenshots/topic.png) | **Service** ![Service request form](docs/screenshots/service.png) |
| **Trace** ![Hops of one trace](docs/screenshots/trace.png) | **Topology** ![Nodes and topics wired from publisher to subscriber](docs/screenshots/topology.png) |

## Releases

`.github/workflows/release.yml` builds a standalone binary with `flet pack` for Linux (x86_64 and arm64), Windows (x86_64) and macOS (Apple Silicon).

- Merging into `main` with a version in `pyproject.toml` that has no tag yet builds all four, tags the commit `v<version>` and attaches them to a new GitHub release. Merges that keep the version build nothing, so bump it to release.
- Pushing a tag that matches the version in `pyproject.toml` (for example `v0.1.0`) does the same for that tag.
- "Run workflow" on the Actions page builds them without releasing; the archives are kept as workflow artifacts.

To build one locally for the platform you are on:

```bash
uv run --with pyinstaller flet pack src/zenode_monitor/main.py --name zenode-monitor \
  --pyinstaller-build-args=--copy-metadata=zenode
```

The binaries are not code-signed, so Windows and macOS warn on first start.

## Development

```bash
uv run pytest
```

| Path | Role |
|---|---|
| `src/zenode_monitor/bus.py` | zenoh session, subscriptions, service calls, trace lookups |
| `src/zenode_monitor/state.py` | model of the observed system, no UI code |
| `src/zenode_monitor/tracing.py` | one trace's hops arranged as a tree |
| `src/zenode_monitor/topology.py` | the wiring of nodes and topics as a graph, and its layout |
| `src/zenode_monitor/schema_form.py` | JSON Schema to form fields and back |
| `src/zenode_monitor/profiles.py` | saved connections |
| `src/zenode_monitor/ui/` | Flet pages and widgets |
