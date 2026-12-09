"""The check on the model's words before the rider sees them (CLAUDE.md: any number in a
reply comes from a tool result). It catches invented numbers, a wrong language and
runaway length; it cannot tell a real number used wrongly."""

import re

_NUMBER = re.compile(r"\d+(?:[:./]\d+)*")
_HEBREW = re.compile("[א-ת]")
_LATIN = re.compile("[A-Za-z]")


def _tokens(text: str) -> set[str]:
    # 8:05 and 08:05 are one time.
    return {t.zfill(5) if ":" in t else t for t in _NUMBER.findall(text)}


def _allowed(value) -> set[str]:
    if isinstance(value, dict):
        return set().union(*(_allowed(v) for v in value.values()))
    if isinstance(value, list):
        return set().union(*(_allowed(v) for v in value))
    if isinstance(value, bool):
        return set()
    if isinstance(value, (int, float)):
        return _tokens(str(abs(value)))  # "2 minutes early" for a delay of -2
    return _tokens(value) if isinstance(value, str) else set()


def problem(reply: str, facts: dict, *, lang: str, max_chars: int) -> str | None:
    """What is wrong with the reply, in words the model can act on; None if nothing."""
    if not reply.strip():
        return "the reply was empty"
    if len(reply) > max_chars:
        return f"the reply was longer than {max_chars} characters"
    if invented := sorted(_tokens(reply) - _allowed(facts)):
        return f"these numbers are not in the facts: {', '.join(invented)}"
    # Judge the reply's own words: a stop name may be in the other language.
    words = reply.replace(facts.get("stop") or "\0", "")
    letters = sum(c.isalpha() for c in words)
    own = len((_HEBREW if lang == "he" else _LATIN).findall(words))
    if own < (0.6 if lang == "he" else 0.7) * letters or not own:
        return f"the reply must be in {'Hebrew' if lang == 'he' else 'English'}"
    return None
