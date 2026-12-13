"""The model call: what we send Bedrock and what we accept back. A fake client."""

from types import SimpleNamespace

import pytest
from anthropic.types import TextBlock, ThinkingBlock, ToolUseBlock

from assistant.model import SYSTEM, BedrockModel, ModelUnavailable
from assistant.tools import TOOLS, definitions

pytestmark = pytest.mark.anyio

TEXT = TextBlock(type="text", text="Where to?", citations=None)
THINKING = ThinkingBlock(type="thinking", thinking="", signature="sig")
USE = ToolUseBlock(type="tool_use", id="t1", name="find_places", input={"text": "Azrieli"})


def response(*blocks, stop="end_turn", **usage):
    counts = SimpleNamespace(input_tokens=3, output_tokens=4, **usage) if usage else None
    return SimpleNamespace(content=list(blocks), stop_reason=stop, usage=counts)


class FakeClient:
    def __init__(self, *replies) -> None:
        self.replies, self.requests, self.messages = list(replies), [], self

    async def create(self, **request):
        self.requests.append(request)
        answer = self.replies.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


HI = [{"role": "user", "content": "hi"}]


async def ask(client, settings, use_tools=True):
    model = BedrockModel(client, settings)
    return await model.reply(HI, tools=definitions(), use_tools=use_tools)


async def test_request(settings):
    client = FakeClient(response(TEXT), response(TEXT))
    await ask(client, settings)
    await ask(client, settings, use_tools=False)
    first, last = client.requests
    assert first["model"] == "eu.anthropic.claude-sonnet-5-5"
    assert first["max_tokens"] == 2000 and first["output_config"] == {"effort": "low"}
    assert first["system"][0] == {
        "type": "text",
        "text": SYSTEM,
        "cache_control": {"type": "ephemeral"},
    }
    assert first["messages"] == HI
    assert first["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}
    assert last["tool_choice"] == {"type": "none"} and last["tools"] == first["tools"]


def test_tool_definitions():
    tools = {t["name"]: t for t in definitions()}
    assert set(tools) == set(TOOLS)
    assert not [name for name in tools if "start" in name or "confirm" in name]
    for tool in tools.values():
        form = tool["input_schema"]
        assert tool["strict"] and tool["description"]
        assert form["additionalProperties"] is False
        assert set(form["required"]) == set(form["properties"])  # what `strict` needs


async def test_a_reply(settings):
    answer = await ask(FakeClient(response(THINKING, TEXT)), settings)
    assert (answer.text, answer.tool) == ("Where to?", None)
    assert answer.content[0] == {"type": "thinking", "thinking": "", "signature": "sig"}


async def test_a_tool_call(settings):
    answer = await ask(FakeClient(response(THINKING, USE, stop="tool_use")), settings)
    assert answer.tool == {"id": "t1", "name": "find_places", "input": {"text": "Azrieli"}}
    assert [b["type"] for b in answer.content] == ["thinking", "tool_use"]


async def test_refusal_retries_on_the_fallback_model(settings):
    client = FakeClient(response(stop="refusal"), response(TEXT))
    assert (await ask(client, settings)).text == "Where to?"
    assert [r["model"] for r in client.requests] == [
        "eu.anthropic.claude-sonnet-5-5",
        "eu.anthropic.claude-sonnet-5",
    ]


async def test_refused_twice_is_off_topic(settings):
    client = FakeClient(response(stop="refusal"), response(stop="refusal"))
    assert (await ask(client, settings)).text == "[off_topic]"


@pytest.mark.parametrize("broken", [RuntimeError("no"), response(TEXT, stop="max_tokens")])
async def test_failures(settings, broken):
    with pytest.raises(ModelUnavailable):
        await ask(FakeClient(broken), settings)


async def test_usage_is_traced_with_the_cache(settings):
    from test_tracing import Recorder

    recorder = Recorder()
    trace = recorder.start("s", "hi")
    used = response(TEXT, cache_read_input_tokens=900, cache_creation_input_tokens=0)
    model = BedrockModel(FakeClient(used), settings)
    await model.reply(HI, tools=[], use_tools=True, trace=trace)
    [step] = recorder.turns[0]["steps"]
    assert step["usage"] == {"input": 3, "output": 4, "cache_read_input_tokens": 900}


def test_from_settings_builds_a_bedrock_client(settings):
    assert BedrockModel.from_settings(settings)._client.max_retries == 1
