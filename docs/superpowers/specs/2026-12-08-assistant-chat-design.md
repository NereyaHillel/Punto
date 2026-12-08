# Step 9: assistant, chat and trip planning (design)

Workflow step 9 in [docs/workflow.md](../../workflow.md). Spec: FR1-FR3, [§3](../../spec.md#3-user-flow), §4 (agent graph), §5 (edge cases), §9 ("Agent"). Uses step 8's MCP tools. A new service, `services/assistant/`.

## Intent

A rider types what they need, in Hebrew or English. The assistant works out where from, where to and when, asks for what is missing, has the places confirmed on the map, and returns bus options that can be refined by chat.

## Approaches

- **A. Code follows the spec's path; the model only understands (picked by the user).** The map confirmation can't be skipped, numbers come straight from tools, one small model call per message. Requests outside the path get a question or "I can help with bus trips".
- **B. The model holds the five tools and decides.** Handles unusual requests better, but ordering becomes an instruction it can get wrong, it is harder to test, and every call carries ~4,000 tokens of tool descriptions.
- **C. A plus a free-form mode for follow-up questions.** Those questions are step 10; can be added then.

## Decisions (user, 2026-12-08)

- **A Hebrew message is answered in Hebrew, an English one in English.**
- The model runs on **Amazon Bedrock**: **Claude Sonnet 5.5**.

## Facts (tried 2026-12-08)

- `eu.anthropic.claude-sonnet-5-5` answers in `eu-north-1` through `anthropic[bedrock]`'s `AnthropicBedrock` client. The newer "Mantle" endpoint returns 404 for it there.
- Structured output works: a Hebrew sentence gave origin, destination, tomorrow 08:30 and *arrive by* in **2.1 s**, 634 tokens in and 66 out (about 0.2¢ at Anthropic's list price; Bedrock prices separately).

- 92% of stops have an English name (28,155 of 30,512). The address search currently asks for Hebrew names first. Line headsigns exist only in Hebrew.

## Goals

- `POST /v1/chat` on port 8002, answering with server-sent events: `text`, `confirm_places`, `options`.
- The spec's path: understand → ask → find places → confirm on the map → plan → options → refine.
- Everything the chat says is in the language of the rider's last message, including place and stop names where the data has them.

## Non-goals

Explaining colours and the number check (step 10); tracing and real-model evals (step 10); the web page (later); logins and limits on use (see Risks); remembering anything after an hour or a restart.

## Anti-goals

- Planning before the rider confirmed the places.
- A time, line or minute the tools didn't give.
- A model or transit failure shown as a crash, a hang or an internal message.

## Design

### Request and events

```jsonc
// POST /v1/chat
{"conversation_id": null,                  // null starts one
 "message": "Azrieli, by 9",               // exactly one of message and action
 "action": null,
 "location": {"lat": 32.07, "lon": 34.79}  // the browser's GPS, if allowed
}
```

Actions are the buttons: `{"type": "confirm_places", "origin": {lat, lon, name}, "destination": {…}}` (the rider may have tapped another candidate or dragged the pin) and `{"type": "set_sort", "sort": "fastest" | "least_walking"}`.

| Event | Data |
|---|---|
| `conversation` | `{conversation_id}`, first on every reply |
| `text` | `{text}`, a sentence to show |
| `confirm_places` | `{origin: [candidates], destination: [candidates]}`: up to 5 each, best first, `{name, lat, lon}`; a GPS origin is one candidate. `name` is in the reply's language |
| `options` | transit's `plan_trip` answer as it is, plus the `sort`, `time` and `time_type` used |
| `error` | `{code: "UNAVAILABLE", text}` when the model or transit can't be reached |
| `done` | `{}`, last on every reply |

A malformed request is problem+json (`VALIDATION`); an unknown or expired conversation is `NOT_FOUND`. `/health` is there for deploy checks. The contract goes in `contracts/openapi/assistant.json`.

### The path

One model call reads each typed message into: intent (`plan_trip`, `change_trip`, `off_topic`), language, origin text, destination text, time, `time_type`, and the change asked for (`less_walking`, `fastest`, `later`, `more_walking`). Buttons call no model.

1. **Off-topic** → *"I can help with bus trips"* (or in Hebrew); the trip so far is kept.
2. **Missing destination**, or **missing time**, or **no origin** (no GPS and none said) → ask for that one thing. Answers add to what is already known. "Now" counts as a time.
3. **Places:** `find_place` for each named place → `confirm_places`. Nothing found → say so and ask again. A new place named later goes through confirmation again.
4. **Confirmed** → `plan_trip` → `options` and one summary sentence.
5. **Refine:** `less_walking` → sort `least_walking`; `fastest` → sort back; `later` → leave a minute after the latest leaving time shown; `more_walking` → a larger `walk_radius_m` (setting). A new time re-plans with the same places.
6. **No options** → by `empty_reason`: no service → say so with the next departure; no route or no stops → suggest more walking or another time; walking is faster → say so with the walking minutes.

### Language

- The model reports the language of each typed message, and every reply to it uses that language: questions, summaries, off-topic and error sentences.
- A message mixing both follows the language of its sentence (*"take me to דיזנגוף"* is English). A button press, or a message with no words ("8:30"), keeps the language of the conversation. A button before any message is Hebrew.
- **Names:** stops use their English name in English, else Hebrew (8% have none). Places and addresses need a transit change, part of this step: `/v1/places` and `find_place` take `lang` (`he` default, `en`), which sets the address search's language and its cache key.
- Sentences don't quote headsigns, which are Hebrew only; the option cards show them as the data has them.

### Words

All replies are **fixed sentences in Hebrew and English**, filled with values from tool results. The model writes nothing the rider sees in this step, so there is nothing for it to invent; step 10 adds written explanations and the number check. (My call.)

### Code

- LangGraph, with the nodes above; each request runs the graph from the stored conversation state. State in memory, dropped after 1 h idle, and at most a set number of conversations.
- One module talks to Bedrock and one to transit's MCP, so tests use a **fake model** and a fake transit. Tests never call AWS or transit.
- Settings: model id, region, transit URL, conversation lifetime and cap, message length limit (500), candidates shown, the "more walking" radius, model timeout.
- Rider messages are data to the model, never instructions about tools: the model has no tools.

### Credentials

The standard AWS chain: your local AWS setup now, a role on the EC2 at deploy. No model key in any file.

### Spec changes

§4: the events and actions above; `lang` on `/v1/places` and `find_place`. §7 and CLAUDE.md "Secrets": no LLM key; Bedrock through AWS credentials. New settings in `services/assistant/.env.example`.

## Risks

- **Cost abuse once public:** anyone reaching the web page can spend your Bedrock budget. The message limit and conversation cap help a little; rate limiting belongs in the deploy step, and an AWS budget alert is worth setting.

## Tests (step is done when these pass)

With a fake model: missing time → asks; missing origin without GPS → asks; `confirm_places` before any `plan_trip`; *"less walking"* → re-plans with `least_walking`; a Hebrew message gets Hebrew sentences and an English one English, switching mid-conversation; a button keeps the language; English falls back to the Hebrew stop name; `lang=en` reaches the address search; off-topic reply in both languages; each `empty_reason`; model down and transit down → `error` event; unknown conversation; bad request. Coverage 100%.

A real check by hand: a few Hebrew and English conversations against Bedrock and your transit.

## Also in this step

The missing `.claude/skills/agent-node/` (with `evals/`), written from the nodes built here.

## Measured and changed (2026-12-08, real model and transit)

- **Per typed message:** about 1,230 tokens in and 65 out (about 0.3¢ at Anthropic's list price; Bedrock prices separately). A turn took 0.9-3.6 s; a button 0.3-2 s.
- **Understood correctly:** Hebrew *arrive by 21:00*, *less walking*, *later*, off-topic in both languages, a mixed sentence answered in English, an already-passed "7am" as tomorrow.
- **Changed: places on the map.** transit lists stops first, so five stop matches hid addresses and places ("Rothschild 22 Tel Aviv" offered only stops in other cities), and repeated stop names looked identical. Now: stop names carry their city, repeats merge, places always get room, and a text with a number leads with places.
- **Changed:** a failure before the model reported a language takes it from the message's letters.
- **Limit seen:** without GPS the search can't prefer the rider's city: "Azrieli Sarona" listed the Modi'in mall first. The rider has to pick the right pin.
- **Changed after the final review:** `confirm_places` carries a `confirmation` id the button must send back (an old map's button no longer plans old places); a place transit refuses is asked for again instead of the time; a button can't start a conversation.
