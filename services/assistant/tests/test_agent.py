"""The agent loop: what the model is told, its limits, its mistakes, and the check on its
words."""

import pytest
from fakes import Chat, FakeTransit, calls, check, find, names, plan, says, stop, texts, told
from samples import arrivals, journey, journey_check, plan_v2, reliability
from test_flows import at_map, at_routes, riding, transit

from assistant.transit_tools import TransitRefused, TransitUnavailable
from assistant.words import say

pytestmark = pytest.mark.anyio


async def test_what_the_model_hears(settings):
    chat = Chat(settings, transit())
    await chat.say('{"event": "Places confirmed"}', says("Where to?"))
    assert told(chat) == {
        "now": "2026-12-08T14:00 Tuesday",
        "reply_language": "en",
        "location_known": True,
        "screen": None,
        "next_destination": None,
        "message": '{"event": "Places confirmed"}',  # stays the rider's words
    }


async def test_the_model_never_sees_coordinates(settings):
    chat = Chat(settings, transit())
    await chat.say("to Azrieli", find("Azrieli"), says("Found it."))
    assert told(chat) == {
        "results": [
            {"place": "p1", "kind": "place", "name": "Azrieli", "km_from_rider": 0.0},
        ]
    }
    sent = str(chat.model.calls)
    assert "32.07" not in sent and "34.79" not in sent


async def test_screen(settings):
    chat = await at_map(settings)
    await chat.say("hm", says("Yes?"))
    assert told(chat)["screen"] == "map card, to confirm: from My location to Azrieli"
    chat = await at_routes(settings)
    await chat.say("hm", says("Yes?"), selected=chat.data.shown[1].id)
    assert told(chat)["screen"] == "route cards, option 2 open"
    await chat.say("hm", says("Yes?"))
    assert told(chat)["screen"] == "route cards"
    chat = await riding(settings)
    await chat.say("hm", says("Yes?"))
    assert told(chat)["screen"] == "the trip they are on"


async def test_taps_are_told_to_the_model(settings):
    chat = await riding(settings)
    await chat.say("hm", says("Yes?"))
    history = str(chat.model.calls[-1]["messages"])
    assert "The rider confirmed the places" in history and "started a route" in history
    assert "[r2]" in history  # the cards, with their markers


async def test_the_loop_is_limited(settings):
    chat = Chat(settings, transit())
    steps = [find("Azrieli")] * settings.agent_max_steps
    await chat.say("loop", *steps, says("Enough."))
    assert [c["use_tools"] for c in chat.model.calls] == [True] * 5 + [False]
    await chat.say("again", says("Hi."))
    assert chat.model.calls[-1]["use_tools"]  # counted per message


async def test_thinking_stays_within_its_turn_and_old_turns_go(settings):
    settings.history_max_messages = 4
    chat = Chat(settings, transit())
    await chat.say("one", find("Azrieli"), says("Found."))
    assert "thinking" in str(chat.model.calls[1]["messages"])  # sent back with the result
    await chat.say("two", says("Yes."))
    sent = chat.model.calls[-1]["messages"]
    assert "thinking" not in str(sent) and "one" in str(sent)
    await chat.say("three", says("Yes."))
    sent = chat.model.calls[-1]["messages"]
    assert "one" not in str(sent) and "two" in str(sent)
    assert sent[0]["role"] == "user" and isinstance(sent[0]["content"], str)


# --- the check on its words -------------------------------------------------------------------


async def test_a_number_is_rejected_once_then_replaced(settings):
    chat = await at_routes(settings, plan_v2(journey()))
    chat.transit.reliability = reliability()
    events = await chat.say("when?", check(), says("In 12 minutes."), says("Soon: [s3]"))
    assert texts(events) == ["Soon: Line 173 is expected at הגפן/סמטת הרימון at 12:35."]
    assert "you wrote a number yourself" in told(chat)["event"]
    assert chat.model.calls[-1]["use_tools"] is False
    assert chat.trace.metadata == {"reply": "retried"}
    assert "In 12 minutes" not in str(chat.data.messages)  # a rejected draft is forgotten

    events = await chat.say("when?", check(), says("In 12 minutes."), says("In twelve, 12!"))
    assert texts(events)[0].startswith("With line 173, then line 444: it should work")
    assert chat.trace.metadata == {"reply": "fallback"}


async def test_the_fallback_without_any_sentence(settings):
    chat = Chat(settings, transit())
    events = await chat.say("hi", says("5"), says("[s9]"))
    assert texts(events) == [say("no_answer", "en")]


