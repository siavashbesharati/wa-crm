import makeWASocket, {
  DisconnectReason,
  downloadMediaMessage,
  fetchLatestBaileysVersion,
  getAggregateVotesInPollMessage,
  isJidBroadcast,
  makeCacheableSignalKeyStore,
  updateMessageWithPollUpdate,
  type BusinessAgent,
  type CacheStore,
  type NativeFlowButton,
  type proto,
  type ResolvedUsername,
  type WASocket,
  type WAMessage,
  type WAMessageKey,
} from "@whiskeysockets/baileys";
import QRCode from "qrcode";
import pino from "pino";
import { api, type CatalogProduct, type OutboundButton } from "./api-client.js";
import { loadAuthState } from "./auth-state.js";
import { mapBaileysMessage, mapBaileysProtocolMessage, messageAgeSec } from "./inbound-mapper.js";
import { maybeTranscribeAudio } from "./media.js";
import { phoneFromConnectedUser, phoneFromJid, preferPnJid, resolveChatIdentity, isLidJid, isPnJid, stripDevice } from "./jid.js";
import { getPollCreation, unwrapMessage } from "./inbound-mapper.js";

const log = pino({ level: process.env.LOG_LEVEL || "info" });

/**
 * A message from the offline catch-up older than this is history the operator has long
 * since handled; younger than this, it is a live reply our socket simply missed.
 * Matches EDGE_LIVE_MAX_AGE_SEC on the server.
 */
const LIVE_CATCHUP_MAX_AGE_SEC = 900;

export type SessionHandle = {
  accountId: string;
  sock: WASocket | null;
  connected: boolean;
  stop: () => Promise<void>;
  sendText: (jid: string, text: string) => Promise<string>;
  /** Send image/video/audio/document/sticker. mediaUrl is a data: URL or http(s) URL. */
  sendMedia: (
    jid: string,
    mediaType: string,
    mediaUrl: string,
    opts?: { caption?: string; fileName?: string }
  ) => Promise<string>;
  /** Send text with native-flow buttons (cta_url / cta_copy / quick_reply). */
  sendButtons: (jid: string, text: string, buttons: OutboundButton[]) => Promise<string>;
  /** React to a message with an emoji (1:1 chats only). */
  sendReaction: (jid: string, messageId: string, emoji: string, fromMe?: boolean) => Promise<string>;
  /** Edit an existing message's text (outbound only). */
  sendEdit: (jid: string, messageId: string, newText: string, fromMe?: boolean) => Promise<string>;
  /** Revoke (delete-for-everyone) a message. */
  sendRevoke: (jid: string, messageId: string, fromMe?: boolean) => Promise<string>;
  /** Read the linked business account's product catalog (own catalog). */
  listCatalog: () => Promise<CatalogProduct[]>;
  /** Send a catalog product card to a chat. */
  sendProduct: (jid: string, product: CatalogProduct, body: string) => Promise<string>;
  /** Send a map pin. */
  sendLocation: (
    jid: string,
    lat: number,
    lng: number,
    name?: string,
    address?: string
  ) => Promise<string>;
  /** Ask the customer to share their location. */
  requestLocation: (jid: string) => Promise<string>;
  /** Send a poll. selectableCount = how many options a voter may pick. */
  sendPoll: (jid: string, name: string, values: string[], selectableCount?: number) => Promise<string>;
  /** Schedule a text message — WhatsApp posts it at the given unix time. */
  sendScheduledText: (jid: string, text: string, scheduledAtSec: number) => Promise<string>;
  /** Linked WhatsApp Business agents available for chat assignment. */
  listAgents: () => Promise<BusinessAgent[]>;
  /** Assign a chat to a business agent (agent id as string). */
  assignChat: (jid: string, agentId: string) => Promise<void>;
  /** Clear a chat's business-agent assignment. */
  unassignChat: (jid: string) => Promise<void>;
  /** Resolve a WhatsApp username (@handle) to the account behind it. */
  resolveUsername: (username: string, key?: string) => Promise<ResolvedUsername>;
  /** Look up known usernames for the given jids. */
  fetchUsernames: (jids: string[]) => Promise<Array<{ id: string; username: string | null }>>;
  /** Read our own WhatsApp Business profile (null = account is not a business). */
  getBusinessProfile: () => Promise<Record<string, unknown> | null>;
  /** Update the WhatsApp Business profile (Baileys' own double-s: updateBussinesProfile). */
  updateBusinessProfile: (patch: {
    description?: string;
    address?: string;
    email?: string;
    websites?: string[];
    hours?: {
      timezone: string;
      days: Array<{
        day: string;
        mode: string;
        openTimeInMinutes?: string;
        closeTimeInMinutes?: string;
      }>;
    };
  }) => Promise<void>;
  /** Set the About/status text — empty string clears it. */
  updateAbout: (text: string) => Promise<void>;
  /** Read our current About/status text (null = unknown). */
  fetchAbout: () => Promise<string | null>;
  /** Ask WhatsApp for presence updates for this chat. */
  subscribePresence: (jid: string) => Promise<void>;
  /** Broadcast our own presence (composing / paused / …). */
  sendPresence: (state: string, jid?: string) => Promise<void>;
  /** Stop the AI typing simulator for this chat and send "paused". */
  stopComposing: (jid: string) => Promise<void>;
  listGroups: () => Promise<Array<{ jid: string; subject: string; size: number }>>;
  groupParticipants: (
    jid: string
  ) => Promise<{ subject: string; participants: Array<Record<string, unknown>> }>;
};

