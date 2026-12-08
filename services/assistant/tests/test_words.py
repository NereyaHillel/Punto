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
    assert say("walk_faster", "en", minutes=7) == "Walking is faster: about 7 minutes."
    assert say("off_topic", "en") == "I can help with bus trips"
    assert say("off_topic", "he") == "אני יכול לעזור בנסיעות באוטובוס"
