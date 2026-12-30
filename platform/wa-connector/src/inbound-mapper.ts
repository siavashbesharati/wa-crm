import type { proto, WAMessage } from "@whiskeysockets/baileys";
import { phoneFromJid, resolveChatIdentity } from "./jid.js";

/** Unwrap ephemeral / view-once wrappers Baileys nests around real content. */
export function unwrapMessage(msg: proto.IMessage | null | undefined): proto.IMessage | null | undefined {
  if (!msg) return msg;
  const anyMsg = msg as Record<string, { message?: proto.IMessage } | undefined>;
  for (const key of [
    "ephemeralMessage",
    "viewOnceMessage",
    "viewOnceMessageV2",
    "viewOnceMessageV2Extension",
    "documentWithCaptionMessage",
    "editedMessage",
  ]) {
    const nested = anyMsg[key]?.message;
    if (nested) return unwrapMessage(nested);
  }
  return msg;
}

function extractText(msg: proto.IMessage | null | undefined): string {
  const m = unwrapMessage(msg);
  if (!m) return "";
  if (m.conversation) return m.conversation;
  if (m.extendedTextMessage?.text) return m.extendedTextMessage.text;
  if (m.imageMessage?.caption) return m.imageMessage.caption;
  if (m.videoMessage?.caption) return m.videoMessage.caption;
  if (m.documentMessage?.caption) return m.documentMessage.caption || m.documentMessage.fileName || "";
  if (m.buttonsResponseMessage?.selectedDisplayText) {
    return m.buttonsResponseMessage.selectedDisplayText;
  }
  if (m.templateButtonReplyMessage?.selectedDisplayText) {
    return m.templateButtonReplyMessage.selectedDisplayText;
  }
  if (m.listResponseMessage?.title) return m.listResponseMessage.title;
  // Reactions are often a single emoji — keep them as real text
  if (m.reactionMessage?.text) return m.reactionMessage.text;
  const interactive = (m as { interactiveResponseMessage?: { body?: { text?: string } } })
    .interactiveResponseMessage;
  if (interactive?.body?.text) return interactive.body.text;
  return "";
}

const MEDIA_LABEL_FA: Record<string, string> = {
  image: "تصویر",
  audio: "پیام صوتی",
  video: "ویدیو",
  document: "سند",
  sticker: "استیکر",
  reaction: "واکنش",
  contact: "مخاطب",
  location: "موقعیت",
  unknown: "رسانه",
};

function mediaTypeOf(msg: proto.IMessage | null | undefined): string {
  const m = unwrapMessage(msg);
  if (!m) return "";
  if (m.imageMessage) return "image";
  if (m.audioMessage) return "audio";
  if (m.videoMessage) return "video";
  if (m.documentMessage) return "document";
  if (m.stickerMessage) return "sticker";
  if (m.reactionMessage) return "reaction";
  if (m.contactMessage || m.contactsArrayMessage) return "contact";
  if (m.locationMessage || m.liveLocationMessage) return "location";
  if (getPollCreation(m)) return "poll";
  // Real text-bearing types
  if (
    m.conversation ||
    m.extendedTextMessage ||
    m.buttonsResponseMessage ||
    m.listResponseMessage ||
    m.templateButtonReplyMessage
  ) {
    return "text";
  }
  // Protocol / empty envelopes — not useful chat content
  return "";
}

const POLL_FIELDS = [
  "pollCreationMessage",
  "pollCreationMessageV2",
  "pollCreationMessageV3",
  "pollCreationMessageV4",
  "pollCreationMessageV5",
] as const;

/** Poll name + option names, from whichever pollCreation variant arrived. */
export function getPollCreation(
  msg: proto.IMessage | null | undefined
): { name: string; options: string[] } | null {
  const m = unwrapMessage(msg);
  if (!m) return null;
  const anyM = m as Record<
    string,
    { name?: string; options?: Array<{ optionName?: string }> | null } | undefined
  >;
  for (const field of POLL_FIELDS) {
    const poll = anyM[field];
    if (poll?.name) {
      return {
        name: poll.name,
        options: (poll.options || [])
          .map((o) => o.optionName || "")
          .filter(Boolean),
      };
    }
  }
  return null;
}

