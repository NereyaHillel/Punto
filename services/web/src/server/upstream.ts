// The only code that talks to transit and assistant (spec §4: the browser calls only
// web). It forwards; it computes nothing.
import "server-only";

export type Service = "transit" | "assistant";
export type Code = "VALIDATION" | "NOT_FOUND" | "UNAVAILABLE";

const DEFAULTS = {
  transit: ["TRANSIT_URL", "http://127.0.0.1:8001"],
  assistant: ["ASSISTANT_URL", "http://127.0.0.1:8002"],
} as const;
const TITLES: Record<number, string> = {
  404: "Not Found",
  422: "Unprocessable Content",
  503: "Service Unavailable",
};
const PROBLEM = "application/problem+json";

export function problem(status: number, code: Code, detail: string, instance: string): Response {
  const body = { type: "about:blank", title: TITLES[status], status, detail, instance, code };
  return new Response(JSON.stringify(body), { status, headers: headers(PROBLEM) });
}

// Live bus data: no browser or proxy may keep an answer.
const headers = (type: string) => ({ "content-type": type, "cache-control": "no-store" });

/** "" or "?a=1&b=2" with only the named parameters: nothing else is passed on. */
export function pick(from: URLSearchParams, names: string[]): string {
  const kept = new URLSearchParams();
  for (const name of names) {
    const value = from.get(name);
    if (value) kept.set(name, value);
  }
  return kept.size ? `?${kept}` : "";
}

type Options = {
  instance: string; // the web path, for the problem's `instance`
  signal?: AbortSignal;
  method?: "GET" | "POST";
  body?: string;
  expects?: "application/json" | "text/event-stream";
};

/** The stream, failing if nothing arrives for `ms` (a stuck service would otherwise hold
 * the rider's connection for ever). */
function untilSilent(body: ReadableStream<Uint8Array>, ms: number, stop: () => void) {
  const reader = body.getReader();
  return new ReadableStream<Uint8Array>({
    async pull(controller) {
      let timer: ReturnType<typeof setTimeout> | undefined;
      const silence = new Promise<never>((_resolve, reject) => {
        timer = setTimeout(() => reject(new Error("silent for too long")), ms);
      });
      try {
        const { done, value } = await Promise.race([reader.read(), silence]);
        if (done) controller.close();
        else controller.enqueue(value);
      } catch (error) {
        stop();
        controller.error(error);
      } finally {
        clearTimeout(timer);
      }
    },
    cancel: (reason) => reader.cancel(reason),
  });
}

/** The service's answer as it is, if it is what was asked for, or its own problem+json.
 * Anything else (down, slow, stuck, a redirect, a web page) becomes UNAVAILABLE, with
 * nothing about the service in it. */
export async function forward(service: Service, path: string, options: Options): Promise<Response> {
  const [variable, fallback] = DEFAULTS[service];
  const url = `${process.env[variable] || fallback}${path}`;
  const expects = options.expects ?? "application/json";
  // For data the limit covers the whole answer; for a stream, its start, and then
  // each silence.
  const timeout = new AbortController();
  const limit = Number(process.env.UPSTREAM_TIMEOUT_MS) || 20_000;
  const timer = setTimeout(() => timeout.abort(), limit);
  const signal = options.signal
    ? AbortSignal.any([options.signal, timeout.signal])
    : timeout.signal;
  const unavailable = () =>
    problem(503, "UNAVAILABLE", `${service} is unavailable`, options.instance);
  try {
    const upstream = await fetch(url, {
      method: options.method ?? "GET",
      body: options.body,
      headers: options.body ? { "content-type": "application/json" } : undefined,
      cache: "no-store",
      redirect: "error",
      signal,
    });
    const type = upstream.headers.get("content-type") ?? "";
    const ownProblem = !upstream.ok && type.startsWith(PROBLEM);
    if (!ownProblem && !(upstream.ok && type.startsWith(expects))) {
      console.warn(`${service} answered ${upstream.status} ${type} for ${path.split("?")[0]}`);
      void upstream.body?.cancel();
      return unavailable();
    }
    let body: BodyInit | null = null;
    if (upstream.body && type.startsWith("text/event-stream")) {
      const idle = Number(process.env.CHAT_IDLE_TIMEOUT_MS) || 60_000;
      body = untilSilent(upstream.body, idle, () => timeout.abort());
    } else {
      body = await upstream.arrayBuffer(); // within the same time limit
    }
    return new Response(body, { status: upstream.status, headers: headers(type) });
  } catch (error) {
    console.warn(`${service} unreachable: ${(error as Error).name}`);
    return unavailable();
  } finally {
    clearTimeout(timer);
  }
}
