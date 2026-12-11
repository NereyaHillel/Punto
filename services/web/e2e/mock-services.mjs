// transit and the assistant, as the Playwright tests need them (no real service, no network).
// One port answers both: web's TRANSIT_URL and ASSISTANT_URL point here.
// POST /__fail toggles journey trackings failing (the "no update since" test).
import { readFileSync } from "node:fs";
import { createServer } from "node:http";

const fixture = (name) => JSON.parse(readFileSync(new URL(`./fixtures/${name}.json`, import.meta.url), "utf8"));
const PORT = Number(process.env.MOCK_PORT ?? 4010);
let failTrackings = false;

const json = (res, status, body, type = "application/json") => {
  res.writeHead(status, { "content-type": type });
  res.end(JSON.stringify(body));
};
const sse = (res, events) => {
  res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
  for (const [name, data] of events) res.write(`event: ${name}\ndata: ${JSON.stringify(data)}\n\n`);
  res.end();
};
const body = (req) =>
  new Promise((resolve) => {
    let text = "";
    req.on("data", (chunk) => (text += chunk));
    req.on("end", () => resolve(text ? JSON.parse(text) : {}));
  });

createServer(async (req, res) => {
  const url = new URL(req.url, "http://mock");
  const path = url.pathname;
  if (req.method === "POST" && path === "/__fail") {
    failTrackings = (await body(req)).fail === true;
    return json(res, 200, { failTrackings });
  }
  if (req.method === "POST" && path === "/v1/chat") {
    const sent = await body(req);
    const turns = fixture("assistant-turns");
    if (!sent.action) return sse(res, turns.confirm);
    // Gate 2: the assistant approves the start (the bus is catchable in the fixtures).
    if (sent.action.type === "start_trip")
      return sse(res, [["conversation", { conversation_id: "c1" }], ["trip_started", { option_id: sent.action.option_id }], ["done", {}]]);
    if (sent.action.type === "end") return sse(res, [["conversation", { conversation_id: "c1" }], ["done", {}]]);
    return sse(res, sent.action.type === "replan" ? turns.replan : turns.options);
  }
  if (req.method === "POST" && path === "/v1/journey-checks") return json(res, 200, fixture("journey-check"));
  if (req.method === "POST" && path === "/v1/journey-trackings") {
    if (failTrackings) return json(res, 503, { type: "about:blank", title: "Unavailable", status: 503, code: "UNAVAILABLE" }, "application/problem+json");
    return json(res, 200, fixture("journey-tracking"));
  }
  if (req.method === "GET" && /^\/v1\/trips\/[^/]+\/shape$/.test(path)) {
    const shapes = fixture("shapes");
    const id = path.split("/")[3];
    return json(res, 200, { trip: { id }, source: "road", points: shapes[id] ?? [] });
  }
  if (req.method === "GET" && path === "/v1/reliability")
    return json(res, 200, { status: "ready", retry_after_s: null, selected: { on_time_pct: 78, median_delay_min: 2, p90_delay_min: 6, n_buses: 40 } });
  json(res, 404, { type: "about:blank", title: "Not Found", status: 404, code: "NOT_FOUND" }, "application/problem+json");
}).listen(PORT, "127.0.0.1", () => console.log(`mock services on ${PORT}`));