function placeholderFor(mType: string): string {
  const label = MEDIA_LABEL_FA[mType] || MEDIA_LABEL_FA.unknown;
  return `[${label}]`;
}

export type IngestPayload = {
  account_id: string;
  chat_name: string;
  body: string;
  direction: "inbound" | "outbound";
  phone: string;
  group_id: string;
  external_chat_id: string;
  /** WhatsApp @lid when known (even if external_chat_id is PN). */
  wa_lid: string;
  chat_type: "pv" | "group";
  external_message_id: string;
  sender_type: "customer" | "agent" | "ai" | "system";
  media_type: string;
  media_url: string;
  trace_id: string;
  suppress_auto_reply?: boolean;
};

/**
 * When WhatsApp says the message was sent, in unix seconds. 0 when it carries no usable
 * time. Baileys hands this over as a number or a Long depending on the protobuf path.
 */
export function messageTimestampSec(waMsg: WAMessage): number {
  const raw = waMsg.messageTimestamp as unknown;
  let v = 0;
  if (typeof raw === "number") v = raw;
  else if (raw && typeof (raw as { toNumber?: () => number }).toNumber === "function") {
    v = (raw as { toNumber: () => number }).toNumber();
  }
  if (v > 1e11) v = Math.floor(v / 1000);
  return v > 1e9 ? v : 0;
}

/** Seconds since WhatsApp sent the message; Infinity when it carries no time to judge. */
export function messageAgeSec(waMsg: WAMessage): number {
  const secs = messageTimestampSec(waMsg);
  if (!secs) return Number.POSITIVE_INFINITY;
  return Math.max(0, (Date.now() - secs * 1000) / 1000);
}

export function mapBaileysMessage(
  accountId: string,
  waMsg: WAMessage,
  opts?: { mediaUrl?: string; transcribedBody?: string }
): IngestPayload | null {
  const key = waMsg.key as typeof waMsg.key & {
    senderPn?: string;
    senderLid?: string;
    participantPn?: string;
    participantLid?: string;
    remoteJidAlt?: string;
    participantAlt?: string;
  };
  if (!key?.remoteJid || !key.id) return null;
  // Ignore status / broadcast
  if (key.remoteJid === "status@broadcast") return null;
  const remoteJid = key.remoteJid;
  const isGroup = remoteJid.endsWith("@g.us");
  const fromMe = !!key.fromMe;
  const text = (opts?.transcribedBody || extractText(waMsg.message)).trim();
  const mType = mediaTypeOf(waMsg.message);

  // Skip empty protocol noise (never store "[]")
  if (!text && (!mType || mType === "text")) return null;

  const identity = resolveChatIdentity(key, isGroup);
  const pushName = (waMsg.pushName || "").trim();
  // Groups must use a stable group identity — never the sender pushName
  // (that would merge the private contact chat with the group).
  let chatName: string;
  let bodyText = text || (mType && mType !== "text" ? placeholderFor(mType) : "");
  // Locations and polls carry their content outside the text field — build a
  // readable plain-text body (maps link / option list) and ship them as text
  // so the panel renders them with clickable links.
  const unwrapped = unwrapMessage(waMsg.message);
  if (mType === "location") {
    const loc = unwrapped?.locationMessage || unwrapped?.liveLocationMessage || null;
    const lat = loc?.degreesLatitude ?? 0;
    const lng = loc?.degreesLongitude ?? 0;
    const label = (unwrapped?.locationMessage?.name || unwrapped?.locationMessage?.address || "").trim();
    bodyText = `${label ? `📍 ${label}\n` : "📍 "}` + `https://maps.google.com/?q=${lat},${lng}`;
  } else if (mType === "poll") {
    const poll = getPollCreation(waMsg.message);
    if (!poll) return null;
    bodyText = `📊 ${poll.name}\n${poll.options.map((o) => `• ${o}`).join("\n")}`;
  }
  if (!bodyText || bodyText === "[]") return null;

  if (isGroup) {
    chatName = identity.externalChatId || remoteJid;
    if (pushName && bodyText && !fromMe) {
      bodyText = `${pushName}: ${bodyText}`;
    }
  } else {
    chatName =
      pushName ||
      identity.phone ||
      phoneFromJid(identity.externalChatId) ||
      identity.lid ||
      remoteJid;
  }

  return {
    account_id: accountId,
    chat_name: chatName || remoteJid,
    body: bodyText,
    direction: fromMe ? "outbound" : "inbound",
    phone: isGroup ? "" : identity.phone,
    group_id: identity.groupId,
    external_chat_id: identity.externalChatId,
    wa_lid: isGroup ? "" : identity.lid || "",
    chat_type: isGroup ? "group" : "pv",
    external_message_id: `wa:${key.id}`,
    sender_type: fromMe ? "agent" : "customer",
    media_type:
      !mType || mType === "text" || mType === "location" || mType === "poll" ? "" : mType,
    media_url: opts?.mediaUrl || "",
    trace_id: "",
  };
}

