import { createServer } from "node:http";

const backend = process.env.UNDERCOVER_BACKEND ?? "http://127.0.0.1:8100";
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

async function backendPost(path, body) {
  const reply = await fetch(`${backend}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return { status: reply.status, body: await reply.json() };
}

async function recordStart(request, response, kind) {
  const body = JSON.parse(await readBody(request));
  starts.push({ kind, ...body });
  send(response, 202, { run_id: `RUN-e2e-${kind}` });
}

async function recordRoundStart(request, response) {
  const body = JSON.parse(await readBody(request));
  starts.push({ kind: "round", ...body });
  const created = await backendPost("/api/rounds/service", {
    thread_id: `round-e2e-${String(Date.now())}`,
    started_by: body.handler_name,
  });
  send(response, created.status, { round_id: created.body.round_id });
}

async function recordRoundDecision(request, response, roundId) {
  const body = JSON.parse(await readBody(request));
  starts.push({ kind: "round-decision", round_id: roundId, ...body });
  const recorded = await backendPost(
    `/api/rounds/service/${roundId}/approval`,
    {
      proposal_kind: body.kind,
      decision: body.decision,
      reason: body.reason,
      handler_id: body.handler_id,
      handler_name: body.handler_name,
    },
  );
  if (recorded.status >= 400) {
    send(response, recorded.status, recorded.body);
    return;
  }
  send(response, 202, { round_id: roundId });
}

async function recordRoundStop(response, roundId) {
  send(response, 200, { round_id: roundId, status: "stopping" });
}

const gets = {
  "/calls": (response) => send(response, 200, calls),
  "/starts": (response) => send(response, 200, starts),
  "/health": (response) => send(response, 200, { status: "ok" }),
};

async function roundDecisionRoute(url, request, response) {
  const match = /^\/rounds\/([^/]+)\/decisions$/.exec(url);
  if (!match?.[1]) return false;
  await recordRoundDecision(request, response, match[1]);
  return true;
}

async function roundStopRoute(url, response) {
  const match = /^\/rounds\/([^/]+)\/stop$/.exec(url);
  if (!match?.[1]) return false;
  await recordRoundStop(response, match[1]);
  return true;
}

async function postRoute(url, request, response) {
  if (url.startsWith("/claims/") && url.endsWith("/resume")) {
    const claimId = decodeURIComponent(url.split("/")[2] ?? "");
    calls.push(claimId);
    send(response, 202, { claim_id: claimId, status: "resuming" });
    return;
  }
  if (url === "/rounds") {
    await recordRoundStart(request, response);
    return;
  }
  if (await roundDecisionRoute(url, request, response)) return;
  if (await roundStopRoute(url, response)) return;
  if (url === "/dispatches") {
    await recordStart(request, response, "dispatch");
    return;
  }
  if (url === "/evaluations") {
    await recordStart(request, response, "evaluation");
    return;
  }
  send(response, 404, { detail: "Not found" });
}

const server = createServer(async (request, response) => {
  const url = request.url ?? "/";
  if (request.method === "POST") {
    await postRoute(url, request, response);
    return;
  }
  const get = request.method === "GET" ? gets[url] : undefined;
  if (get) {
    get(response);
    return;
  }
  send(response, 404, { detail: "Not found" });
});

server.listen(8003, "127.0.0.1");
