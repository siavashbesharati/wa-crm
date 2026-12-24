import pino from "pino";
import { api, type ClaimedJob } from "./api-client.js";
import type { SessionHandle } from "./session.js";

const log = pino({ level: process.env.LOG_LEVEL || "info" });

/** Last successful/attempted outbound per account — used for random inter-send gaps. */
const lastOutboundAt = new Map<string, number>();

/** Random pause between outbound sends (ms). */
function randomSendDelayMs(): number {
  const min = Number(process.env.WA_SEND_DELAY_MIN_MS || 4000);
  const max = Number(process.env.WA_SEND_DELAY_MAX_MS || 12000);
  const lo = Math.max(500, Math.min(min, max));
  const hi = Math.max(lo, max);
  return lo + Math.floor(Math.random() * (hi - lo + 1));
}

function sleep(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function respectSendGap(accountId: string) {
  const prev = lastOutboundAt.get(accountId) || 0;
  if (!prev) return;
  const gap = randomSendDelayMs();
  const wait = gap - (Date.now() - prev);
  if (wait > 200) {
    log.info({ accountId, waitMs: wait }, "outbound send delay");
    await sleep(wait);
  }
}

function resolveJid(job: ClaimedJob): string {
  const jid = (job.target_jid || "").trim();
  if (jid.includes("@")) return jid;
  const name = (job.target_name || "").trim();
  if (name.includes("@")) return name;
  const digits = name.replace(/[^\d+]/g, "");
  if (digits.length >= 8) return `${digits.replace(/^\+/, "")}@s.whatsapp.net`;
  return "";
}

export async function claimAndSend(session: SessionHandle): Promise<number> {
  if (!session.connected) return 0;
  let jobs: ClaimedJob[] = [];
  try {
    // One at a time so inter-message delay is respected
    const res = await api.claimJobs(session.accountId, 1);
    jobs = res.jobs || [];
  } catch (err) {
    log.warn({ err, accountId: session.accountId }, "claim failed");
    return 0;
  }
  let sent = 0;
  for (const job of jobs) {
    await respectSendGap(session.accountId);
    const jid = resolveJid(job);
    try {
      if (!jid) throw new Error(`no jid for job ${job.id} target=${job.target_name}`);
      const buttons = Array.isArray(job.buttons) ? job.buttons : [];
      const product = job.product && job.product.id ? job.product : null;
      const poll = job.poll && job.poll.name && (job.poll.values || []).length >= 2 ? job.poll : null;
      const location = job.location || null;
      let waId: string;
      if (job.media_type && job.media_url) {
        waId = await session.sendMedia(jid, job.media_type, job.media_url, {
          caption: job.body || "",
          fileName: job.media_name || "",
        });
      } else if (product) {
        waId = await session.sendProduct(jid, product, job.body || "");
      } else if (poll) {
        waId = await session.sendPoll(jid, poll.name, poll.values, poll.selectable_count);
      } else if (location?.request) {
        waId = await session.requestLocation(jid);
      } else if (location) {
        waId = await session.sendLocation(jid, location.lat, location.lng, location.name || "", location.address || "");
      } else if (job.scheduled_at) {
        waId = await session.sendScheduledText(jid, job.body || "", job.scheduled_at);
      } else if (buttons.length) {
        waId = await session.sendButtons(jid, job.body || "", buttons);
      } else {
        waId = await session.sendText(jid, job.body || "");
      }
      await api.completeJob(job.id, true, "", waId || "");
      lastOutboundAt.set(session.accountId, Date.now());
      const kind = job.media_type
        ? job.media_type
        : product
          ? "product"
          : poll
            ? "poll"
            : location
              ? location.request
                ? "location_request"
                : "location"
              : job.scheduled_at
                ? "scheduled"
                : buttons.length
                  ? "buttons"
                  : "text";
      log.info(
        { accountId: session.accountId, jobId: job.id, jid, waId, kind },
        "sent"
      );
      sent += 1;
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      lastOutboundAt.set(session.accountId, Date.now());
      log.error({ err, jobId: job.id }, "send failed");
      try {
        await api.completeJob(job.id, false, msg.slice(0, 500));
      } catch {
        /* ignore */
      }
    }
  }
  return sent;
}
