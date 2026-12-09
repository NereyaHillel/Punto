"""Questions about a shown option (transfers-chat design §1, Explain): facts from the live
check and the asked-about bus's reliability, the model's words, the check, fixed
sentences per trust reason."""

import pytest
from fakes import LATEST, Chat, FakeModel, FakeTransit, place, said, texts
from samples import (
    BUS,
    PASSED,
    REASON,
    arrivals,
    journey,
    journey_check,
    leg,
    plan_v2,
    reliability,
)

from assistant.graph import ConfirmPlaces
from assistant.transit_tools import TransitRefused, TransitUnavailable
from assistant.understand import ModelUnavailable
from assistant.words import say

pytestmark = pytest.mark.anyio

CONFIRM = ConfirmPlaces(
    type="confirm_places",
    confirmation=LATEST,
    origin={"name": "Home", "lat": 32.0741, "lon": 34.7922},
    destination={"name": "Azrieli", "lat": 32.0745, "lon": 34.792},
)

TWO_BUSES = journey()  # 173 then 444, a tight change at בן גוריון/האלה
DIRECT = journey(
    leg("40", "T40", (21426, "אלנבי", 0), (21500, "עזריאלי", 5), line_ref=2444),
    trust="green",
    reason=None,
)
PLAN = plan_v2(TWO_BUSES, DIRECT)
GOOD = "The change is tight: line 173 is sometimes 6 minutes late, and you have 4."


async def shown(settings, *answers, lang="en", check=None, **kwargs) -> Chat:
    """A chat that has shown the two options; `answers` follow."""
    transit = FakeTransit({"Azrieli": [place("Azrieli")]}, PLAN)
    transit.check = check if check is not None else journey_check()
    transit.reliability = reliability()
    transit.arrivals = arrivals(BUS)
    chat = Chat(settings, transit)
    chat.model = FakeModel(
        said(destination="Azrieli", time="now", language=lang), *answers, **kwargs
    )
    await chat.say()
    await chat.say(action=CONFIRM)
    return chat


def why(lang="en", line=None):
    return said(intent="explain", language=lang, line=line)


async def test_explains_the_selected_option_from_its_check(settings):
    chat = await shown(settings, why(), explanations=[GOOD])
    events = await chat.say("why orange?", selected=TWO_BUSES["id"])
    assert events == [("text", {"text": GOOD})]
    [check] = chat.transit.named("check_journey")
    assert [g["trip_id"] for g in check[1]] == ["T173", "T444"]
    assert chat.transit.named("stop_reliability")[-1][1:3] == (173, 39781)  # the first bus
    facts = chat.model.explain_calls[0]["facts"]
    assert facts["trust"] == "orange" and facts["reason"]["slack_min"] == 4


async def test_named_line_picks_that_leg(settings):
    chat = await shown(settings, why(line="444"), explanations=["It is on its way."])
    await chat.say("why is the 444 orange?", selected=TWO_BUSES["id"])
    assert chat.transit.named("stop_reliability")[-1][1:3] == (444, 35526)


async def test_named_line_finds_its_option(settings):
    chat = await shown(settings, why(line="40"), explanations=["It is on its way."])
    await chat.say("is the 40 reliable?", selected=TWO_BUSES["id"])
    assert [g["trip_id"] for g in chat.transit.named("check_journey")[-1][1]] == ["T40"]


async def test_stale_selected_id(settings):
    chat = await shown(settings, why(), explanations=["It is on its way."])
    await chat.say("why?", selected="T999@2026-12-01")
    assert [g["trip_id"] for g in chat.transit.named("check_journey")[-1][1]] == ["T173", "T444"]


async def test_line_not_shown(settings):
    chat = await shown(settings, why(line="189"))
    assert texts(await chat.say("is the 189 reliable?")) == [
        say("line_not_shown", "en", line="189")
    ]
    assert chat.transit.named("check_journey") == []


async def test_before_any_options(settings):
    chat = Chat(settings, FakeTransit(), why())
    assert texts(await chat.say("why orange?")) == [say("plan_first", "en")]


async def test_explain_uses_check_facts_and_rejects_others(settings):
    chat = await shown(settings, why(), explanations=["You have 7 minutes.", "Only 77."])
    [text] = texts(await chat.say("will I make it?"))
    first, second = chat.model.explain_calls
    assert first["problem"] is None and "7" in second["problem"]
    assert text == " ".join(
        [
            say(
                "explain_route",
                "en",
                lines="line 173, then line 444",
                verdict=say("trust_orange", "en"),
            ),
            say("reason_change_tight", "en", stop="בן גוריון/האלה", line="173", delay=6, slack=4),
        ]
    )


