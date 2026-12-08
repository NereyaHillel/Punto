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
}


def say(key: str, lang: str, **values) -> str:
    return SENTENCES[key][lang].format(**values)
