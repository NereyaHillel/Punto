"""docs/chat-graph.md's table names exactly the graph's nodes, so the diagram can't drift."""

import re
from pathlib import Path

from assistant.graph import build_graph, checkpointer

DOC = Path(__file__).parents[3] / "docs" / "chat-graph.md"


def test_the_doc_table_lists_exactly_the_graph_nodes():
    table = DOC.read_text("utf-8").split("## Each box in the code", 1)[1]
    rows = [line.split("|") for line in table.splitlines() if line.startswith("| ")]
    documented = {name for row in rows[1:] for name in re.findall(r"`([a-z_]+)`", row[2])}
    nodes = set(build_graph(checkpointer()).get_graph().nodes) - {"__start__", "__end__"}
    assert documented == nodes