CASES = [
    (
        {**REASON},
        "reason_change_tight",
        {"stop": "בן גוריון/האלה", "line": "173", "delay": 6, "slack": 4},
    ),
    (
        {**REASON, "delay_min": None},
        "reason_change_tight_default",
        {"stop": "בן גוריון/האלה", "slack": 4},
    ),
    (
        {**REASON, "delay_min": 2, "slack_min": 1},
        "reason_change_miss",
        {"stop": "בן גוריון/האלה", "line": "173", "delay": 2, "slack": 1},
    ),
    (
        {**REASON, "delay_min": None, "slack_min": -3},
        "reason_change_broken",
        {"stop": "בן גוריון/האלה", "line": "173"},
    ),
    (  # what transit sends when a late bus broke the change: never "you have -3"
        {**REASON, "delay_min": 4, "slack_min": -3},
        "reason_change_broken",
        {"stop": "בן גוריון/האלה", "line": "173"},
    ),
    (
        {"kind": "line_reliability", "line": "40", "stop_name_he": "אלנבי", "on_time_pct": 55},
        "reason_line",
        {"line": "40", "stop": "אלנבי", "pct": 55},
    ),
    ({"kind": "first_bus_gps", "gps_age_min": 18}, "reason_gps_old", {"age": 18}),
    ({"kind": "first_bus_gps", "gps_age_min": None}, "reason_gps_none", {}),
    ({"kind": "first_bus_missing"}, "reason_missing", {}),
    ({"kind": "live_unavailable"}, "reason_live_unavailable", {}),
    (
        {"kind": "no_history", "line": "173", "stop_name_he": "בן גוריון/האלה"},
        "reason_no_history",
        {"line": "173", "stop": "בן גוריון/האלה"},
    ),
]


@pytest.mark.parametrize(("reason", "key", "values"), CASES)
async def test_fixed_sentence_per_reason_kind(settings, reason, key, values):
    blank = {k: None for k in REASON}
    trust = (
        "red"
        if key in ("reason_change_miss", "reason_change_broken", "reason_missing")
        else "orange"
    )
    check = journey_check(trust=trust, reason={**blank, **reason})
    chat = await shown(settings, why(), check=check, explanations=[ModelUnavailable("down")])
    [text] = texts(await chat.say("why?"))
    lead = say(
        "explain_route", "en", lines="line 173, then line 444", verdict=say(f"trust_{trust}", "en")
    )
    assert text == f"{lead} {say(key, 'en', **values)}"


async def test_green_has_no_reason(settings):
    check = journey_check(trust="green", reason=None)
    chat = await shown(settings, why(), check=check, explanations=[ModelUnavailable("down")])
    [text] = texts(await chat.say("why green?"))
    assert text == say(
        "explain_route", "en", lines="line 173, then line 444", verdict=say("trust_green", "en")
    )


async def test_check_unavailable_uses_the_plan(settings):
    chat = await shown(settings, why(), check=TransitUnavailable("down"), explanations=[GOOD])
    [text] = texts(await chat.say("why orange?"))
    assert text == f"{say('as_planned', 'en')} {GOOD}"
    assert chat.model.explain_calls[0]["facts"]["planned"] is True


async def test_transit_refuses(settings):
    chat = await shown(settings, why(), check=TransitRefused("NOT_FOUND", "no trip"))
    assert texts(await chat.say("why?")) == [say("plan_first", "en")]


@pytest.mark.parametrize("lang", ["he", "en"])
async def test_explain_passed_leg(settings, lang):
    gone = {
        "minutes": None,
        "eta": "2026-12-08T14:12:00+02:00",
        "delay_min": -13,
        "gps_age_min": 2,
        "source": "live",
        "passed": "yes",
    }
    check = journey_check(gone, gone, catchable=False)
    chat = await shown(settings, why(lang), lang=lang, check=check)
    later = {**BUS, "trip": {"id": "T9", "service_date": "2026-12-08"}}
    chat.transit.arrivals = arrivals(
        later, passed=[{**PASSED, "trip": {"id": "T173", "service_date": "2026-12-09"}}]
    )
    [text] = texts(await chat.say("will I make it?"))
    assert chat.transit.named("next_buses")[-1][1:] == (39781, 173)
    assert text.startswith(say("explain_passed", lang, line="173", time="13:59"))
    assert chat.model.explain_calls == []


async def test_wrong_language_falls_back(settings):
    chat = await shown(settings, why("he"), lang="he", explanations=[GOOD, GOOD])
    [text] = texts(await chat.say("למה כתום?"))
    assert text != GOOD and say("trust_orange", "he") in text


async def test_question_keeps_what_was_asked(settings):
    chat = await shown(settings, why(), explanations=[GOOD])
    chat.conversation.asked, chat.conversation.trip.time = "time", None
    await chat.say("why orange?")
    assert chat.conversation.asked == "time"
    assert len(chat.transit.named("plan_journey")) == 1


async def test_a_maybe_passed_bus_arrivals_no_longer_lists(settings):
    maybe = {
        "minutes": None,
        "eta": "2026-12-09T12:35:00+02:00",
        "delay_min": 3,
        "gps_age_min": 4,
        "source": "live",
        "passed": "maybe",
    }
    chat = await shown(settings, why(), check=journey_check(maybe, maybe))
    chat.transit.arrivals = arrivals()
    chat.transit.reliability = reliability("calculating", None)
    assert texts(await chat.say("will I make it?")) == [say("explain_not_yet", "en", line="173")]
