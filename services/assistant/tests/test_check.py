import pytest

from assistant.check import fill, language_of

READY = {"s1": "Line 40 is expected at Allenby at 14:10.", "s2": "קו 40 בזמן ב-62%."}


def check(reply, lang="en", names=()):
    return fill(reply, READY, lang=lang, max_chars=200, names=list(names))


@pytest.mark.parametrize(
    ("reply", "shown"),
    [
        ("Good news! [s1] Anything else?", f"Good news! {READY['s1']} Anything else?"),
        ("[s1]", READY["s1"]),
        ("Where do you want to go?", "Where do you want to go?"),
        ("How many minutes do you need?", "How many minutes do you need?"),
    ],
)
def test_accepts(reply, shown):
    assert check(reply) == (shown, None)


def test_accepts_hebrew():
    assert check("יש חדשות טובות. [s2]", "he")[1] is None


@pytest.mark.parametrize(
    ("reply", "lang", "why"),
    [
        ("It comes in 5 minutes.", "en", "number"),
        ("It comes in five minutes. [s1]", "en", "number"),
        ("In half an hour.", "en", "number"),
        ("הוא מגיע בעוד חמש דקות.", "he", "number"),
        ("בעוד חצי שעה.", "he", "number"),
        ("קו 40 מגיע.", "he", "number"),
        ("[s7] is it.", "en", r"\[s7\]"),
        ("  ", "en", "empty"),
        ("very long " * 60, "en", "longer"),
        ("קו טוב.", "en", "English"),
        ("A good line.", "he", "Hebrew"),
        ("Автобус опаздывает.", "en", "English"),
    ],
)
def test_rejects(reply, lang, why):
    import re

    _, wrong = check(reply, lang)
    assert wrong and re.search(why, wrong)


def test_place_names_are_not_the_models_words():
    assert check("Is it רחוב הרצל 5?", names=["רחוב הרצל 5"])[1] is None
    assert check("Is it רחוב הרצל 5?")[1]


@pytest.mark.parametrize(
    ("message", "lang"),
    [
        ("take me to דיזנגוף", "en"),
        ("לעזריאלי עכשיו", "he"),
        ("אל Azrieli", "he"),  # a tie: the first word
        ("8:30", "he"),  # no words: as before
    ],
)
def test_language(message, lang):
    assert language_of(message, "he") == lang
    assert language_of("8:30", "en") == "en"