const REVOKE_TYPE = 0;
const MESSAGE_EDIT_TYPE = 14;
const REVOKED_PLACEHOLDER = "[این پیام حذف شد]";

/**
 * Inbound edits/revocations arrive as bare protocolMessage envelopes
 * (REVOKE=0 / MESSAGE_EDIT=14). mapBaileysMessage returns null for these —
 * this mapper turns them into ingest payloads that mutate the target row.
 */
export function mapBaileysProtocolMessage(
  accountId: string,
  waMsg: WAMessage
): IngestPayload | null {
  const key = waMsg.key as typeof waMsg.key & {
    senderPn?: string;
    senderLid?: string;
    participantPn?: string;
    participantLid?: string;
    remoteJidAlt?: string;
    participantAlt?: string;
  };
  if (!key?.remoteJid || !key.id) return null;
  if (key.remoteJid === "status@broadcast") return null;
  const protocol = waMsg.message?.protocolMessage;
  if (!protocol) return null;
  const isRevoke = protocol.type === REVOKE_TYPE;
  const isEdit = protocol.type === MESSAGE_EDIT_TYPE;
  if (!isRevoke && !isEdit) return null;
  const targetId = protocol.key?.id;
  if (!targetId) return null;

  const remoteJid = key.remoteJid;
  const isGroup = remoteJid.endsWith("@g.us");
  const fromMe = !!key.fromMe;
  const identity = resolveChatIdentity(key, isGroup);
  const pushName = (waMsg.pushName || "").trim();

  let chatName: string;
  let bodyText: string;
  if (isRevoke) {
    bodyText = REVOKED_PLACEHOLDER;
    chatName = isGroup
      ? identity.externalChatId || remoteJid
      : pushName || identity.phone || phoneFromJid(identity.externalChatId) || identity.lid || remoteJid;
  } else {
    const newText = extractText(protocol.editedMessage).trim();
    if (!newText) return null;
    bodyText = newText;
    chatName = isGroup
      ? identity.externalChatId || remoteJid
      : pushName || identity.phone || phoneFromJid(identity.externalChatId) || identity.lid || remoteJid;
  }

  return {
    account_id: accountId,
    chat_name: chatName || remoteJid,
    body: bodyText,
    direction: fromMe ? "outbound" : "inbound",
    phone: isGroup ? "" : identity.phone,
    group_id: identity.groupId,
    external_chat_id: identity.externalChatId,
    wa_lid: isGroup ? "" : identity.lid || "",
    chat_type: isGroup ? "group" : "pv",
    external_message_id: `wa:${targetId}`,
    sender_type: fromMe ? "agent" : "customer",
    media_type: isRevoke ? "revoke" : "edit",
    media_url: "",
    trace_id: "",
    suppress_auto_reply: true,
  };
}
