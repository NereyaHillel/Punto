---
name: add-mcp-tool
description: Use when adding or changing an MCP tool in services/transit (the tools at /mcp that the assistant and outside AI clients call), including its parameters, description, errors or tests.
---

# Adding or changing an MCP tool

A tool **translates**; it never decides. The work is a function in `transit/answers.py` that the REST endpoint uses too, so both give the same answer.

## Steps

1. **The function.** Find it in `answers.py`. If there is none, write it there (returning a pydantic model), with a REST endpoint first if riders' apps need it (CLAUDE.md "APIs"). SQL, rules and thresholds live in the domain modules, never in `mcp_server.py`.
2. **Test first** in `tests/test_mcp.py` with `tests/mcp_helpers.py` (`answer`, `error`):
   - happy path: `answer(...) == the REST JSON` for the same input;
   - each error: `"NOT_FOUND: "`, `"VALIDATION: "`;
   - the upstream failing (Stride, Nominatim): degraded as in REST, not an error;
   - add the name to `test_tool_list`.
3. **The tool** in `mcp_server.py`, inside `build_mcp`:

```python
@mcp.tool()
@_errors  # Problem -> "CODE: detail", database down -> UNAVAILABLE
async def next_buses(stop_code: StopCode, line_ref: LineRef) -> ArrivalsOut:
    """What it returns, and where each id comes from."""
    return await arrivals_answer(state.engine, state.stride, state.settings, ...)
```

## Rules that are easy to break

- **Bounds on every parameter**, the same as REST's (`StopCode`, `LineRef`, `Field(ge=, le=)`). The SDK validates before the tool runs and the caller gets `VALIDATION: …`. A value that only fails inside the tool must raise `Problem`; any other exception is treated as our bug and arrives as a bare "Error executing tool".
- **The docstring is the AI's only manual.** Say what comes back, that `line_ref` is not the number on the bus, and which tool each id comes from.
- **Size.** An AI reads the whole answer. Cut long lists (see `BusPositionOut`: next stops, not all of them) and never return road shapes.
- **Clock and clients** come from `app.state` (`state.now()`, `state.stride`), never `datetime.now()` or a new client, so tests can replace them.
- Unknown arguments are rejected by `_Server.call_tool`; don't add `**kwargs`.
- Tools are listed in `docs/spec.md` §4: update the table with the code.
