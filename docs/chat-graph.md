# The chat graph

One conversation is one LangGraph thread: an agent that loops with its tools, and two gates where only the rider can say yes. The model decides what to do; code decides what is allowed.

```mermaid
flowchart TD
    msg([Rider types a message]) --> agent

    subgraph loop ["AGENTIC LOOP: repeats until the model has what it needs"]
        agent{{"🤖 AGENT<br/>the model thinks and decides"}}
        tools[["🔧 TOOLS<br/>find_places · plan_trip<br/>check_route · open_route<br/>remember_next"]]
        agent == "calls a tool" ==> tools
        tools == "result" ==> agent
    end

    agent -- "replies, no card open" --> done([Wait for the next message])
    agent -- "replies, map card still open" --> places
    agent -- "replies, route cards still open" --> route
    tools -- "places need approval" --> places
    tools -- "same places already approved: routes are ready" --> route

    places{"✋ GATE 1<br/>approve the places"}
    route{"✋ GATE 2<br/>approve the route"}

    places -- "taps Confirm: code plans the routes" --> route
    places -- "types something" --> agent
    route -- "types something" --> agent
    route -- "taps Start, sort, by bus or missed the bus: code handles it" --> route
    route -- "arrived, taps Continue to the next destination" --> places

    classDef model fill:#1e88e5,stroke:#0d47a1,color:#fff
    classDef code fill:#cfd8dc,stroke:#455a64,color:#000
    classDef gate fill:#ffe0b2,stroke:#fb8c00,color:#000
    class agent model
    class tools code
    class places,route gate
```

Not drawn: if transit can't plan what the rider approved, the card closes, the rider is told, and the run ends until their next message.

## The nodes

All in `services/assistant/src/assistant/graph.py`:

| Node | What it is |
|---|---|
| `agent` | The only place the model runs (`model.py`). At most `agent_max_steps` (5) tool calls per message, then it must reply |
| `tools` | Runs the one tool the model called (`tools.py`). A card for the rider ends the turn |
| `approve_places` | Gate 1. `interrupt()` until the rider confirms this map card. Then code plans the routes |
| `approve_route` | Gate 2. `interrupt()` until the rider starts a route, which is checked live first. Stays open while they ride |

Taps never go through the model; it is told about them in its next turn. Typing at a gate goes to `agent`, and the card stays open unless a new one replaces it.

## The tools

| Tool | What it does |
|---|---|
| find_places | Searches towns, stops and addresses. The model picks a result by its id and never sees or writes coordinates |
| plan_trip | Plans a new trip or changes this one. Places the rider hasn't approved: the map card (gate 1). Otherwise the route cards |
| check_route | A shown route now, as ready sentences: its colour and why, when its bus is expected, reliability, the changes |
| open_route | Opens the card of the route the rider named. They still have to tap "התחלה" |
| remember_next | Remembers where the rider goes after this trip |

There is no tool that confirms places or starts a trip.

**What skips gate 1:** a change to a trip whose places were approved, and the rider's own position as the origin while they are riding ("I missed the bus").

## Numbers

The model never writes a number. Code writes every sentence that has one ("Line 40 is expected at Allenby at 14:10.") and gives it a marker; the model places the marker in its reply, and `check.py` puts the sentence in. So a real number can't end up on the wrong bus. A reply with a number of its own, an unknown marker, the wrong language or too much text is sent back once. After that the rider gets the ready sentences alone, or a fixed one.

The check can't tell when the model's own words are misleading.

## A stop on the way

"To Azrieli, but a coffee at Landwer first" is two ordinary trips. `remember_next` keeps Azrieli, and the first trip goes to Landwer. On arrival the conversation goes on, and the trip screen offers "להמשיך אל עזריאלי"; writing "I'm done" works too. The second trip is planned then, with live times, and Azrieli goes through gate 1 like any new place. Punto doesn't say in advance when the rider will reach Azrieli.

## Memory

LangGraph's in-memory checkpointer, deleted after `conversation_ttl_minutes` (4 hours) without a request, when the rider arrives with no next destination, or on "שיחה חדשה". It is 4 hours because riding and shopping send the assistant nothing. A restart of the service loses every conversation. After a failed turn, the conversation goes on from how the last good turn left it.