export async function startSession(accountId: string): Promise<SessionHandle> {
  let sock: WASocket | null = null;
  let stopped = false;
  let connected = false;
  let pairingCodeRequested = false;
  let authFlush: (() => Promise<void>) | null = null;
  const subscribedPresence = new Set<string>();
  /**
   * Recent messages (v7 `getMessage` contract): serves retry resends of our
   * outbound messages and message-secret fallbacks for inbound poll votes /
   * reactions. Key includes fromMe so both directions resolve independently.
   */
  const messageStore = new Map<string, proto.IMessage>();
  const MESSAGE_STORE_MAX = 512;
  const storeKey = (key: WAMessageKey) =>
    `${key.remoteJid || ""}:${key.id || ""}:${key.fromMe ? "me" : "them"}`;
  const rememberMessage = (
    key: WAMessageKey | undefined | null,
    message: proto.IMessage | undefined | null
  ) => {
    if (!key?.id || !message) return;
    const k = storeKey(key);
    messageStore.delete(k);
    messageStore.set(k, message);
    if (messageStore.size > MESSAGE_STORE_MAX) {
      const oldest = messageStore.keys().next().value;
      if (oldest) messageStore.delete(oldest);
    }
  };
  // Survives socket recreation within this session handle (7.2.2: retry
  // counters only persist across reconnects when the same cache is reused).
  const msgRetryCounter = new Map<string, number>();
  const msgRetryCounterCache = {
    get: (key: string) => msgRetryCounter.get(key),
    set: (key: string, value: number) => {
      msgRetryCounter.set(key, value);
    },
  } as CacheStore;
  /** Keep "typing…" alive while AI prepares a reply (presence expires ~10s). */
  const composingTimers = new Map<string, ReturnType<typeof setInterval>>();
  const composingStartedAt = new Map<string, number>();
  // Bumped on stop — invalidates startComposing registrations still in flight
  const composingGen = new Map<string, number>();
  // pn → lid alias per chat: WhatsApp displays presence only when addressed to
  // the LID the chat actually uses, but send/stop paths know only the PN form
  const composingAlias = new Map<string, string>();
  const COMPOSING_REFRESH_MS = 3500;
  const COMPOSING_MAX_MS = 90_000;

  const ensurePresenceSub = async (jid: string) => {
    const j = (jid || "").trim();
    if (!sock || !connected || !j || isJidBroadcast(j)) return;
    if (subscribedPresence.has(j)) return;
    try {
      await sock.presenceSubscribe(j);
      subscribedPresence.add(j);
    } catch (err) {
      log.warn({ err, accountId, jid: j }, "presenceSubscribe failed");
    }
  };

  const broadcastPresence = async (state: string, jid?: string) => {
    if (!sock || !connected) return;
    const st = (state || "").trim().toLowerCase();
    const allowed = new Set([
      "available",
      "unavailable",
      "composing",
      "recording",
      "paused",
    ]);
    if (!allowed.has(st)) return;
    try {
      if (jid) await ensurePresenceSub(jid);
      await sock.sendPresenceUpdate(
        st as "available" | "unavailable" | "composing" | "recording" | "paused",
        jid || undefined
      );
      // Panel manual typing is addressed by the PN jid, but WhatsApp only
      // displays presence for the chat's LID — mirror to the alias.
      if (jid) {
        const alias = composingAlias.get(jid);
        if (alias && alias !== jid) {
          try {
            await ensurePresenceSub(alias);
            await sock.sendPresenceUpdate(
              st as "available" | "unavailable" | "composing" | "recording" | "paused",
              alias
            );
          } catch {
            /* optional */
          }
        }
      }
    } catch (err) {
      log.warn({ err, accountId, state: st, jid }, "sendPresenceUpdate failed");
    }
  };

  const stopComposing = async (jid: string) => {
    const j = (jid || "").trim();
    if (!j) return;
    composingGen.set(j, (composingGen.get(j) || 0) + 1);
    const timer = composingTimers.get(j);
    if (timer) {
      clearInterval(timer);
      composingTimers.delete(j);
    }
    composingStartedAt.delete(j);
    if (sock && connected) {
      try {
        await sock.sendPresenceUpdate("paused", j);
      } catch {
        /* optional */
      }
    }
    // Sends stop by the PN jid, but the visible indicator was keyed by the
    // chat's LID — clear that alias too or "typing…" lingers after the reply.
    const alias = composingAlias.get(j);
    if (alias && alias !== j) {
      composingGen.set(alias, (composingGen.get(alias) || 0) + 1);
      const aliasTimer = composingTimers.get(alias);
      if (aliasTimer) {
        clearInterval(aliasTimer);
        composingTimers.delete(alias);
      }
      composingStartedAt.delete(alias);
      if (sock && connected) {
        try {
          await sock.sendPresenceUpdate("paused", alias);
        } catch {
          /* optional */
        }
      }
    }
  };

  const startComposing = (jid: string) => {
    const j = (jid || "").trim();
    if (!j || !sock || !connected || isJidBroadcast(j)) return;
    if (composingTimers.has(j)) {
      // A new message re-arms the window so a second reply is not cut short
      composingStartedAt.set(j, Date.now());
      return;
    }
    composingStartedAt.set(j, Date.now());
    const gen = (composingGen.get(j) || 0) + 1;
    composingGen.set(j, gen);
    const tick = () => {
      if (gen !== composingGen.get(j)) return;
      if (!sock || !connected) {
        void stopComposing(j);
        return;
      }
      const started = composingStartedAt.get(j) || 0;
      if (Date.now() - started > COMPOSING_MAX_MS) {
        void stopComposing(j);
        return;
      }
      void sock.sendPresenceUpdate("composing", j).catch(() => undefined);
    };
    void ensurePresenceSub(j).then(() => {
      // A send may have stopped composing while presenceSubscribe was in flight —
      // registering the interval now would keep "typing…" alive AFTER the reply
      // was delivered, making the customer wait for a message that never comes.
      if (gen !== composingGen.get(j) || composingTimers.has(j)) return;
      tick();
      composingTimers.set(j, setInterval(tick, COMPOSING_REFRESH_MS));
    });
  };

  const clearAllComposing = () => {
    for (const j of [...composingTimers.keys()]) {
      void stopComposing(j);
    }
  };

  const dataUrlToBuffer = (dataUrl: string): { buf: Buffer; mime: string } | null => {
    const m = /^data:([^;,]+)(;charset=[^;,]+)?;base64,([A-Za-z0-9+/=]+)$/.exec(
      dataUrl.trim()
    );
    if (!m) return null;
    try {
      const buf = Buffer.from(m[3], "base64");
      return buf.length ? { buf, mime: m[1].toLowerCase() } : null;
    } catch {
      return null;
    }
  };

  const loadMedia = async (
    mediaUrl: string
  ): Promise<{ buf: Buffer; mime: string } | null> => {
    const url = (mediaUrl || "").trim();
    if (url.startsWith("data:")) return dataUrlToBuffer(url);
    if (/^https?:\/\//i.test(url)) {
      try {
        const res = await fetch(url, { signal: AbortSignal.timeout(20_000) });
        if (!res.ok) return null;
        const mime = (res.headers.get("content-type") || "").split(";")[0].toLowerCase();
        const buf = Buffer.from(await res.arrayBuffer());
        return buf.length ? { buf, mime: mime || "application/octet-stream" } : null;
      } catch (err) {
        log.warn({ err, accountId }, "media fetch failed");
        return null;
      }
    }
    return null;
  };

  /** Mixed quick_reply + cta sets make WhatsApp Web refuse the whole message. */
  const toNativeButtons = (buttons: OutboundButton[]): NativeFlowButton[] => {
    const list = (buttons || []).filter((b) => b && (b.label || "").trim());
    const replies = list
      .filter((b) => (b.type || "").toLowerCase() === "reply")
      .slice(0, 10);
    if (replies.length) {
      return replies.map((b, i) => ({
        type: "quick_reply",
        id: (b.value || "").trim() || `btn_${i + 1}`,
        text: b.label.trim().slice(0, 60),
      }));
    }
    return list.slice(0, 3).map((b): NativeFlowButton => {
      const t = (b.type || "").toLowerCase();
      if (t === "copy") {
        return { type: "cta_copy", text: b.label.trim().slice(0, 60), code: (b.value || "").trim().slice(0, 60) };
      }
      return { type: "cta_url", text: b.label.trim().slice(0, 60), url: (b.value || "").trim() };
    });
  };

  /** imageUrls keys are resolutions like "312x312" — prefer the largest. */
  const pickProductImage = (imageUrls: Record<string, string> | undefined): string => {
    if (!imageUrls) return "";
    const entries = Object.entries(imageUrls).filter(([, v]) => !!v);
    if (!entries.length) return "";
    entries.sort((a, b) => (parseInt(b[0], 10) || 0) - (parseInt(a[0], 10) || 0));
    return entries[0][1];
  };

  // Poll messages by id — votes arrive encrypted against the parent poll's
  // secret; Baileys decrypts them onto messages.update and we aggregate here.
  const pollCache = new Map<string, WAMessage>();
  const POLL_CACHE_MAX = 64;
  const rememberPoll = (msg: WAMessage) => {
    const id = msg.key?.id;
    if (!id || !getPollCreation(msg.message)) return;
    pollCache.delete(id);
    pollCache.set(id, msg);
    if (pollCache.size > POLL_CACHE_MAX) {
      const oldest = pollCache.keys().next().value;
      if (oldest) pollCache.delete(oldest);
    }
  };
  const lastPollResults = new Map<string, string>();
  // WhatsApp Business agent directory — kept fresh by agent.update events so
  // chat-assignment ingests can name the agent without an extra fetch.
  const agentDir = new Map<string, BusinessAgent>();
  const rememberAgent = (agent: BusinessAgent) => {
    if (!agent?.id) return;
    agentDir.delete(agent.id);
    agentDir.set(agent.id, agent);
  };
  // WhatsApp usernames learned from contacts.update / contacts.upsert
  // (Baileys does not store them — we mirror them onto CRM leads).
  const handleContactUsername = async (
    updates: Array<{ id?: string; username?: string }>
  ) => {
    for (const u of updates || []) {
      if (!u?.id || !("username" in u)) continue;
      const jid = u.id;
      const uname = typeof u.username === "string" ? u.username.trim() : "";
      try {
        await api.reportUsername(accountId, { jid, username: uname || null });
      } catch (err) {
        log.debug({ err, accountId, jid }, "username report failed");
      }
    }
  };

  const createSocket = async () => {
    if (stopped) return;
    pairingCodeRequested = false;
    const { state, saveCreds, flush, hasPersistedSession } = await loadAuthState(accountId);
    authFlush = flush;
    const { version } = await fetchLatestBaileysVersion();
    sock = makeWASocket({
      version,
      auth: {
        creds: state.creds,
        // In-memory cache over DB-backed keys — fewer round-trips per message
        keys: makeCacheableSignalKeyStore(state.keys, log),
      },
      logger: log.child({ accountId }),
      printQRInTerminal: false,
      syncFullHistory: false,
      markOnlineOnConnect: false,
      generateHighQualityLinkPreview: false,
      // v7 lifecycle: create the socket idle, then await connect() once.
      // Baileys itself handles reconnection for transient closes.
      autoConnect: false,
      // Serves retry resends of our outbound messages and message-secret
      // fallbacks for inbound poll votes / reactions.
      getMessage: async (key) => messageStore.get(storeKey(key)),
      msgRetryCounterCache,
    });

    sock.ev.on("creds.update", async () => {
      try {
        await saveCreds();
      } catch (err) {
        log.error({ err, accountId }, "saveCreds failed");
      }
    });

    sock.ev.on("connection.update", async (update) => {
      const { connection, lastDisconnect, qr } = update;
      if (qr) {
        try {
          const cmd = await api.getPairCommand(accountId).catch(() => null);
          const pairState = (cmd?.pairing_state || "").toLowerCase();
          const phone = String(cmd?.phone || "").replace(/\D/g, "");
          const wantCode =
            pairState === "code_pending" &&
            !!phone &&
            !sock?.authState.creds.registered;

          if (wantCode) {
            if (!pairingCodeRequested && sock) {
              pairingCodeRequested = true;
              try {
                const rawCode = await sock.requestPairingCode(phone);
                const code = String(rawCode || "").replace(/\s+/g, "");
                const display =
                  code.length === 8 ? `${code.slice(0, 4)}-${code.slice(4)}` : code;
                await api.putPairState(accountId, {
                  pairing_state: "code_pending",
                  qr_payload: display,
                  status: "offline",
                  external_id: phone,
                  pair_error: "",
                });
                log.info({ accountId, phone, code: display }, "pairing code ready");
              } catch (codeErr) {
                // WhatsApp refuses rapid re-requests (rate-overlimit). Don't auto-retry on
                // the next QR refresh — fall back to QR and let the panel show a wait timer.
                log.warn({ accountId, err: codeErr }, "pairing code request refused");
                await api
                  .putPairState(accountId, {
                    pairing_state: "qr_pending",
                    qr_payload: "",
                    status: "offline",
                    pair_error: "rate_limited",
                  })
                  .catch(() => undefined);
              }
            }
          } else if (pairState !== "code_pending") {
            // Only surface QR when panel asked for QR, or no persisted session
            if (pairState === "qr_pending" || !hasPersistedSession || !sock?.authState.creds.registered) {
              const dataUrl = await QRCode.toDataURL(qr);
              await api.putPairState(accountId, {
                pairing_state: "qr_pending",
                qr_payload: dataUrl,
                status: "offline",
              });
              log.info({ accountId }, "QR ready for panel");
            }
          }
        } catch (err) {
          pairingCodeRequested = false;
          log.error({ err, accountId }, "pair payload upload failed");
        }
      }
      if (connection === "open") {
        if (stopped) return;
        connected = true;
        pairingCodeRequested = false;
        try {
          await saveCreds();
        } catch (err) {
          log.warn({ err, accountId }, "post-open auth save failed");
        }
        const user = sock?.user as
          | { id?: string; lid?: string; jid?: string; phoneNumber?: string }
          | undefined;
        const me = state.creds.me as
          | { id?: string; lid?: string; jid?: string; phoneNumber?: string }
          | undefined;
        // creds.me.id is usually the PN jid; sock.user.id is often @lid now
        let phone =
          phoneFromConnectedUser(me) ||
          phoneFromConnectedUser(user) ||
          phoneFromJid(me?.id) ||
          phoneFromJid(user?.jid);
        const waJid =
          preferPnJid(me?.id, me?.jid, user?.jid, user?.id) ||
          (phone ? `${phone}@s.whatsapp.net` : "");
        if (!phone) phone = phoneFromJid(waJid);
        await api.putPairState(accountId, {
          pairing_state: "connected",
          qr_payload: "",
          wa_jid: waJid,
          external_id: phone,
          status: "online",
        });
        await api.heartbeat(accountId);
        // Keep phone push notifications (docs: markOnlineOnConnect false + unavailable)
        try {
          await sock?.sendPresenceUpdate("unavailable");
        } catch {
          /* optional */
        }
        log.info(
          {
            accountId,
            waJid,
            phone: phone || "(unknown)",
            userId: user?.id,
            userJid: user?.jid,
            meId: me?.id,
            restored: hasPersistedSession,
          },
          "WhatsApp connected"
        );
        // Warm the business-agent directory (chat assignment). Needs a
        // WhatsApp Business account with the feature enabled — failures are
        // normal for regular accounts, so best-effort only.
        try {
          const agents = await sock?.getAgents();
          for (const a of agents || []) rememberAgent(a);
        } catch (err) {
          log.debug({ err, accountId }, "agent directory sync unavailable");
        }
      }
      if (connection === "close") {
        connected = false;
        subscribedPresence.clear();
        clearAllComposing();
        const statusCode = (lastDisconnect?.error as { output?: { statusCode?: number } } | undefined)
          ?.output?.statusCode;
        const loggedOut = statusCode === DisconnectReason.loggedOut;
        log.warn({ accountId, statusCode }, "connection closed");
        if (loggedOut) {
          await api.putPairState(accountId, {
            pairing_state: "disconnected",
            qr_payload: "",
            status: "offline",
          });
          try {
            await api.clearAuth(accountId);
          } catch {
            /* ignore */
          }
          return;
        }
        // Transient close (network / 408 / etc): mark offline so the panel can alert.
        // Baileys' reconnect policy retries with backoff — no manual reboot here
        // (a second socket on the same account causes connectionReplaced loops).
        try {
          await api.putPairState(accountId, {
            pairing_state: "reconnecting",
            status: "offline",
          });
        } catch {
          /* ignore */
        }
      }
    });

    sock.ev.on("messages.upsert", async ({ messages, type }) => {
      if (type !== "notify" && type !== "append") return;
      for (const msg of messages) {
        rememberPoll(msg);
        // "append" is how Baileys delivers the queue that built up while we were offline.
        // Suppressing all of it kept the bot from ever answering a customer who replied
        // during a reconnect — so only the genuinely old part of that queue stays silent.
        const stale = type === "append" && messageAgeSec(msg) > LIVE_CATCHUP_MAX_AGE_SEC;
        if (stale) log.debug({ accountId, age: messageAgeSec(msg) }, "catch-up too old to answer");
        await processInbound(msg, stale);
      }
    });

    async function processInbound(msg: WAMessage, suppressAutoReply = false) {
      try {
        rememberMessage(msg.key, msg.message);
        const jid = msg.key.remoteJid || "";
        if (!jid || isJidBroadcast(jid)) return;
        const fromMe = !!msg.key?.fromMe;

        // Edits/revokes arrive as bare protocolMessage envelopes — they mutate
        // an existing row instead of creating one, so short-circuit before the
        // normal media/message pipeline.
        const protocolPayload = mapBaileysProtocolMessage(accountId, msg);
        if (protocolPayload) {
          await api.ingest(accountId, protocolPayload);
          return;
        }

        let mediaUrl = "";
        let transcribed = "";
        const m = msg.message;
        if (m?.imageMessage || m?.audioMessage || m?.documentMessage || m?.videoMessage) {
          try {
            const buffer = (await downloadMediaMessage(
              msg,
              "buffer",
              {},
              {
                logger: log,
                reuploadRequest: sock!.updateMediaMessage,
              }
            )) as Buffer;
            const mime =
              m.imageMessage?.mimetype ||
              m.audioMessage?.mimetype ||
              m.videoMessage?.mimetype ||
              m.documentMessage?.mimetype ||
              "application/octet-stream";
            mediaUrl = `data:${mime};base64,${buffer.toString("base64")}`;
            if (m.audioMessage) {
              transcribed = await maybeTranscribeAudio(buffer, mime);
            }
          } catch (err) {
            log.warn({ err, accountId }, "media download failed");
          }
        }

        const payload = mapBaileysMessage(accountId, msg, {
          mediaUrl,
          transcribedBody: transcribed || undefined,
        });
        if (!payload) return;
        if (suppressAutoReply) payload.suppress_auto_reply = true;

        // WhatsApp displays presence only when it is addressed to the chat's
        // LID (raw remoteJid) — composing sent to the PN form never shows. The
        // reply send paths stop typing by the PN jid, so remember the pn→lid
        // alias: stopComposing(pn) then also pauses the LID-keyed indicator.
        // Keying one side on each form is what left "typing…" stuck earlier.
        const presenceJid =
          resolveChatIdentity(msg.key, jid.endsWith("@g.us")).externalChatId || jid;
        if (jid && presenceJid && jid !== presenceJid) {
          composingAlias.set(presenceJid, jid);
        }

        if (!fromMe && !suppressAutoReply && sock) {
          // Mark inbound as read, then show typing while AI prepares a reply
          try {
            await sock.readMessages([msg.key]);
          } catch (err) {
            log.warn({ err, accountId, jid }, "readMessages failed");
          }
          try {
            await ensurePresenceSub(jid);
            if (jid !== presenceJid) await ensurePresenceSub(presenceJid);
          } catch {
            /* optional */
          }
          startComposing(jid);
        }

        const ingestOut = await api.ingest(accountId, payload);

        if (!fromMe && !suppressAutoReply) {
          const jobId = (ingestOut?.job_id || "").trim();
          // Keep composing only while a reply job exists; otherwise clear typing
          if (!jobId) {
            await stopComposing(jid);
            if (jid !== presenceJid) await stopComposing(presenceJid);
          }
        }
      } catch (err) {
        log.error({ err, accountId }, "inbound handle failed");
        try {
          const raw = msg.key.remoteJid || "";
          const pj = raw
            ? resolveChatIdentity(msg.key, raw.endsWith("@g.us")).externalChatId || raw
            : "";
          if (raw) await stopComposing(raw);
          if (pj && pj !== raw) await stopComposing(pj);
        } catch {
          /* ignore */
        }
      }
    }

    sock.ev.on("messages.update", async (updates) => {
      for (const u of updates) {
        try {
          const id = u.key?.id;
          if (!id || u.key?.fromMe === false) {
            // Still process fromMe receipts; inbound read of our msgs has fromMe true
          }
          if (!id) continue;
          // Decrypted poll votes land on the poll's key — aggregate and push
          // results to the API as an "edit" that rewrites the poll bubble.
          const pollUpdates = (u.update as { pollUpdates?: proto.IPollUpdate[] } | undefined)
            ?.pollUpdates;
          if (pollUpdates?.length) {
            const poll = pollCache.get(id);
            if (poll && sock) {
              for (const pu of pollUpdates) {
                updateMessageWithPollUpdate(poll as Pick<WAMessage, "pollUpdates">, pu);
              }
              const agg = getAggregateVotesInPollMessage(
                { message: poll.message, pollUpdates: poll.pollUpdates },
                sock.user?.id
              );
              const sig = JSON.stringify(agg.map((v) => [v.name, v.voters?.length || 0]));
              if (agg.length && sig !== lastPollResults.get(id)) {
                lastPollResults.set(id, sig);
                const info = getPollCreation(poll.message);
                const jid = u.key.remoteJid || "";
                if (info && jid) {
                  const isGroup = jid.endsWith("@g.us");
                  const identity = resolveChatIdentity(u.key, isGroup);
                  const lines = info.options.map((opt) => {
                    const row = agg.find((a) => a.name === opt);
                    const n = row?.voters?.length || 0;
                    const faCount = n.toLocaleString("fa-IR");
                    return `• ${opt}${row ? ` (${faCount} رأی)` : ""}`;
                  });
                  await api.ingest(accountId, {
                    account_id: accountId,
                    chat_name: identity.externalChatId || jid,
                    body: `📊 ${info.name}\n${lines.join("\n")}`,
                    direction: "outbound",
                    phone: isGroup ? "" : identity.phone,
                    group_id: identity.groupId,
                    external_chat_id: identity.externalChatId,
                    wa_lid: "",
                    chat_type: isGroup ? "group" : "pv",
                    external_message_id: `wa:${id}`,
                    sender_type: "agent",
                    media_type: "edit",
                    media_url: "",
                    trace_id: "",
                    suppress_auto_reply: true,
                  } as Record<string, unknown>);
                }
              }
            }
            continue;
          }
          // Only care about status on our outbound messages
          if (u.key?.fromMe === false) continue;
          const status = (u.update as { status?: number | string } | undefined)?.status;
          if (status === undefined || status === null) continue;
          await api.reportMessageStatus(accountId, {
            external_message_id: `wa:${id}`,
            status,
          });
        } catch (err) {
          log.warn({ err, accountId }, "message status report failed");
        }
      }
    });

    // Business-agent directory changes (chat assignment feature)
    sock.ev.on("agent.update", (agent) => {
      try {
        const row = agent as BusinessAgent & { removed?: boolean };
        if (!row?.id) return;
        if (row.removed) agentDir.delete(row.id);
        else rememberAgent(row);
      } catch (err) {
        log.debug({ err, accountId }, "agent.update handling failed");
      }
    });

    // WhatsApp usernames arrive in contacts.update / contacts.upsert —
    // mirror them onto CRM leads (Baileys does not store them itself).
    sock.ev.on("contacts.update", handleContactUsername);
    sock.ev.on("contacts.upsert", handleContactUsername);

    // A chat's business-agent assignment changed (panel or WhatsApp app) —
    // push it so the API can mirror it onto the lead.
    sock.ev.on("chat-assignment.update", async ({ jid, agentId }: { jid: string; agentId: string }) => {
      try {
        if (!jid || !isPnJid(jid) || jid.endsWith("@g.us") || jid.endsWith("@broadcast")) return;
        const agent = agentId ? agentDir.get(agentId) : undefined;
        await api.ingestAssignment(accountId, {
          account_id: accountId,
          external_chat_id: jid,
          agent_id: agentId || "",
          agent_name: agent?.name || "",
        });
        log.info(
          { accountId, chat: jid, agentId: agentId || "(none)" },
          "chat assignment update pushed"
        );
      } catch (err) {
        log.warn({ err, accountId }, "chat assignment push failed");
      }
    });

    // WhatsApp Business labels: definitions (labels.edit — also fires for the
    // initial app-state sync right after linking) and per-chat attachments
    // (labels.association). One-way sync only: WhatsApp → Bidar lead tags.
    sock.ev.on("labels.edit", async (label) => {
      try {
        if (!label?.id) return;
        await api.reportLabel(accountId, {
          account_id: accountId,
          labels: [
            {
              id: label.id,
              name: label.name || "",
              color: label.color === undefined || label.color === null ? "" : String(label.color),
              predefined_id: label.predefinedId ? String(label.predefinedId) : null,
              deleted: !!label.deleted,
            },
          ],
        });
        log.info(
          { accountId, labelId: label.id, name: label.name, deleted: !!label.deleted },
          "label edit pushed"
        );
      } catch (err) {
        log.warn({ err, accountId }, "label edit push failed");
      }
    });

    sock.ev.on("labels.association", async ({ association, type }) => {
      try {
        // v1: chat-level labels only; message-level and groups/broadcast skipped
        if (!association || association.type !== "label_jid") return;
        const chatId = association.chatId || "";
        if (!chatId || chatId.endsWith("@g.us") || chatId.endsWith("@broadcast")) return;
        if (!association.labelId) return;
        const res = await api.reportLabelAssociation(accountId, {
          account_id: accountId,
          chat_id: chatId,
          label_id: association.labelId,
          action: type,
        });
        log.info(
          { accountId, chat: chatId, labelId: association.labelId, type, leadId: res?.lead_id },
          "label association pushed"
        );
      } catch (err) {
        log.warn({ err, accountId }, "label association push failed");
      }
    });

    sock.ev.on("presence.update", async (update) => {
      try {
        const chatJid = (update.id || "").trim();
        if (!chatJid || isJidBroadcast(chatJid)) return;
        const presences = update.presences || {};
        let state = "paused";
        let lastSeen: number | undefined;
        for (const info of Object.values(presences)) {
          const row = info as { lastKnownPresence?: string; lastSeen?: number } | undefined;
          const p = (row?.lastKnownPresence || "").toLowerCase();
          if (typeof row?.lastSeen === "number") lastSeen = row.lastSeen;
          // Prefer activity indicators over available/unavailable
          if (p === "composing" || p === "recording") {
            state = p;
            break;
          }
          if (p === "available") state = "available";
          else if (p === "unavailable" && state !== "available") state = "unavailable";
          else if (p === "paused" && state === "paused") state = "paused";
        }
        // composing/recording expire ~10s on WhatsApp — keep our TTL in that range
        const ttl =
          state === "composing" || state === "recording"
            ? 10
            : state === "available"
              ? 45
              : 2;
        await api.reportPresence(accountId, {
          chat_jid: chatJid,
          state,
          ttl_sec: ttl,
          last_seen: lastSeen,
        });
      } catch (err) {
        log.warn({ err, accountId }, "presence report failed");
      }
    });

    // v7 lifecycle: socket is created idle (autoConnect:false) — connect once.
    // Resolves when logged in; rejects only when no reconnect follows
    // (loggedOut / unpaired) — the close handler above already updated panel state.
    try {
      await sock.connect();
    } catch (err) {
      log.warn({ err, accountId }, "initial connect rejected — no reconnect follows");
    }
  };

  await createSocket();

  const sendTextNow = async (jid: string, text: string) => {
    if (!sock || !connected) throw new Error("socket not connected");
    await ensurePresenceSub(jid);
    // AI reply ready (or manual send): stop typing indicator, then deliver
    await stopComposing(jid);
    const sent = await sock.sendMessage(jid, { text });
    // Safety net: nothing may keep "typing…" alive once the message has landed
    void stopComposing(jid);
    rememberMessage(sent?.key, sent?.message);
    // Stay offline-ish so the phone still gets push notifications
    try {
      await sock.sendPresenceUpdate("unavailable");
    } catch {
      /* optional */
    }
    const mid = sent?.key?.id || "";
    return mid;
  };

  return {
    accountId,
    get sock() {
      return sock;
    },
    get connected() {
      return connected;
    },
    stop: async () => {
      stopped = true;
      connected = false;
      clearAllComposing();
      try {
        await authFlush?.();
      } catch {
        /* ignore */
      }
      try {
        // destroy() releases the socket permanently (end() would let Baileys
        // try to reconnect a session we are deliberately stopping).
        sock?.destroy();
      } catch {
        /* ignore */
      }
      sock = null;
    },
    sendText: async (jid: string, text: string) => sendTextNow(jid, text),
    sendMedia: async (jid, mediaType, mediaUrl, opts) => {
      if (!sock || !connected) throw new Error("socket not connected");
      const media = await loadMedia(mediaUrl);
      if (!media) throw new Error("media could not be loaded");
      const type = (mediaType || "").toLowerCase();
      const caption = (opts?.caption || "").trim();
      await ensurePresenceSub(jid);
      await stopComposing(jid);
      let sent: Awaited<ReturnType<WASocket["sendMessage"]>>;
      if (type === "image") {
        sent = await sock.sendMessage(jid, {
          image: media.buf,
          caption: caption || undefined,
          mimetype: media.mime,
        });
      } else if (type === "video") {
        sent = await sock.sendMessage(jid, {
          video: media.buf,
          caption: caption || undefined,
          mimetype: media.mime,
        });
      } else if (type === "audio") {
        // WhatsApp voice notes are ogg/opus — send those as push-to-talk so the
        // recipient sees the waveform + mic bubble instead of a file player.
        const voice = /ogg|opus|amr|3gp|aac/.test(media.mime);
        sent = await sock.sendMessage(jid, {
          audio: media.buf,
          ptt: voice,
          mimetype: media.mime,
        });
      } else if (type === "sticker") {
        sent = await sock.sendMessage(jid, { sticker: media.buf });
      } else {
        sent = await sock.sendMessage(jid, {
          document: media.buf,
          mimetype: media.mime || "application/octet-stream",
          fileName: (opts?.fileName || "").trim() || "file",
          caption: caption || undefined,
        });
      }
      rememberMessage(sent?.key, sent?.message);
      // Stay offline-ish so the phone still gets push notifications
      try {
        await sock.sendPresenceUpdate("unavailable");
      } catch {
        /* optional */
      }
      const mid = sent?.key?.id || "";
      log.info({ accountId, jid, type, bytes: media.buf.length }, "media sent");
      return mid;
    },
    sendButtons: async (jid, text, buttons) => {
      if (!sock || !connected) throw new Error("socket not connected");
      const nativeButtons = toNativeButtons(buttons || []);
      if (!nativeButtons.length) return sendTextNow(jid, text);
      await ensurePresenceSub(jid);
      await stopComposing(jid);
      const sent = await sock.sendMessage(jid, {
        interactive: { body: text, nativeFlow: { buttons: nativeButtons } },
      });
      rememberMessage(sent?.key, sent?.message);
      try {
        await sock.sendPresenceUpdate("unavailable");
      } catch {
        /* optional */
      }
      const mid = sent?.key?.id || "";
      log.info({ accountId, jid, buttons: nativeButtons.length }, "buttons sent");
      return mid;
    },
    sendReaction: async (jid, messageId, emoji, fromMe) => {
      if (!sock || !connected) throw new Error("socket not connected");
      const emojiTrim = (emoji || "").trim();
      const key: WAMessageKey = { remoteJid: jid, id: messageId, fromMe: !!fromMe };
      await ensurePresenceSub(jid);
      // Empty text clears an existing reaction — both are valid
      const sent = await sock.sendMessage(jid, {
        react: { text: emojiTrim, key },
      });
      rememberMessage(sent?.key, sent?.message);
      try {
        await sock.sendPresenceUpdate("unavailable");
      } catch {
        /* optional */
      }
      log.info({ accountId, jid, messageId, emoji: emojiTrim }, "reaction sent");
      return sent?.key?.id || "";
    },
    sendEdit: async (jid, messageId, newText, fromMe) => {
      if (!sock || !connected) throw new Error("socket not connected");
      const text = (newText || "").trim();
      if (!text) throw new Error("edit text required");
      const key: WAMessageKey = { remoteJid: jid, id: messageId, fromMe: !!fromMe };
      await ensurePresenceSub(jid);
      await stopComposing(jid);
      const sent = await sock.sendMessage(jid, { text, edit: key });
      rememberMessage(sent?.key, sent?.message);
      try {
        await sock.sendPresenceUpdate("unavailable");
      } catch {
        /* optional */
      }
      log.info({ accountId, jid, messageId }, "message edited");
      return sent?.key?.id || "";
    },
    sendRevoke: async (jid, messageId, fromMe) => {
      if (!sock || !connected) throw new Error("socket not connected");
      const key: WAMessageKey = { remoteJid: jid, id: messageId, fromMe: !!fromMe };
      await ensurePresenceSub(jid);
      const sent = await sock.sendMessage(jid, { delete: key });
      rememberMessage(sent?.key, sent?.message);
      try {
        await sock.sendPresenceUpdate("unavailable");
      } catch {
        /* optional */
      }
      log.info({ accountId, jid, messageId }, "message revoked");
      return sent?.key?.id || "";
    },
    listCatalog: async () => {
      if (!sock || !connected) throw new Error("socket not connected");
      const products: CatalogProduct[] = [];
      let cursor: string | undefined;
      for (let page = 0; page < 5 && (page === 0 || cursor); page++) {
        const res = await sock.getCatalog({ limit: 50, cursor });
        for (const p of res.products || []) {
          if (p.isHidden) continue;
          products.push({
            id: p.id,
            name: p.name || "",
            description: p.description || "",
            price: typeof p.price === "number" ? p.price : 0,
            currency: p.currency || "",
            image_url: pickProductImage(p.imageUrls as Record<string, string> | undefined),
            url: p.url || "",
            availability: p.availability || "",
          });
        }
        cursor = res.nextPageCursor;
      }
      log.info({ accountId, count: products.length }, "catalog read");
      return products;
    },
    sendProduct: async (jid, product, body) => {
      if (!sock || !connected) throw new Error("socket not connected");
      if (!product?.id) throw new Error("product id required");
      // WhatsApp builds the card image via prepareWAMessageMedia — an imageless
      // card is not sendable, so fall back to a text announcement.
      if (!product.image_url) {
        const priceTag =
          product.price || product.currency
            ? ` — ${(product.price / 1000).toLocaleString("fa-IR")} ${product.currency || ""}`.trimEnd()
            : "";
        const text = `${product.name || "محصول"}${priceTag}`;
        return sendTextNow(jid, (body || "").trim() ? `${(body || "").trim()}\n\n${text}` : text);
      }
      const user = sock.user as { id?: string; jid?: string } | undefined;
      const ownerJid = preferPnJid(user?.id, user?.jid) || stripDevice(user?.id || "");
      await ensurePresenceSub(jid);
      await stopComposing(jid);
      const sent = await sock.sendMessage(jid, {
        product: {
          productId: product.id,
          title: (product.name || "").slice(0, 100),
          description: (product.description || "").slice(0, 200) || undefined,
          currencyCode: product.currency || undefined,
          priceAmount1000: Math.max(0, Math.round(product.price || 0)),
          productImage: { url: product.image_url },
        },
        ...(ownerJid ? { businessOwnerJid: ownerJid } : {}),
        body: (body || "").trim() || undefined,
      });
      rememberMessage(sent?.key, sent?.message);
      try {
        await sock.sendPresenceUpdate("unavailable");
      } catch {
        /* optional */
      }
      const mid = sent?.key?.id || "";
      log.info({ accountId, jid, productId: product.id }, "product sent");
      return mid;
    },
    sendLocation: async (jid, lat, lng, name, address) => {
      if (!sock || !connected) throw new Error("socket not connected");
      if (!Number.isFinite(lat) || !Number.isFinite(lng)) {
        throw new Error("invalid coordinates");
      }
      await ensurePresenceSub(jid);
      await stopComposing(jid);
      const sent = await sock.sendMessage(jid, {
        location: {
          degreesLatitude: lat,
          degreesLongitude: lng,
          ...(name ? { name: name.slice(0, 200) } : {}),
          ...(address ? { address: address.slice(0, 300) } : {}),
        },
      });
      rememberMessage(sent?.key, sent?.message);
      try {
        await sock.sendPresenceUpdate("unavailable");
      } catch {
        /* optional */
      }
      log.info({ accountId, jid, lat, lng }, "location sent");
      return sent?.key?.id || "";
    },
    requestLocation: async (jid) => {
      if (!sock || !connected) throw new Error("socket not connected");
      await ensurePresenceSub(jid);
      await stopComposing(jid);
      const sent = await sock.sendMessage(jid, { requestLocation: true });
      rememberMessage(sent?.key, sent?.message);
      try {
        await sock.sendPresenceUpdate("unavailable");
      } catch {
        /* optional */
      }
      log.info({ accountId, jid }, "location request sent");
      return sent?.key?.id || "";
    },
    sendPoll: async (jid, name, values, selectableCount) => {
      if (!sock || !connected) throw new Error("socket not connected");
      const clean = (values || []).map((v) => (v || "").trim()).filter(Boolean);
      if (!name.trim() || clean.length < 2) {
        throw new Error("poll needs a name and at least two options");
      }
      await ensurePresenceSub(jid);
      await stopComposing(jid);
      const sent = await sock.sendMessage(jid, {
        poll: {
          name: name.trim().slice(0, 255),
          values: clean.slice(0, 12),
          selectableCount: Math.max(1, Math.min(12, selectableCount || 1)),
        },
      });
      rememberMessage(sent?.key, sent?.message);
      if (sent) rememberPoll(sent);
      try {
        await sock.sendPresenceUpdate("unavailable");
      } catch {
        /* optional */
      }
      log.info({ accountId, jid, options: clean.length }, "poll sent");
      return sent?.key?.id || "";
    },
    sendScheduledText: async (jid, text, scheduledAtSec) => {
      if (!sock || !connected) throw new Error("socket not connected");
      const t = (text || "").trim();
      if (!t) throw new Error("text required");
      if (!(scheduledAtSec > Date.now() / 1000 + 60)) {
        throw new Error("scheduled time must be in the future");
      }
      await ensurePresenceSub(jid);
      await stopComposing(jid);
      const sent = await sock.sendMessage(jid, { text: t }, { scheduledTimestamp: scheduledAtSec });
      rememberMessage(sent?.key, sent?.message);
      try {
        await sock.sendPresenceUpdate("unavailable");
      } catch {
        /* optional */
      }
      log.info({ accountId, jid, scheduledAt: scheduledAtSec }, "message scheduled");
      return sent?.key?.id || "";
    },
    subscribePresence: async (jid: string) => {
      await ensurePresenceSub(jid);
    },
    listAgents: async () => {
      if (!sock || !connected) return [];
      try {
        const agents = await sock.getAgents();
        for (const a of agents || []) rememberAgent(a);
        return agents || [];
      } catch (err) {
        log.warn({ err, accountId }, "getAgents failed");
        return [...agentDir.values()];
      }
    },
    assignChat: async (jid, agentId) => {
      if (!sock || !connected) throw new Error("socket not connected");
      const id = (agentId || "").trim();
      if (!id) throw new Error("agent id required");
      await sock.assignChat(jid, id);
      log.info({ accountId, jid, agentId: id }, "chat assigned");
    },
    unassignChat: async (jid) => {
      if (!sock || !connected) throw new Error("socket not connected");
      await sock.unassignChat(jid);
      log.info({ accountId, jid }, "chat unassigned");
    },
    resolveUsername: async (username, key) => {
      if (!sock || !connected) throw new Error("socket not connected");
      const u = (username || "").trim();
      if (!u) throw new Error("username required");
      const result = await sock.resolveUsername(u, key ? { key } : undefined);
      log.info(
        { accountId, username: u, found: !!result, keyRequired: !!result && "keyRequired" in result },
        "username resolved"
      );
      return result;
    },
    fetchUsernames: async (jids) => {
      if (!sock || !connected || !jids.length) return [];
      try {
        return await sock.fetchUsernames(...jids);
      } catch (err) {
        log.warn({ err, accountId }, "fetchUsernames failed");
        return [];
      }
    },
    getBusinessProfile: async () => {
      if (!sock || !connected) throw new Error("socket not connected");
      // getBusinessProfile wants the PN jid; creds.me.id is the PN identity,
      // sock.user.id is often an @lid alias
      const me = sock?.authState?.creds?.me?.id || sock?.user?.id || "";
      if (!me) return null;
      try {
        const p = await sock.getBusinessProfile(me);
        if (!p || typeof p !== "object") return null;
        return p as Record<string, unknown>;
      } catch (err) {
        log.warn({ err, accountId }, "getBusinessProfile failed");
        return null;
      }
    },
    updateBusinessProfile: async (patch) => {
      if (!sock || !connected) throw new Error("socket not connected");
      await sock.updateBussinesProfile(patch as Parameters<typeof sock.updateBussinesProfile>[0]);
      log.info({ accountId, keys: Object.keys(patch) }, "business profile updated");
    },
    updateAbout: async (text) => {
      if (!sock || !connected) throw new Error("socket not connected");
      // installed typing takes no opts param — plain string sets About
      await sock.updateProfileStatus(text);
      log.info({ accountId }, "about updated");
    },
    fetchAbout: async () => {
      if (!sock || !connected) return null;
      const me = sock?.authState?.creds?.me?.id || sock?.user?.id || "";
      if (!me) return null;
      try {
        const rows = await sock.fetchStatus(me);
        const first = Array.isArray(rows) ? rows[0] : undefined;
        const status = (first as { status?: unknown } | undefined)?.status;
        return typeof status === "string" ? status : null;
      } catch (err) {
        log.warn({ err, accountId }, "fetchStatus (own about) failed");
        return null;
      }
    },
    sendPresence: async (state: string, jid?: string) => {
      await broadcastPresence(state, jid);
    },
    /** Kill the composing simulator for a chat and send "paused" — used when the
     * reply pipeline decides no message will be sent for a chat. */
    stopComposing: async (jid: string) => {
      await stopComposing(jid);
    },
    listGroups: async () => {
      if (!sock || !connected) return [];
      const all = await sock.groupFetchAllParticipating();
      return Object.values(all)
        .map((g) => ({
          jid: g.id,
          subject: g.subject || "",
          size: g.participants?.length || 0,
          owner: (g as { owner?: string }).owner || "",
        }))
        .sort((a, b) => (a.subject || a.jid).localeCompare(b.subject || b.jid, "fa"));
    },
    groupParticipants: async (jid: string) => {
      if (!sock || !connected) return { subject: "", participants: [] };
      const meta = await sock.groupMetadata(jid);
      // ============================================================
      // NAME RESOLUTION — INTENTIONALLY LOCAL-ONLY
      // ============================================================
      // We resolve display names from the in-memory `sock.contacts` cache.
      // This is a plain object lookup — it makes ZERO network requests to
      // WhatsApp. The cache is populated passively by the server (push
      // notifications, contact cards in messages, etc.), so any contact
      // we've ever interacted with is usually already there.
      //
      // DO NOT replace this with per-participant `sock.getContactInfo(jid)`,
      // `sock.onWhatsApp(jids)`, `sock.profilePictureUrl(jid)` or any other
      // per-user IQ/HTTP call inside a loop. A 500-member group would mean
      // 500 round-trips to WhatsApp in seconds, which is the exact pattern
      // their anti-abuse classifier flags as enumeration. See:
      //   https://github.com/WhiskeySockets/Baileys/issues/1869
      //   https://github.com/kobie3717/baileys-antiban  (community guidance)
      //
      // The lookup tries every identifier we have for the contact
      // (pnJid, raw id, lid) because Baileys may key the cache by any of
      // them depending on how the contact was first observed.
      // ============================================================
      const contacts = (sock as unknown as {
        contacts?: Record<string, { name?: string; pushname?: string; verifiedName?: string }>;
      }).contacts;
      const lookupName = (key: string): string => {
        if (!contacts || !key) return "";
        const c = contacts[key];
        if (!c) return "";
        return (c.verifiedName || c.name || c.pushname || "").trim();
      };
      const participants = (meta.participants || []).map((p) => {
        const raw = p as {
          id: string;
          lid?: string;
          jid?: string;
          phoneNumber?: string;
          notify?: string;
          name?: string;
          admin?: string | null;
        };
        const phone =
          phoneFromJid(raw.jid) ||
          phoneFromJid(raw.phoneNumber) ||
          (isPnJid(raw.id) ? phoneFromJid(raw.id) : "");
        const pnJid = phone
          ? `${phone}@s.whatsapp.net`
          : isPnJid(raw.id)
            ? stripDevice(raw.id)
            : raw.jid
              ? stripDevice(raw.jid)
              : "";
        // Resolve a human-friendly name. Prefer the metadata-provided
        // `notify` / `name`, then the contact cache by pnJid, raw.id, or
        // the LID — whichever the cache happens to use as a key.
        const name =
          (raw.notify && raw.notify.trim()) ||
          (raw.name && raw.name.trim()) ||
          lookupName(pnJid) ||
          lookupName(raw.id) ||
          (raw.lid ? lookupName(raw.lid) : "") ||
          "";
        return {
          id: raw.id,
          lid: raw.lid || (isLidJid(raw.id) ? stripDevice(raw.id) : ""),
          jid: pnJid,
          phone: phone || "",
          name,
          admin: raw.admin || null,
          is_admin: !!raw.admin,
        };
      });
      return {
        subject: meta.subject || "",
        participants,
      };
    },
  };
}
