"""Every sentence with a number, a time or a line in it, and the cards' fixed sentences.
The model never writes these: it places them in its reply by their marker (check.py), and
their values come from transit's answers."""

SENTENCES: dict[str, dict[str, str]] = {
    # A route with changes (transfers-chat design §1): the verdict, then the deciding fact.
    "explain_route": {"en": "With {lines}: {verdict}.", "he": "עם {lines}: {verdict}."},
    "trust_green": {"en": "you can count on it", "he": "אפשר לסמוך"},
    "trust_orange": {"en": "it should work, but take care", "he": "כדאי לשים לב"},
    "trust_red": {"en": "don't count on it", "he": "לא כדאי לסמוך"},
    "reason_change_tight": {
        "en": (
            "The change at {stop} is tight: line {line} is sometimes "
            "{delay} minutes late, and you have {slack}."
        ),
        "he": "חיבור צפוף ב{stop}: קו {line} מאחר לפעמים {delay} דק', יש לכם {slack}.",
    },
    "reason_change_tight_default": {
        "en": "The change at {stop} is tight: you have {slack} minutes.",
        "he": "חיבור צפוף ב{stop}: יש לכם {slack} דק'.",
    },
    "reason_change_miss": {
        "en": (
            "You will likely miss the change at {stop}: line {line} is "
            "usually {delay} minutes late, and you have {slack}."
        ),
        "he": (
            "כנראה תפספסו את ההחלפה ב{stop}: קו {line} מאחר בדרך כלל {delay} דק', יש לכם {slack}."
        ),
    },
    "reason_change_broken": {
        "en": "The change at {stop} won't work: line {line} is running late.",
        "he": "ההחלפה ב{stop} כבר לא תצליח: קו {line} מאחר.",
    },
    "reason_line": {
        "en": "Line {line} is on time {pct}% of trips at {stop}.",
        "he": "קו {line} בזמן ב-{pct}% מהנסיעות ב{stop}.",
    },
    "reason_line_varies": {
        "en": "Line {line}'s arrival times at {stop} vary from trip to trip.",
        "he": "זמני ההגעה של קו {line} בתחנה {stop} משתנים מנסיעה לנסיעה.",
    },
    "reason_bus_far": {
        "en": (
            "The first bus is still far away. Its time will be more accurate as it gets closer."
        ),
        "he": "האוטובוס הראשון עוד רחוק. הזמן יהיה מדויק יותר כשיתקרב.",
    },
    "reason_gps_old": {
        "en": "The first bus was last seen {age} minutes ago.",
        "he": "האוטובוס הראשון נראה לאחרונה לפני {age} דק'.",
    },
    "reason_gps_none": {
        "en": "The first bus hasn't been seen on the road yet.",
        "he": "האוטובוס הראשון עוד לא נראה בדרך.",
    },
    "reason_missing": {
        "en": "The first bus should be on its way but isn't seen.",
        "he": "האוטובוס הראשון היה אמור כבר לנסוע, אבל הוא לא נראה.",
    },
    "reason_live_unavailable": {
        "en": "Live bus data is unavailable right now.",
        "he": "נתוני זמן אמת לא זמינים כרגע.",
    },
    "reason_no_history": {
        "en": "There are no figures yet for line {line} at {stop}.",
        "he": "אין עדיין נתונים לקו {line} ב{stop}.",
    },
    "as_planned": {"en": "As planned:", "he": "לפי התכנון:"},
    "off_topic": {
        "en": "I can help with bus trips",
        "he": "אני יכול לעזור בנסיעות באוטובוס",
    },
    "confirm": {
        "en": "Are these the places? Confirm on the map.",
        "he": "אלו המקומות? אשרו על המפה.",
    },
    "start_old": {
        "en": "That option isn't shown any more. Pick one from the latest list.",
        "he": "האפשרות הזאת כבר לא מוצגת. בחרו מהרשימה האחרונה.",
    },
    "start_as_planned": {
        "en": "Live bus data isn't available right now, so the trip starts on the planned times.",
        "he": "אין כרגע נתונים חיים על האוטובוסים, אז הנסיעה מתחילה לפי הזמנים המתוכננים.",
    },
    "start_gone": {
        "en": "That bus has left or the change won't work any more. Here are fresh options.",
        "he": "האוטובוס הזה כבר יצא או שההחלפה כבר לא תעבוד. הנה אפשרויות מעודכנות.",
    },
    "options_one": {
        "en": "I found one option: {lines}, leave at {time}.",
        "he": "מצאתי אפשרות אחת: {lines}, יציאה ב-{time}.",
    },
    "options_many": {
        "en": "I found {count} options. The first: {lines}, leave at {time}.",
        "he": "מצאתי {count} אפשרויות. הראשונה: {lines}, יציאה ב-{time}.",
    },
    "walk_only": {
        "en": "Walking is fastest: about {minutes} minutes.",
        "he": "הכי מהיר ללכת: בערך {minutes} דקות.",
    },
    "by_bus_ok": {"en": "OK, by bus.", "he": "בסדר, באוטובוס."},
    "replan_same_origin": {
        "en": "Planning again from your starting point, leaving now.",
        "he": "מתכננים מחדש מנקודת היציאה, מעכשיו.",
    },
    "replan_ok": {
        "en": "Planning again from where you are.",
        "he": "מתכננים מחדש מהמקום שלכם.",
    },
    "walk_too": {
        "en": "You can also walk: about {minutes} minutes.",
        "he": "אפשר גם ללכת ברגל: בערך {minutes} דקות.",
    },
    "no_service": {
        "en": "No service at that time. The next departure: {lines} on {date} at {time}.",
        "he": "אין שירות בשעה הזו. היציאה הבאה: {lines} ב-{date} בשעה {time}.",
    },
    "no_route": {
        "en": (
            "I found no bus for this trip, even with changes. Try "
            'another time, or say "more walking".'
        ),
        "he": 'לא מצאתי אוטובוס לנסיעה הזו, גם עם החלפות. נסו שעה אחרת, או כתבו "אפשר ללכת יותר".',
    },
    "cant_plan": {
        "en": "I couldn't plan that. Trips can be planned inside Israel, from now to 7 days ahead.",
        "he": "לא הצלחתי לתכנן. אפשר לתכנן נסיעות בתוך ישראל, מעכשיו ועד 7 ימים קדימה.",
    },
    "model_down": {
        "en": "The chat is unavailable right now. Please try again.",
        "he": "הצ'אט לא זמין כרגע. נסו שוב.",
    },
    "transit_down": {
        "en": "Bus data is unavailable right now. Please try again.",
        "he": "נתוני האוטובוסים לא זמינים כרגע. נסו שוב.",
    },
    "transit_loading": {
        "en": "Punto has just started and is loading the timetable. Please try again in a minute.",
        "he": "פונטו רק עלה וטוען את לוח הזמנים. נסו שוב בעוד דקה.",
    },
    "my_location": {"en": "My location", "he": "המיקום שלי"},
    "no_answer": {
        "en": "I couldn't answer that. Could you put it another way?",
        "he": "לא הצלחתי לענות על זה. אפשר לנסח אחרת?",
    },
    # The ready sentences of the route cards and of check_route.
    "route": {
        "en": "Option {n}: {lines}, leave at {leave}, arrive at {arrive}.",
        "he": "אפשרות {n}: {lines}, יציאה ב-{leave}, הגעה ב-{arrive}.",
    },
    "bus_expected": {
        "en": "Line {line} is expected at {stop} at {time}.",
        "he": "קו {line} צפוי ב{stop} ב-{time}.",
    },
    "bus_planned": {
        "en": "Line {line} is planned at {stop} at {time}.",
        "he": "קו {line} מתוכנן ב{stop} ב-{time}.",
    },
    "usually_late": {
        "en": "Line {line} is usually {typical} minutes late there, and {bad} on a bad day.",
        "he": "קו {line} מאחר שם בדרך כלל {typical} דק', וביום רע {bad}.",
    },
    "change": {
        "en": "You have {slack} minutes to change at {stop}.",
        "he": "יש לכם {slack} דק' להחלפה ב{stop}.",
    },
    "change_fallback": {
        "en": "If you miss the change at {stop}, the next bus comes {next} minutes later.",
        "he": "אם תפספסו את ההחלפה ב{stop}, האוטובוס הבא מגיע {next} דק' אחר כך.",
    },
    "line_not_shown": {
        "en": "I can only explain buses I've shown, and line {line} isn't one of them.",
        "he": "אני יכול להסביר רק אוטובוסים שהצגתי, וקו {line} לא ביניהם.",
    },
    "explain_no_figures": {
        "en": "There are no on-time figures for it yet.",
        "he": "אין עדיין נתוני דיוק עבורו.",
    },
    "explain_passed": {
        "en": "Line {line}'s bus has probably already passed your stop, around {time}.",
        "he": "כנראה שהאוטובוס של קו {line} כבר עבר את התחנה שלכם, בערך ב-{time}.",
    },
    "explain_maybe_passed": {
        "en": "Line {line}'s bus was expected at your stop around {time} and may already "
        "have passed.",
        "he": "האוטובוס של קו {line} היה צפוי בתחנה שלכם בערך ב-{time}, וייתכן שכבר עבר.",
    },
    "explain_next": {"en": "The next one is expected at {time}.", "he": "הבא צפוי ב-{time}."},
    "explain_history": {
        "en": "At this stop it is on time {pct}% of the time.",
        "he": "בתחנה הזו הוא בזמן ב-{pct}% מהמקרים.",
    },
    "explain_not_yet": {
        "en": "Line {line}'s bus isn't in the next arrivals, so it has no colour.",
        "he": "האוטובוס של קו {line} לא מופיע בהגעות הקרובות, ולכן אין לו צבע.",
    },
}


def say(key: str, lang: str, **values) -> str:
    return SENTENCES[key][lang].format(**values)


def lines_text(lines: list[str], lang: str) -> str:
    """The lines of a journey in order: "קו 173 ואז קו 444" / "line 173, then line 444"."""
    if lang == "en":
        return ", then ".join(f"line {line}" for line in lines)
    return " ואז ".join(f"קו {line}" for line in lines)
