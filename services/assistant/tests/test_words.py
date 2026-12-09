import re
import string

import pytest

from assistant.words import SENTENCES, say


def fields(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


@pytest.mark.parametrize("key", sorted(SENTENCES))
def test_every_sentence_in_both_languages(key):
    he, en = SENTENCES[key]["he"], SENTENCES[key]["en"]
    assert fields(he) == fields(en)
    assert re.search("[א-ת]", he)
    assert not re.search("[א-ת]", en)


def test_say_fills_values():
    assert say("walk_only", "en", minutes=7) == "Walking is fastest: about 7 minutes."
    assert say("off_topic", "en") == "I can help with bus trips"
    assert say("off_topic", "he") == "אני יכול לעזור בנסיעות באוטובוס"


def test_lines_are_joined_in_order():
    from assistant.words import lines_text

    assert lines_text(["173", "444"], "he") == "קו 173 ואז קו 444"
    assert lines_text(["173", "444", "5"], "en") == "line 173, then line 444, then line 5"
    assert lines_text(["40"], "he") == "קו 40"


def test_the_new_sentences_exist_in_both_languages():
    from assistant.words import SENTENCES

    for key in ("walk_only", "by_bus_ok", "walk_too"):
        assert set(SENTENCES[key]) == {"he", "en"}
    assert "walk_faster" not in SENTENCES
    assert "ישיר" not in SENTENCES["no_route"]["he"] and "direct" not in SENTENCES["no_route"]["en"]
