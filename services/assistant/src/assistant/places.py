"""Choosing a place (place-choice design): transit's search results as the model sees
them, the JSON schema it answers in, and the check of its answer. No I/O here."""

import math
import re
from dataclasses import dataclass
from typing import Any

EARTH_KM = 6371.0


@dataclass(frozen=True)
class Result:
    """One search result, named as the confirm card names it."""

    kind: str  # "town" | "stop" | "place"
    name: str
    town: str | None  # a stop's town
    category: str | None  # a place's Nominatim category
    lat: float
    lon: float
    stop_code: int | None  # stops only


@dataclass(frozen=True)
class ToChoose:
    text: str  # the place as the rider wrote it
    results: list[Result]


@dataclass(frozen=True)
class Pick:
    choice: int | None
    question: str | None


def _result(item: dict, lang: str) -> Result:
    en = lang == "en"
    if item["kind"] == "town":
        name = (item.get("name_en") if en else None) or item["name_he"]
        return Result("town", name, None, None, item["lat"], item["lon"], None)
    if item["kind"] == "stop":
        name = (item.get("name_en") if en else None) or item["name_he"]
        town = (item.get("city_en") if en else None) or item.get("city_he")
        if town and town not in name:
            name = f"{name}, {town}"
        return Result("stop", name, town, None, item["lat"], item["lon"], item.get("code"))
    # Nominatim's display name runs down to the district and country: keep the first two.
    name = ", ".join(part.strip() for part in item["name"].split(",")[:2])
    return Result("place", name, None, item.get("category"), item["lat"], item["lon"], None)


def results_of(items: list[dict], lang: str) -> list[Result]:
    """transit's items in its order; one entry per name and position (two sides of a road
    with one name and one point, or a result found twice)."""
    return merged([], [_result(item, lang) for item in items])


def _key(r: Result) -> tuple:
    return (r.name, round(r.lat, 5), round(r.lon, 5))


def merged(first: list[Result], second: list[Result]) -> list[Result]:
    """`first`, then what `second` adds (a result in both appears once, where it was)."""
    seen = {_key(r) for r in first}
    return first + [r for r in second if _key(r) not in seen and not seen.add(_key(r))]


def km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Great-circle distance (haversine)."""
    (lat1, lon1), (lat2, lon2) = (tuple(map(math.radians, p)) for p in (a, b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * EARTH_KM * math.asin(math.sqrt(h))


def _shown(n: int, r: Result, rider: tuple[float, float] | None) -> dict:
    shown: dict[str, Any] = {"n": n, "kind": r.kind, "name": r.name}
    if r.town:
        shown["town"] = r.town
    if r.category:
        shown["category"] = r.category
    shown["km_from_rider"] = None if rider is None else round(km(rider, (r.lat, r.lon)), 1)
    return shown


def model_input(
    *,
    message: str,
    ends: dict[str, ToChoose | str],
    rider: tuple[float, float] | None,
    question: str | None = None,
    answer: str | None = None,
) -> dict:
    """The user turn of `choose_places`: each end to choose with its numbered results,
    the others by name only, as context."""
    sent: dict[str, Any] = {"message": message}
    for end, value in ends.items():
        if isinstance(value, ToChoose):
            results = [_shown(n, r, rider) for n, r in enumerate(value.results)]
            sent[end] = {"text": value.text, "results": results}
        else:
            sent[end] = {"name": value}
    if question is not None:
        sent["question"], sent["answer"] = question, answer
    return sent


def schema(ends: list[str], *, may_ask: bool) -> dict:
    """The answer's JSON schema: per end a choice, or (first time only) a question."""
    if may_ask:
        end = {
            "type": "object",
            "additionalProperties": False,
            "required": ["choice", "question"],
            "properties": {
                "choice": {"type": ["integer", "null"]},
                "question": {"type": ["string", "null"]},
            },
        }
    else:
        end = {
            "type": "object",
            "additionalProperties": False,
            "required": ["choice"],
            "properties": {"choice": {"type": "integer"}},
        }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": list(ends),
        "properties": dict.fromkeys(ends, end),
    }


def _usable_question(question: Any, max_chars: int) -> str | None:
    """One short sentence with no numbers: numbers in a reply must come from a tool."""
    if not isinstance(question, str):
        return None
    question = question.strip()
    if not question or len(question) > max_chars or re.search(r"\d", question):
        return None
    return question


def checked(
    raw: Any, ends: dict[str, list[Result]], *, may_ask: bool, max_chars: int
) -> dict[str, Pick]:
    """Per end to choose: a choice within its results, or (may_ask) a usable question;
    anything else takes the first result. Ends we didn't ask about are ignored."""
    raw = raw if isinstance(raw, dict) else {}
    picks: dict[str, Pick] = {}
    for end, results in ends.items():
        answer = raw.get(end)
        answer = answer if isinstance(answer, dict) else {}
        choice = answer.get("choice")
        question = _usable_question(answer.get("question"), max_chars) if may_ask else None
        if type(choice) is int and 0 <= choice < len(results):
            picks[end] = Pick(choice, None)
        elif question:
            picks[end] = Pick(None, question)
        else:
            picks[end] = Pick(0, None)
    return picks
