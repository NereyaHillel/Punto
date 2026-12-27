"""uv run python -m evals.run [--model <bedrock id>] [case ...]

The real model, with bus data replayed from transit.json (so results don't depend on
the hour), through the real chat graph. Costs a few cents."""

import argparse
import asyncio
import json
import sys
import traceback
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from assistant.graph import ConfirmPlaces, TurnInput, build_graph, checkpointer, run_turn, services
from assistant.model import BedrockModel
from assistant.settings import get_settings
from assistant.state import ConversationStore
from assistant.tracing import Trace
from evals.cases import CASES

DATA = json.loads((Path(__file__).parent / "transit.json").read_text("utf-8"))
HERE = (32.0636, 34.7739)
# The planned options' day, so replayed times and "9 in the evening" agree.
NOW = datetime.fromisoformat(DATA["plan_journey"]["options"][0]["leave_at"]).astimezone(
    ZoneInfo("Asia/Jerusalem")
)
# $ per million tokens (input, output), Anthropic list prices; Bedrock may differ.
PRICES = {"haiku-5-5": (0.10, 0.50), "sonnet-5-5": (2, 10), "opus-5-5": (4, 20)}
PLACE_WORDS = {
    "azrieli": ("azrieli", "עזריאלי"),
    "dizengoff": ("dizengoff", "דיזנגוף"),
    "rothschild": ("rothschild", "רוטשילד"),
    "checkpoint": ("צ'ק פוינט", "check point"),
    "bareket": ("ברקת", "bareket"),
    "shoham": ("שוהם", "shoham"),
    "kikar_hamedina": ("כיכר המדינה", "hamedina"),
    "central_station": ("מרכזית", "central"),
}


class ReplayTransit:
    def __init__(self, calls: list) -> None:
        self.calls = calls
        self.plan_key = "plan_journey"  # "plan_journey_short": walking is suggested

    async def find_place(self, text, *, lang, near):
        self.calls.append(("find_place", {"text": text}))
        for key, words in PLACE_WORDS.items():
            if any(word in text.lower() for word in words):
                return DATA["find_place"][key]
        return {"items": [], "places_unavailable": False}

    async def plan_journey(self, args):
        self.calls.append(("plan_journey", args))
        return DATA[self.plan_key]

    async def check_journey(self, legs, *, open=False):
        self.calls.append(("check_journey", {"legs": legs}))
        return DATA["check_journey" if len(legs) > 1 else "check_journey_one"]

    async def next_buses(self, stop_code, line_ref):
        return DATA["next_buses"]

    async def stop_reliability(self, line_ref, stop_code, at):
        return DATA["stop_reliability"]


class Session:
    def __init__(self, model) -> None:
        self.model = model
        self.settings = get_settings()
        saver = checkpointer()
        self.graph = build_graph(saver)
        self.store = ConversationStore(ttl_s=3600, cap=1, on_drop=saver.delete_thread)
        self.conversation = self.store.create()
        self.location = HERE
        self.calls: list = []
        self.transit = ReplayTransit(self.calls)
        self.texts: list[str] = []
        self.events: dict = {}
        self.reply = None  # how the model's words did in the check: passed, retried, fallback
        self.confirmation = None

    @property
    def data(self):
        return self.conversation.last_wait["chat"]

    @property
    def ready(self) -> list[str]:
        """The ready sentences the model could use."""
        return list(self.data.sentences.values())

    def called(self, name: str) -> list[dict]:
        return [args for called, args in self.calls if called == name]

    async def tap(self, action) -> None:
        await self._turn(action=action)

    async def _turn(self, message=None, action=None) -> None:
        trace = Trace()
        given = TurnInput(message, action, self.location, None, NOW)
        turn = services(self.model, self.transit, self.settings, trace)
        run = run_turn(self.graph, self.conversation, given, turn, on_end=self.store.drop)
        events = [event async for event in run]
        self.events = dict(events)
        self.texts = [data["text"] for name, data in events if name == "text"]
        self.reply = trace.metadata.get("reply")
        self.confirmation = self.events.get("confirm_places")

    async def say(self, message: str) -> None:
        await self._turn(message=message)

    async def confirm(self) -> None:
        shown = self.confirmation
        action = ConfirmPlaces(
            type="confirm_places",
            confirmation=shown["confirmation"],
            origin=shown["origin"][0],
            destination=shown["destination"][0],
        )
        await self._turn(action=action)

    async def planned(self, message: str) -> None:
        await self.say(message)
        assert self.confirmation, ("no map to confirm", self.texts)
        await self.confirm()
        assert self.data.shown, ("no options", self.texts)


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="*", help="case names (default: all)")
    parser.add_argument("--model", help="Bedrock model id, to compare models")
    args = parser.parse_args()
    settings = get_settings()
    if args.model:
        settings.model_id = args.model
    model = BedrockModel.from_settings(settings)
    tokens = [0, 0]
    create = model._client.messages.create

    async def counted(**request):
        response = await create(**request)
        tokens[0] += response.usage.input_tokens
        tokens[1] += response.usage.output_tokens
        return response

    model._client.messages.create = counted

    failed = 0
    for name, run in CASES.items():
        if args.cases and name not in args.cases:
            continue
        try:
            await run(Session(model))
            print(f"PASS  {name}")
        except AssertionError as exc:
            failed += 1
            print(f"FAIL  {name}: {exc}")
        except Exception:
            failed += 1
            print(f"ERROR {name}")
            traceback.print_exc()
    price = next((p for key, p in PRICES.items() if key in settings.model_id), None)
    cost = f", about ${(tokens[0] * price[0] + tokens[1] * price[1]) / 1e6:.3f}" if price else ""
    print(f"\n{settings.model_id}: {failed} failed; {tokens[0]} tokens in, {tokens[1]} out{cost}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
