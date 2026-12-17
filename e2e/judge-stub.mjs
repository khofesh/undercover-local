import { createServer } from "node:http";

const calls = [];

function readBody(request) {
  return new Promise((resolve) => {
    const chunks = [];
    request.on("data", (chunk) => chunks.push(chunk));
    request.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
  });
}

function send(response, status, body) {
  const encoded = JSON.stringify(body);
  response.writeHead(status, {
    "Content-Type": "application/json",
    "Content-Length": Buffer.byteLength(encoded),
  });
  response.end(encoded);
}

const server = createServer(async (request, response) => {
  if (request.method === "POST" && request.url === "/api/alpha/decisions") {
    const body = JSON.parse(await readBody(request));
    calls.push(body);
    send(response, 200, {
      model: body.model,
      answers: {
        grade: {
          type: "score",
          score: 2.0,
          probabilities: { 0: 0.05, 1: 0.1, 2: 0.7, 3: 0.15 },
        },
        same_grounds: { type: "noul", noul: 0.8 },
        same_section: { type: "noul", noul: 0.6 },
      },
      usage: { input_tokens: 10, output_tokens: 2, cost: 0.0005 },
    });
    return;
  }
  if (request.method === "GET" && request.url === "/health") {
    send(response, 200, { status: "ok" });
    return;
  }
  if (request.method === "GET" && request.url === "/calls") {
    send(response, 200, calls);
    return;
  }
  send(response, 404, { detail: "Not found" });
});

server.listen(8004, "127.0.0.1");
