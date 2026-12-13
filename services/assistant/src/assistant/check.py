"""The check on the model's words before the rider sees them (CLAUDE.md: any number in a
reply comes from a tool result). The model writes no numbers at all: it places ready
sentences by their marker, `[s1]`, and this puts them in. So a real number can't be
attached to the wrong bus. It can't tell when the model's own words are misleading."""

import re

_MARKER = re.compile(r"\[(\w+)\]")
_HEBREW = re.compile("[א-ת]")
_LATIN = re.compile("[A-Za-z]")
# An amount of time in words is a number too: "five minutes", "חמש דקות", "חצי שעה".
_AMOUNT = re.compile(
    r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|half|quarter)"
    r"[\s-]+(?:an?\s+|of an\s+)?(?:minutes?|hours?)\b"
    r"|(?:שתי|שלוש|ארבע|חמש|שש|שבע|שמונה|תשע|עשר|עשרה|עשרים|שלושים|חצי|רבע)\s+(?:דק|שע)"
    r"|(?:דקותיים|שעתיים)",
    re.I,
)


def language_of(message: str, otherwise: str) -> str:
    """The language of the rider's sentence: "take me to דיזנגוף" is English. A tie goes to
    the first word; no words at all (a time, a number) keeps the conversation's."""
    words = [
        "he" if _HEBREW.search(w) else "en"
        for w in message.split()
        if _HEBREW.search(w) or _LATIN.search(w)
    ]
    if not words:
        return otherwise
    return words[0] if words.count("he") * 2 == len(words) else max(words, key=words.count)


def fill(
    reply: str, sentences: dict[str, str], *, lang: str, max_chars: int, names: list[str]
) -> tuple[str, str | None]:
    """The reply with its ready sentences in place, and what is wrong with it in words the
    model can act on (None: nothing). `names`: place names, which may be in either language."""
    unknown = [m for m in _MARKER.findall(reply) if m not in sentences]
    own = _MARKER.sub(" ", reply)
    for name in sorted(names, key=len, reverse=True):
        own = own.replace(name, "")
    text = _MARKER.sub(lambda m: sentences.get(m[1], ""), reply).strip()
    if unknown:
        return text, f"there is no ready sentence {', '.join(f'[{m}]' for m in unknown)}"
    if not text:
        return text, "the reply was empty"
    if len(text) > max_chars:
        return text, f"the reply was longer than {max_chars} characters"
    if re.search(r"\d", own) or _AMOUNT.search(own):
        return text, (
            "you wrote a number yourself; use a ready sentence's marker, or say it without one"
        )
    letters = sum(c.isalpha() for c in own)
    right = len((_HEBREW if lang == "he" else _LATIN).findall(own))
    if right < (0.6 if lang == "he" else 0.7) * letters:
        return text, f"the reply must be in {'Hebrew' if lang == 'he' else 'English'}"
    return text, None
