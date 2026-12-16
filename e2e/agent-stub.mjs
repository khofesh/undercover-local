import { createServer } from "node:http";

const calls = [];
const starts = [];

function readBody(request) {
  return new Promise((resolve) => {
    const chunks = [];
    request.on("data", (chunk) => chunks.push(chunk));
    request.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
  });
}

function send(response, status, body) {
  response.writeHead(status, { "Content-Type": "application/json" });
  response.end(JSON.stringify(body));
}

async function recordStart(request, response, kind) {
  const body = JSON.parse(await readBody(request));
  starts.push({ kind, ...body });
  send(response, 202, { run_id: `RUN-e2e-${kind}` });
}

const posts = {
  "/dispatches": (request, response) =>
    recordStart(request, response, "dispatch"),
  "/evaluations": (request, response) =>
    recordStart(request, response, "evaluation"),
};

const gets = {
  "/calls": (response) => send(response, 200, calls),
  "/starts": (response) => send(response, 200, starts),
  "/health": (response) => send(response, 200, { status: "ok" }),
};

const server = createServer(async (request, response) => {
  const url = request.url ?? "/";
  if (request.method === "POST") {
    if (url.startsWith("/claims/") && url.endsWith("/resume")) {
      const claimId = decodeURIComponent(url.split("/")[2] ?? "");
      calls.push(claimId);
      send(response, 202, { claim_id: claimId, status: "resuming" });
      return;
    }
    const post = posts[url];
    if (post) {
      await post(request, response);
      return;
    }
  } else if (request.method === "GET") {
    const get = gets[url];
    if (get) {
      get(response);
      return;
    }
  }
  send(response, 404, { detail: "Not found" });
});

server.listen(8003, "127.0.0.1");