async def test_sentences_about_a_moment_ago_are_not_reused(settings):
    chat = await at_routes(settings)
    chat.transit.reliability = reliability()
    await chat.say("ok?", check(), says("[s1]"))
    events = await chat.say("and now?", says("[s1]"), says("Let me look: [r1]"))
    assert texts(events) == ["Let me look: Option 1: line 40, leave at 14:10, arrive at 14:30."]


async def test_off_topic(settings):
    chat = Chat(settings, transit())
    assert texts(await chat.say("ספר לי בדיחה", says("[off_topic]"))) == [say("off_topic", "he")]


async def test_a_place_name_may_hold_digits_and_another_language(settings):
    chat = Chat(settings, FakeTransit({"x": [stop("הרצל 5")]}))
    events = await chat.say("to x", find("x"), says("Did you mean הרצל 5?"))
    assert texts(events) == ["Did you mean הרצל 5?"]


# --- mistakes go back to the model ------------------------------------------------------------


@pytest.mark.parametrize(
    ("call", "error"),
    [
        (calls("start_trip", option=1), "no such tool"),
        (calls("plan_trip", destination="p1"), "Field required"),
        (plan(), "there is no destination yet"),
        (plan(destination="p7"), "no place 'p7'"),
        (plan(destination="next_destination"), "no next destination"),
        (check(), "no routes are shown"),
        (calls("open_route", option=1), "there are 0 route cards"),
        (calls("remember_next", place="Azrieli"), "no place 'Azrieli'"),
    ],
)
async def test_mistakes(settings, call, error):
    chat = Chat(settings, transit())
    await chat.say("hi", call, says("Let me ask you something."))
    assert error in told(chat)["error"]
    assert chat.model.calls[-1]["messages"][-1]["content"][0]["is_error"] is True


@pytest.mark.parametrize(
    ("call", "error"),
    [
        (plan(origin="last_destination", destination="p1"), "there is no last trip"),
        (plan(origin="my_location", destination="p1"), "position is unknown"),
        (plan(origin="p1", destination="p1", time="at nine"), "time must be"),
    ],
)
async def test_mistakes_in_a_plan(settings, call, error):
    chat = Chat(settings, transit(), location=None)
    await chat.say("hi", find("Azrieli"), call, says("Where do you start?"))
    assert error in told(chat)["error"]


async def test_a_route_that_is_not_there(settings):
    chat = await at_routes(settings)
    await chat.say("the ninth", check(option=9), says("Which one?"))
    assert told(chat)["error"] == "there are 2 route cards"
    events = await chat.say("is 189 good?", check(line="189"), says("[s1]"))
    assert texts(events) == [say("line_not_shown", "en", line="189")]
    chat.transit.check = TransitRefused("NOT_FOUND")
    await chat.say("and the first?", check(option=1), says("It changed."))
    assert "no longer in the timetable" in told(chat)["error"]


async def test_a_search_outside_israel_is_done_without_the_position(settings):
    chat = Chat(settings, transit())
    chat.transit.refuse_near = True
    await chat.say("Azrieli", find("Azrieli"), says("Found."))
    assert [c[3] for c in chat.transit.named("find_place")] == [chat.location, None]
    chat.transit.places["bad"] = TransitRefused("VALIDATION")
    await chat.say("bad", find("bad"), says("Nothing."))
    assert told(chat) == {"results": []}


async def test_transit_down_fails_the_turn(settings):
    chat = Chat(settings, FakeTransit({"Azrieli": TransitUnavailable("down")}))
    with pytest.raises(TransitUnavailable):
        await chat.say("Azrieli", find("Azrieli"))


# --- which origin -----------------------------------------------------------------------------


async def test_a_new_trip_starts_afresh_from_where_they_are(settings):
    chat = await at_routes(settings)
    await chat.say("less walking", plan(changes=["less_walking"]))
    chat.location = (32.05, 34.75)
    events = await chat.say("now to the beach", find("Beach"), plan(destination="p2"))
    assert events[-1][1]["origin"][0]["lat"] == 32.05
    assert chat.data.card.trip.sort == "fastest"  # old preferences don't carry over


async def test_the_approved_origin_stays_when_the_position_is_lost(settings):
    chat = await at_routes(settings)
    first = chat.transit.named("plan_journey")[0][1]["origin"]
    chat.location = None
    await chat.say("fastest", plan(changes=["fastest"]))
    assert chat.transit.named("plan_journey")[-1][1]["origin"] == first


