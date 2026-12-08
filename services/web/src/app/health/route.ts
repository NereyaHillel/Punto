// The deploy check (deploy.yml); not versioned, like the services' /health.
export function GET(): Response {
  return Response.json({ status: "ok" });
}
