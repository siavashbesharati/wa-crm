import http from "node:http";
import pino from "pino";
import { api, type WaSessionInfo } from "./api-client.js";
import { config } from "./config.js";
import { claimAndSend } from "./outbound-worker.js";
import { startSession, type SessionHandle } from "./session.js";

const log = pino({ level: process.env.LOG_LEVEL || "info" });

const sessions = new Map<string, SessionHandle>();
const lastPairState = new Map<string, string>();
// startSession awaits connect(), so overlapping sync ticks could otherwise
// boot two sockets for the same account.
const starting = new Set<string>();

async function ensureSession(info: WaSessionInfo) {
  if (sessions.has(info.id) || starting.has(info.id)) return;
  starting.add(info.id);
  log.info({ accountId: info.id, label: info.label }, "starting session");
  try {
    const handle = await startSession(info.id);
    if (sessions.has(info.id)) {
      // Another tick finished first — drop the loser instead of keeping
      // two sockets on one account.
      await handle.stop();
      return;
    }
    sessions.set(info.id, handle);
  } finally {
    starting.delete(info.id);
  }
}

async function stopSession(accountId: string) {
  const s = sessions.get(accountId);
  if (!s) return;
  await s.stop();
  sessions.delete(accountId);
  lastPairState.delete(accountId);
  log.info({ accountId }, "session stopped");
}

async function syncSessions() {
  let list: WaSessionInfo[] = [];
  try {
    list = await api.listSessions();
  } catch (err) {
    log.warn({ err }, "listSessions failed — is API up?");
    return;
  }
  if (config.forceAccountId) {
    list = list.filter((s) => s.id === config.forceAccountId);
  }
  const wanted = new Set(list.map((s) => s.id));
  for (const id of [...sessions.keys()]) {
    if (!wanted.has(id)) await stopSession(id);
  }
  for (const info of list) {
    // Start session when qr_pending or connected (or unknown with saved auth)
    const state = (info.pairing_state || "").toLowerCase();
    if (state === "disconnected" && !sessions.has(info.id)) {
      // Only auto-start if not explicitly logged out — wait for pair/start
      continue;
    }
    if (state === "qr_pending" || state === "code_pending" || state === "connected" || state === "reconnecting" || sessions.has(info.id)) {
      try {
        await ensureSession(info);
      } catch (err) {
        // The connector is shared by every tenant: one account whose credentials
        // cannot be decrypted must not take the other sessions down with it.
        log.error({ err, accountId: info.id }, "ensureSession failed — skipping account");
        await stopSession(info.id).catch(() => {});
      }
    }
    // Detect logout / pair-mode changes from panel
    const prev = lastPairState.get(info.id);
    lastPairState.set(info.id, state);
    if (prev && prev !== "disconnected" && state === "disconnected") {
      await stopSession(info.id);
      try {
        await api.clearAuth(info.id);
      } catch {
        /* ignore */
      }
    } else if (
      prev &&
      prev !== state &&
      (state === "code_pending" || state === "qr_pending") &&
      sessions.has(info.id)
    ) {
      // Fresh QR / pairing-code request — restart socket so Baileys issues new payload
      await stopSession(info.id);
      await ensureSession(info);
    }
  }
}

async function pollPairCommands() {
  for (const [accountId] of sessions) {
    try {
      const cmd = await api.getPairCommand(accountId);
      if (cmd.pairing_state === "disconnected") {
        await stopSession(accountId);
      }
    } catch {
      /* ignore */
    }
  }
  // Also pick up qr_pending / code_pending accounts not yet started
  try {
    let list = await api.listSessions();
    if (config.forceAccountId) {
      list = list.filter((s) => s.id === config.forceAccountId);
    }
    for (const info of list) {
      const st = (info.pairing_state || "").toLowerCase();
      if ((st === "qr_pending" || st === "code_pending") && !sessions.has(info.id)) {
        await ensureSession(info);
      }
    }
  } catch {
    /* ignore */
  }
}

async function tickOutbound() {
  for (const session of sessions.values()) {
    if (session.connected) {
      try {
        await api.heartbeat(session.accountId);
      } catch {
        /* ignore */
      }
      await claimAndSend(session);
    }
  }
}

