import pytest
from samples import BUS, OPTION, arrivals, reliability

from assistant.check import problem
from assistant.facts import facts_for

FACTS = facts_for(OPTION, arrivals(BUS), reliability(), "en")


def check(reply, lang="en"):
    return problem(reply, FACTS, lang=lang, max_chars=500)


@pytest.mark.parametrize(
    "reply",
    [
        "Line 40 is orange: on time 62% over the last 30 days, and green needs 70%.",
        "It should be at Menahem Begin Road/Allenby at 14:10, 2 minutes early.",
        "The bus is due in 7 minutes. Its GPS is 12 minutes old.",
        "Usually 3 minutes late, 11 on a bad day (84 buses).",
        "You board at 14:12.",
    ],
)
def test_accepts(reply):
    assert check(reply) is None


def test_accepts_hebrew():
    assert check("קו 40 כתום: בזמן ב-62% מהמקרים, וצפוי ב-14:10.", "he") is None


@pytest.mark.parametrize(
    "reply",
    [
        "It is on time 85% of the time.",
        "It arrives at 14:13.",
        "About 1.5 minutes late.",
        "Due in 8 minutes.",
        "קו 40 כתום.",
        "",
        "very long " * 60,
    ],
    ids=["percent", "time", "decimal", "minutes", "wrong-language", "empty", "too-long"],
)
def test_rejects(reply):
    assert check(reply)


def test_rejects_english_when_hebrew_was_asked():
    assert check("Line 40 is orange.", "he")


def test_says_which_number():
    assert "85" in check("On time 85% of the time.")


HEBREW_FACTS = facts_for(OPTION, arrivals(BUS), reliability(), "he")


@pytest.mark.parametrize(
    ("reply", "lang"),
    [
        (f"Line 40 should be at {OPTION.stop_he} soon.", "he"),  # English around a name
        ("Автобус номер 40 опаздывает.", "en"),
        ("Автобус номер 40 опаздывает.", "he"),
    ],
)
def test_rejects_another_language(reply, lang):
    assert problem(reply, HEBREW_FACTS, lang=lang, max_chars=500)


def test_hebrew_with_gps_and_an_english_stop_name_is_hebrew():
    reply = "קו 40 עוצר ב-Menahem Begin Road/Allenby, וה-GPS שלו מלפני 12 דקות."
    assert problem(reply, FACTS, lang="he", max_chars=500) is None


def test_check_allows_change_numbers():
    facts = {"changes": [{"slack_min": 4, "next_bus_in_min": 55}], "catchable": True}
    assert (
        problem("You have 4 minutes; the next is in 55.", facts, lang="en", max_chars=500) is None
    )
    wrong = problem("You have 1 minute.", facts, lang="en", max_chars=500)
    assert wrong and "1" in wrong  # True is not the number 1
