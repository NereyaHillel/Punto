# The chat graph

One LangGraph run per conversation, from the rider's first message until they arrive, or ask for a fresh start ([design](superpowers/specs/2026-12-11-chat-graph-design.md)).

```mermaid
flowchart TD
    msg([Rider message]) --> understand{"understand<br/>the model reads it,<br/>code picks the path"}

    understand -- "something missing:<br/>asks for it" --> reply([Reply to the rider])

    understand -- "a question about a bus,<br/>or a place to find" --> agent{{"agent<br/>code calls the tools,<br/>the model answers or picks a place"}}
    agent -- "an answer,<br/>or not sure: asks" --> reply
    agent -- "picked a place" --> wait_places[/"wait_places<br/>gate: confirm the places"/]

    wait_places -- "yes" --> plan["plan<br/>plan_journey"]
    understand -- "less walking, later" --> plan
    plan --> wait_choice[/"wait_choice<br/>gate: Start, then check_journey"/]
    wait_choice -- "bus gone" --> plan
    wait_choice -- "catchable" --> wait_riding[/"wait_riding<br/>pause while riding"/]
    wait_riding -- "missed the bus" --> plan
    wait_riding -- "arrived" --> done([Conversation ends])

    wait_places & wait_choice & wait_riding -. "rider types" .-> understand
    understand <-.-> memory[("CONVERSATION<br/>(checkpointer, 1 h)")]

    classDef code fill:#eceff1,stroke:#607d8b
    classDef llm fill:#e3f2fd,stroke:#1e88e5
    classDef human fill:#fff3e0,stroke:#fb8c00
    class plan code
    class understand,agent llm
    class wait_places,wait_choice,wait_riding human
```

- **Blue:** the model. **Grey:** code and transit's tools. **Orange:** the chat pauses for the rider; a *gate* goes on only with the rider's yes for exactly what is shown.
- **Reply to the rider** ends the turn; the rider's next message comes in at the top. **Dashed:** the rider types at a pause instead of tapping.
- **End:** the rider arrives, or taps "שיחה חדשה" at any pause (a fresh start). Either way the conversation is deleted.

## Each box in the code

All in `services/assistant/src/assistant/graph.py`:

| Box | Graph nodes | Called |
|---|---|---|
| understand | `understand` | model `understand` |
| Reply to the rider | `ask`, `wait_rider` (the next message comes back in at the top) | nothing (a fixed sentence) |
| agent | `explain`, `find_places`, `choose_places` | a question: `check_journey`, `stop_reliability`, `next_buses`, model `explain`; a place: `find_place`, model `choose_places` |
| wait_places | `wait_places` | nothing |
| plan | `plan` | `plan_journey` |
| wait_choice | `wait_choice`, `check_start`, `start` | `check_journey` |
| wait_riding | `wait_riding` | nothing |
