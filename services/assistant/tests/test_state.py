from assistant.state import ConversationStore


class Clock:
    t = 1000.0

    def __call__(self) -> float:
        return self.t


def store(**kwargs):
    clock = Clock()
    return ConversationStore(**{"ttl_s": 3600, "cap": 10, **kwargs}, clock=clock), clock


def test_ids_are_unguessable_and_differ():
    s, _ = store()
    a, b = s.create(), s.create()
    assert a.id != b.id and len(a.id) >= 32
    assert s.get(a.id) is a
    assert (a.lang, a.asked, a.trip.sort, a.trip.time_type) == ("he", None, "fastest", "depart_at")


def test_unknown_is_none():
    s, _ = store()
    assert s.get("nope") is None


def test_idle_expires_and_use_renews():
    s, clock = store()
    c = s.create()
    clock.t += 3599
    assert s.get(c.id) is c
    clock.t += 3599
    assert s.get(c.id) is c  # renewed by the previous use
    clock.t += 3600
    assert s.get(c.id) is None


def test_cap_drops_the_least_recently_used():
    s, _ = store(cap=2)
    a, b = s.create(), s.create()
    s.get(a.id)
    c = s.create()
    assert s.get(b.id) is None
    assert s.get(a.id) is a and s.get(c.id) is c


def test_a_trip_does_not_prefer_the_bus_until_asked():
    from assistant.state import Trip

    assert Trip().prefers_bus is False


def test_a_shown_journey_gives_check_journey_its_legs():
    from samples import JOURNEY

    assert JOURNEY.leg_refs() == [
        {
            "trip_id": "T173",
            "service_date": "2026-12-09",
            "line_ref": 173,
            "board_code": 39781,
            "alight_code": 35537,
            "board_index": 0,
            "alight_index": 4,
        },
        {
            "trip_id": "T444",
            "service_date": "2026-12-09",
            "line_ref": 444,
            "board_code": 35526,
            "alight_code": 40001,
            "board_index": 2,
            "alight_index": 9,
        },
    ]