async def test_an_approved_address_stays_the_origin_and_a_stop_keeps_its_code(settings):
    a_stop = {**stop("Dizengoff"), "code": 21426}
    chat = Chat(settings, transit())
    chat.transit.places = {**chat.transit.places, "Dizengoff": [a_stop]}
    events = await chat.say("x", find("Dizengoff"), find("Azrieli"), plan("p1", "p2"))
    assert events[-1][1]["origin"][0]["stop_code"] == 21426
    await chat.confirm()
    await chat.say("fastest", plan(changes=["fastest"]))
    assert chat.transit.named("plan_journey")[-1][1]["origin"]["stop_code"] == 21426


async def test_gps_instead_of_an_approved_address_needs_approval(settings):
    chat = Chat(settings, transit())
    await chat.say("x", find("Dizengoff"), find("Azrieli"), plan("p1", "p2"))
    await chat.confirm()
    events = await chat.say("from here instead", plan(origin="my_location"))
    assert "confirm_places" in names(events)


# --- every sentence about a route -------------------------------------------------------------


def reason(kind, **facts) -> dict:
    return {"kind": kind, "stop_name_he": "תחנה", "stop_name_en": "Stop", "line": "40", **facts}


@pytest.mark.parametrize(
    ("trust", "given", "expected"),
    [
        ("red", reason("change_risk", slack_min=-3), "reason_change_broken"),
        ("orange", reason("change_risk", slack_min=4), "reason_change_tight_default"),
        ("red", reason("change_risk", slack_min=2, delay_min=5), "reason_change_miss"),
        ("orange", reason("change_risk", slack_min=4, delay_min=6), "reason_change_tight"),
        ("orange", reason("line_reliability", on_time_pct=50), "reason_line"),
        ("orange", reason("first_bus_gps"), "reason_gps_none"),
        ("orange", reason("first_bus_gps", gps_age_min=18), "reason_gps_old"),
        ("orange", reason("line_varies"), "reason_line_varies"),
        ("orange", reason("bus_far", gps_age_min=14), "reason_bus_far"),
        ("orange", reason("no_history"), "reason_no_history"),
        ("red", reason("first_bus_missing"), "reason_missing"),
        ("orange", reason("live_unavailable"), "reason_live_unavailable"),
    ],
)
async def test_every_reason_has_its_sentence(settings, trust, given, expected):
    chat = await at_routes(settings)
    chat.transit.check = journey_check(trust=trust, reason=given)
    chat.transit.reliability = reliability("calculating", None)
    await chat.say("why?", check(), says("[s1]"))
    ready = list(told(chat)["ready_sentences"].values())
    values = {"stop": "Stop", "line": "40", "slack": given.get("slack_min")}
    values |= {"delay": given.get("delay_min"), "pct": given.get("on_time_pct")}
    assert ready[1] == say(expected, "en", **values, age=given.get("gps_age_min"))


async def test_the_plan_when_the_live_check_is_down(settings):
    chat = await at_routes(settings, plan_v2(journey()))
    chat.transit.check = TransitUnavailable("down")
    selected = {"on_time_pct": 90, "median_delay_min": 0, "p90_delay_min": 2, "n_buses": 50}
    chat.transit.reliability = reliability(selected=selected)
    await chat.say("ok?", check(), says("[s1]"))
    ready = list(told(chat)["ready_sentences"].values())
    assert ready[0].startswith("As planned: With line 173")
    assert "Line 173 is planned at הגפן/סמטת הרימון at 12:35." in ready
    assert not any("usually" in s for s in ready)  # on time: nothing to say about lateness


async def test_a_bus_too_far_ahead(settings):
    chat = await at_routes(settings, plan_v2(journey()))
    maybe = {**journey_check()["legs"][0], "passed": "maybe"}
    chat.transit.check = journey_check(maybe, journey_check()["legs"][1])
    chat.transit.arrivals = arrivals()
    chat.transit.reliability = reliability("calculating", None)
    await chat.say("ok?", check(), says("[s1]"))
    assert list(told(chat)["ready_sentences"].values()) == [
        say("explain_not_yet", "en", line="173")
    ]


async def test_a_broken_change_without_a_next_bus(settings):
    from samples import connection

    chat = await at_routes(settings, plan_v2(journey()))
    broken = connection(slack=-2, risk="likely_miss", fallback=None)
    chat.transit.check = journey_check(connections=[broken], reason=None)
    chat.transit.reliability = reliability()
    await chat.say("ok?", check(), says("[s1]"))
    ready = " ".join(told(chat)["ready_sentences"].values())
    assert "to change at" not in ready and "If you miss" not in ready
