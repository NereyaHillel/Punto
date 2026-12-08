"""Every sentence the rider sees. The model writes none of them (step 9 design), so no
time or line can be invented: the values come from transit's answers."""

SENTENCES: dict[str, dict[str, str]] = {
    "off_topic": {
        "en": "I can help with bus trips",
        "he": "אני יכול לעזור בנסיעות באוטובוס",
    },
    "ask_destination": {"en": "Where do you want to go?", "he": "לאן תרצו להגיע?"},
    "ask_origin": {"en": "Where are you starting from?", "he": "מאיפה יוצאים?"},
    "ask_time": {
        "en": 'When? You can say "now", "leave at 8" or "be there by 9".',
        "he": 'מתי? אפשר לכתוב "עכשיו", "לצאת ב-8" או "להגיע עד 9".',
    },
    "confirm": {
        "en": "Are these the places? Confirm on the map.",
        "he": "אלו המקומות? אשרו על המפה.",
    },
    "not_found": {
        "en": 'I couldn\'t find "{place}". Where did you mean?',
        "he": 'לא מצאתי את "{place}". לאן התכוונתם?',
    },
    "options_one": {
        "en": "I found one option: line {line}, leave at {time}.",
        "he": "מצאתי אפשרות אחת: קו {line}, יציאה ב-{time}.",
    },
    "options_many": {
        "en": "I found {count} options. The first is line {line}, leave at {time}.",
        "he": "מצאתי {count} אפשרויות. הראשונה: קו {line}, יציאה ב-{time}.",
    },
    "walk_faster": {
        "en": "Walking is faster: about {minutes} minutes.",
        "he": "מהר יותר ללכת ברגל: בערך {minutes} דקות.",
    },
    "no_service": {
        "en": "No service at that time. The next departure is line {line} on {date} at {time}.",
        "he": "אין שירות בשעה הזו. היציאה הבאה: קו {line} ב-{date} בשעה {time}.",
    },
    "no_route": {
        "en": 'I found no direct bus. Try another time, or say "more walking".',
        "he": 'לא מצאתי אוטובוס ישיר. נסו שעה אחרת, או כתבו "אפשר ללכת יותר".',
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
    "my_location": {"en": "My location", "he": "המיקום שלי"},
    # Questions about a shown bus. The fixed explanation states facts and thresholds; it
    # doesn't judge them, so transit's colour rule is not copied here.
    "plan_first": {
        "en": "Plan a trip first, then ask me about one of the buses.",
        "he": "תכננו קודם נסיעה, ואז שאלו אותי על אחד האוטובוסים.",
    },
    "line_not_shown": {
        "en": "I can only explain buses I've shown, and line {line} isn't one of them.",
        "he": "אני יכול להסביר רק אוטובוסים שהצגתי, וקו {line} לא ביניהם.",
    },
    "explain_colour": {"en": "Line {line} is {colour}.", "he": "קו {line} מסומן ב{colour}."},
    "colour_green": {"en": "green", "he": "ירוק"},
    "colour_orange": {"en": "orange", "he": "כתום"},
    "colour_red": {"en": "red", "he": "אדום"},
    "explain_gps": {
        "en": "Its GPS was seen {age} minutes ago (green needs {fresh} or less).",
        "he": "ה-GPS שלו נראה לפני {age} דקות (לירוק צריך {fresh} או פחות).",
    },
    "explain_no_gps": {"en": "There is no recent GPS for it.", "he": "אין לו GPS עדכני."},
    "explain_on_time": {
        "en": "At this stop it is on time {pct}% of the time (green needs {green}% or more).",
        "he": "בתחנה הזו הוא בזמן ב-{pct}% מהמקרים (לירוק צריך {green}% או יותר).",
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
