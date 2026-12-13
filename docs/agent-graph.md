# The new chat graph (middle option)

Built, except the tools `stop_arrivals` and `nearby_stops`, which come next.

```mermaid
flowchart TD
    msg([Rider types a message]) --> agent

    subgraph loop ["AGENTIC LOOP: repeats until the model has what it needs"]
        agent{{"🤖 AGENT<br/>the model thinks and decides"}}
        tools[["🔧 TOOLS<br/>find_places · plan_trip<br/>check_route · open_route<br/>remember_next<br/>stop_arrivals · nearby_stops"]]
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

| Shape | What it is | LangGraph node |
|---|---|---|
| 🤖 Blue hexagon | The agent: the only place the model runs | `agent` |
| 🔧 Grey box with double sides | The tools: our code, run when the agent asks | `tools` |
| ✋ Orange diamond | A gate: the chat waits for the rider | `approve_places`, `approve_route` |
| Rounded | Start or end of a turn, not a node | |

The thick arrows are the agentic loop. After each tool result the model decides again: call another tool, or reply. It stops when the model replies, when a tool shows a card, or at a limit of about 5 tool calls per message.

Three steps are plain functions inside these nodes, so they are not drawn: planning the routes, the live check after Start, and filling numbers into the reply.

## The two gates

- **Gate 1, the places:** no routes are planned until the rider taps Confirm on the map card.
- **Gate 2, the route:** no trip starts until the rider taps Start on a route card, and code checks live that the bus can still be caught.
- At either gate the rider can type instead of tapping. The agent answers, and the card stays open unless a new one replaces it.

## A stop on the way

"Take me to Azrieli, but a coffee at Landwer first" is two ordinary trips:

1. The agent calls `remember_next` with Azrieli, then plans the trip to Landwer.
2. On arrival the conversation goes on, and the trip screen offers "Continue to Azrieli". Writing "I'm done" works too.
3. The second trip is planned then, with live times, and Azrieli goes through gate 1.

## How numbers stay correct

Example: the rider asks "when is the 40 coming?"

1. The model picks the arrivals tool.
2. Code gets the data and writes: "Line 40 comes in 5 minutes."
3. The model writes the rest and marks where that sentence goes: "Good news. **[sentence 1]** Want me to check the next one too?"
4. Code inserts the sentence, and the rider sees the full reply.

The model never types a number. If it does, code blocks the reply and asks it to try again. If that fails too, the rider gets only the ready sentences.
