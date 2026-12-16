import { createServer } from "node:http";

const calls = [];

const server = createServer((request, response) => {
  const url = request.url ?? "/";
  if (
    request.method === "POST" &&
    url.startsWith("/claims/") &&
    url.endsWith("/resume")
  ) {
    const claimId = decodeURIComponent(url.split("/")[2] ?? "");
    calls.push(claimId);
    response.writeHead(202, { "Content-Type": "application/json" });
    response.end(JSON.stringify({ claim_id: claimId, status: "resuming" }));
    return;
  }
  if (request.method === "GET" && url === "/calls") {
    response.writeHead(200, { "Content-Type": "application/json" });
    response.end(JSON.stringify(calls));
    return;
  }
  if (request.method === "GET" && url === "/health") {
    response.writeHead(200, { "Content-Type": "application/json" });
    response.end(JSON.stringify({ status: "ok" }));
    return;
  }
  response.writeHead(404, { "Content-Type": "application/json" });
  response.end(JSON.stringify({ detail: "Not found" }));
});

server.listen(8003, "127.0.0.1");