function readJsonBody(req: http.IncomingMessage): Promise<Record<string, unknown>> {
  return new Promise((resolve, reject) => {
    const chunks: Buffer[] = [];
    req.on("data", (c) => chunks.push(Buffer.isBuffer(c) ? c : Buffer.from(c)));
    req.on("end", () => {
      try {
        const raw = Buffer.concat(chunks).toString("utf8").trim();
        resolve(raw ? (JSON.parse(raw) as Record<string, unknown>) : {});
      } catch (err) {
        reject(err);
      }
    });
    req.on("error", reject);
  });
}

function startHealthServer() {
  const server = http.createServer((req, res) => {
    if (req.url === "/health" || req.url === "/") {
      const body = JSON.stringify({
        ok: true,
        sessions: [...sessions.keys()],
        connected: [...sessions.values()].filter((s) => s.connected).map((s) => s.accountId),
      });
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(body);
      return;
    }
    // POST /presence/:accountId  { jid, action: subscribe|composing|paused|recording|available|unavailable }
    if (req.url?.startsWith("/presence/") && req.method === "POST") {
      void (async () => {
        try {
          const url = new URL(req.url || "/", "http://127.0.0.1");
          const accountId = url.pathname.split("/").filter(Boolean)[1] || "";
          const session = sessions.get(accountId);
          if (!session?.connected) {
            res.writeHead(404, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ error: "session not connected" }));
            return;
          }
          const body = await readJsonBody(req);
          const jid = String(body.jid || "").trim();
          const action = String(body.action || body.state || "").trim().toLowerCase();
          if (action === "subscribe") {
            if (!jid) {
              res.writeHead(400, { "Content-Type": "application/json" });
              res.end(JSON.stringify({ error: "jid required" }));
              return;
            }
            await session.subscribePresence(jid);
            res.writeHead(200, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ ok: true, action: "subscribe", jid }));
            return;
          }
          // paused/unavailable must also kill the AI typing simulator — a bare
          // presence update would be overwritten by the still-running interval.
          if (jid && (action === "paused" || action === "unavailable")) {
            await session.stopComposing(jid);
          } else {
            await session.sendPresence(action, jid || undefined);
          }
          res.writeHead(200, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ ok: true, action, jid: jid || null }));
        } catch (err) {
          res.writeHead(500, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ error: String(err) }));
        }
      })();
      return;
    }
    // POST /send/:accountId  { action: react|edit|revoke, jid, message_id, from_me?, emoji?, body? }
    if (req.url?.startsWith("/send/") && req.method === "POST") {
      void (async () => {
        try {
          const url = new URL(req.url || "/", "http://127.0.0.1");
          const accountId = url.pathname.split("/").filter(Boolean)[1] || "";
          const session = sessions.get(accountId);
          if (!session?.connected) {
            res.writeHead(404, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ error: "session not connected" }));
            return;
          }
          const body = await readJsonBody(req);
          const action = String(body.action || "").trim().toLowerCase();
          const jid = String(body.jid || "").trim();
          const messageId = String(body.message_id || "").trim();
          const fromMe = !!body.from_me;
          if (!jid || !messageId) {
            res.writeHead(400, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ error: "jid and message_id required" }));
            return;
          }
          let waId = "";
          if (action === "react") {
            waId = await session.sendReaction(jid, messageId, String(body.emoji || ""), fromMe);
          } else if (action === "edit") {
            waId = await session.sendEdit(jid, messageId, String(body.body || ""), fromMe);
          } else if (action === "revoke") {
            waId = await session.sendRevoke(jid, messageId, fromMe);
          } else if (action === "product") {
            const product = body.product as import("./api-client.js").CatalogProduct | undefined;
            waId = await session.sendProduct(jid, product || ({} as never), String(body.body || ""));
          } else {
            res.writeHead(400, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ error: `unsupported action: ${action}` }));
            return;
          }
          res.writeHead(200, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ ok: true, action, message_id: waId }));
        } catch (err) {
          log.warn({ err }, "send action failed");
          res.writeHead(500, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ error: String(err) }));
        }
      })();
      return;
    }
    // GET /catalog/:accountId — product catalog of the linked business account
    if (req.url?.startsWith("/catalog/") && req.method === "GET") {
      void (async () => {
        try {
          const url = new URL(req.url || "/", "http://127.0.0.1");
          const accountId = url.pathname.split("/").filter(Boolean)[1] || "";
          const session = sessions.get(accountId);
          if (!session?.connected) {
            res.writeHead(404, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ error: "session not connected" }));
            return;
          }
          const products = await session.listCatalog();
          res.writeHead(200, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ ok: true, products }));
        } catch (err) {
          log.warn({ err }, "catalog read failed");
          res.writeHead(500, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ error: String(err) }));
        }
      })();
      return;
    }
    // GET /agents/:accountId — linked WhatsApp Business agents (chat assignment)
    if (req.url?.startsWith("/agents/") && req.method === "GET") {
      void (async () => {
        try {
          const url = new URL(req.url || "/", "http://127.0.0.1");
          const accountId = url.pathname.split("/").filter(Boolean)[1] || "";
          const session = sessions.get(accountId);
          if (!session?.connected) {
            res.writeHead(404, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ error: "session not connected" }));
            return;
          }
          const agents = await session.listAgents();
          res.writeHead(200, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ ok: true, agents }));
        } catch (err) {
          log.warn({ err }, "agents read failed");
          res.writeHead(500, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ error: String(err) }));
        }
      })();
      return;
    }
    // GET /business-profile/:accountId — WhatsApp Business profile of the linked number
    if (req.url?.startsWith("/business-profile/") && req.method === "GET") {
      void (async () => {
        try {
          const url = new URL(req.url || "/", "http://127.0.0.1");
          const accountId = url.pathname.split("/").filter(Boolean)[1] || "";
          const session = sessions.get(accountId);
          if (!session?.connected) {
            res.writeHead(404, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ error: "session not connected" }));
            return;
          }
          const profile = await session.getBusinessProfile();
          const about = await session.fetchAbout().catch(() => null);
          res.writeHead(200, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ ok: true, profile, about }));
        } catch (err) {
          log.warn({ err }, "business profile read failed");
          res.writeHead(500, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ error: String(err) }));
        }
      })();
      return;
    }
    // POST /business-profile/:accountId — patch profile; "about" goes via updateProfileStatus
    if (req.url?.startsWith("/business-profile/") && req.method === "POST") {
      void (async () => {
        try {
          const url = new URL(req.url || "/", "http://127.0.0.1");
          const accountId = url.pathname.split("/").filter(Boolean)[1] || "";
          const session = sessions.get(accountId);
          if (!session?.connected) {
            res.writeHead(404, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ error: "session not connected" }));
            return;
          }
          const body = await readJsonBody(req);
          if (typeof body.about === "string") {
            await session.updateAbout(body.about);
          }
          const patch: Record<string, unknown> = {};
          for (const k of ["description", "address", "email", "websites", "hours"]) {
            if (k in body) patch[k] = body[k];
          }
          if (Object.keys(patch).length) {
            await session.updateBusinessProfile(patch);
          }
          res.writeHead(200, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ ok: true }));
        } catch (err) {
          log.warn({ err }, "business profile update failed");
          res.writeHead(500, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ error: String(err) }));
        }
      })();
      return;
    }
    // POST /assign/:accountId  { jid, agent_id } — agent_id "" clears assignment
    if (req.url?.startsWith("/assign/") && req.method === "POST") {
      void (async () => {
        try {
          const url = new URL(req.url || "/", "http://127.0.0.1");
          const accountId = url.pathname.split("/").filter(Boolean)[1] || "";
          const session = sessions.get(accountId);
          if (!session?.connected) {
            res.writeHead(404, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ error: "session not connected" }));
            return;
          }
          const body = await readJsonBody(req);
          const jid = String(body.jid || "").trim();
          const agentId = String(body.agent_id || "").trim();
          if (!jid) {
            res.writeHead(400, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ error: "jid required" }));
            return;
          }
          if (agentId) await session.assignChat(jid, agentId);
          else await session.unassignChat(jid);
          res.writeHead(200, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ ok: true, jid, agent_id: agentId }));
        } catch (err) {
          log.warn({ err }, "assign failed");
          res.writeHead(500, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ error: String(err) }));
        }
      })();
      return;
    }
    // POST /resolve-username/:accountId  { username, key? } — find an account by @handle
    if (req.url?.startsWith("/resolve-username/") && req.method === "POST") {
      void (async () => {
        try {
          const url = new URL(req.url || "/", "http://127.0.0.1");
          const accountId = url.pathname.split("/").filter(Boolean)[1] || "";
          const session = sessions.get(accountId);
          if (!session?.connected) {
            res.writeHead(404, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ error: "session not connected" }));
            return;
          }
          const body = await readJsonBody(req);
          const username = String(body.username || "").trim();
          const key = String(body.key || "").trim();
          if (!username) {
            res.writeHead(400, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ error: "username required" }));
            return;
          }
          const result = await session.resolveUsername(username, key || undefined);
          if (result === null) {
            res.writeHead(200, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ ok: true, found: false }));
            return;
          }
          if ("keyRequired" in result) {
            res.writeHead(200, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ ok: true, found: true, key_required: true }));
            return;
          }
          res.writeHead(200, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ ok: true, found: true, lid: result.lid, username: result.username }));
        } catch (err) {
          log.warn({ err }, "username resolve failed");
          res.writeHead(500, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ error: String(err) }));
        }
      })();
      return;
    }
    // GET /usernames/:accountId?jids=a,b,c — known usernames for jids
    if (req.url?.startsWith("/usernames/") && req.method === "GET") {
      void (async () => {
        try {
          const url = new URL(req.url || "/", "http://127.0.0.1");
          const accountId = url.pathname.split("/").filter(Boolean)[1] || "";
          const session = sessions.get(accountId);
          if (!session?.connected) {
            res.writeHead(404, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ error: "session not connected" }));
            return;
          }
          const jids = (url.searchParams.get("jids") || "")
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean)
            .slice(0, 50);
          const usernames = await session.fetchUsernames(jids);
          res.writeHead(200, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ ok: true, usernames }));
        } catch (err) {
          log.warn({ err }, "usernames fetch failed");
          res.writeHead(500, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ error: String(err) }));
        }
      })();
      return;
    }
    if (req.url?.startsWith("/groups/") && req.method === "GET") {
      void (async () => {
        try {
          const url = new URL(req.url || "/", "http://127.0.0.1");
          const parts = url.pathname.split("/").filter(Boolean);
          // /groups/:accountId  OR  /groups/:accountId/participants?jid=
          const accountId = parts[1] || "";
          const session = sessions.get(accountId);
          if (!session?.connected) {
            res.writeHead(404, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ error: "session not connected" }));
            return;
          }
          if (parts[2] === "participants") {
            const groupJid = (url.searchParams.get("jid") || "").trim();
            if (!groupJid) {
              res.writeHead(400, { "Content-Type": "application/json" });
              res.end(JSON.stringify({ error: "jid query required" }));
              return;
            }
            const data = await session.groupParticipants(groupJid);
            res.writeHead(200, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ group_jid: groupJid, ...data }));
            return;
          }
          if (parts.length === 2) {
            const groups = await session.listGroups();
            res.writeHead(200, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ groups }));
            return;
          }
          // Legacy path: /groups/:accountId/:groupJid
          const groupJid = parts[2] ? decodeURIComponent(parts.slice(2).join("/")) : "";
          if (groupJid) {
            const data = await session.groupParticipants(groupJid);
            res.writeHead(200, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ group_jid: groupJid, ...data }));
            return;
          }
          res.writeHead(404, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ error: "not found" }));
        } catch (err) {
          res.writeHead(500, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ error: String(err) }));
        }
      })();
      return;
    }
    res.writeHead(404);
    res.end("not found");
  });
  server.listen(config.healthPort, config.bindHost, () => {
    log.info(
      { port: config.healthPort, host: config.bindHost },
      "wa-connector health listening"
    );
  });
}

async function main() {
  log.info(
    {
      api: config.apiBaseUrl,
      pollMs: config.pollMs,
    },
    "wa-connector starting"
  );
  startHealthServer();
  await syncSessions();
  setInterval(() => void syncSessions(), config.sessionRefreshMs);
  setInterval(() => void pollPairCommands(), Math.max(2000, config.pollMs));
  setInterval(() => void tickOutbound(), config.pollMs);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});

// stop() flushes the pending auth write, so a SIGTERM during a docker restart or an
// upgrade must not drop up to maxWaitMs worth of Signal keys.
for (const sig of ["SIGTERM", "SIGINT"] as const) {
  process.on(sig, () => {
    log.info({ sig, sessions: sessions.size }, "wa-connector shutting down");
    const closing = [...sessions.values()].map((s) => s.stop());
    void Promise.allSettled(closing).then(() => process.exit(0));
    setTimeout(() => process.exit(0), 8000).unref();
  });
}
