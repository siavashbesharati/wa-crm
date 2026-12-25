import { config } from "./config.js";

export type WaSessionInfo = {
  id: string;
  org_id: string;
  label: string;
  external_id: string;
  wa_jid: string;
  pairing_state: string;
  status: string;
};

export type AuthState = {
  account_id: string;
  creds_json: string;
  keys_json: string;
};

export type OutboundButton = {
  /** url | copy | reply */
  type: string;
  label: string;
  value?: string;
};

/** One product of the linked WhatsApp Business catalog. */
export type CatalogProduct = {
  id: string;
  name: string;
  description: string;
  /** price × 1000, exactly as WhatsApp reports it */
  price: number;
  currency: string;
  image_url: string;
  url: string;
  availability: string;
};

export type ClaimedJob = {
  id: string;
  account_id: string;
  lead_id: string | null;
  target_name: string;
  target_jid: string;
  body: string;
  sender_type: string;
  status: string;
  trace_id?: string;
  media_type?: string;
  media_url?: string;
  media_name?: string;
  buttons?: OutboundButton[] | null;
  product?: CatalogProduct | null;
  poll?: { name: string; values: string[]; selectable_count?: number } | null;
  location?: {
    lat: number;
    lng: number;
    name?: string;
    address?: string;
    request?: boolean;
  } | null;
  /** Unix seconds — when set, WhatsApp posts the text at that time. */
  scheduled_at?: number;
};

async function request<T>(
  method: string,
  path: string,
  body?: unknown
): Promise<T> {
  const res = await fetch(`${config.apiBaseUrl}${path}`, {
    method,
    headers: {
      "Content-Type": "application/json",
      "X-Connector-Key": config.connectorKey,
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`${method} ${path} → ${res.status} ${text.slice(0, 300)}`);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const api = {
  listSessions: () => request<WaSessionInfo[]>("GET", "/internal/wa/sessions"),
  getAuth: (accountId: string) =>
    request<AuthState>("GET", `/internal/wa/sessions/${accountId}/auth`),
  putAuth: (accountId: string, creds_json: string, keys_json: string) =>
    request<AuthState>("PUT", `/internal/wa/sessions/${accountId}/auth`, {
      creds_json,
      keys_json,
    }),
  clearAuth: (accountId: string) =>
    request<{ ok: boolean }>("DELETE", `/internal/wa/sessions/${accountId}/auth`),
  putPairState: (
    accountId: string,
    payload: {
      pairing_state: string;
      qr_payload?: string;
      wa_jid?: string;
      status?: string;
      external_id?: string;
      pair_error?: string;
    }
  ) => request("PUT", `/internal/wa/sessions/${accountId}/pair-state`, payload),
  heartbeat: (accountId: string) =>
    request<{ ok: boolean }>("POST", `/internal/wa/sessions/${accountId}/heartbeat`),
  ingest: (accountId: string, body: Record<string, unknown>) =>
    request<{
      id?: string;
      job_id?: string;
      auto_reply_status?: string;
      auto_reply_reason?: string;
    }>("POST", `/internal/wa/sessions/${accountId}/ingest`, body),
  claimJobs: (accountId: string, limit = 5) =>
    request<{ jobs: ClaimedJob[] }>(
      "POST",
      `/internal/wa/jobs/claim?account_id=${encodeURIComponent(accountId)}&limit=${limit}`
    ),
  completeJob: (
    jobId: string,
    ok: boolean,
    error = "",
    externalMessageId = ""
  ) =>
    request(
      "POST",
      `/internal/wa/jobs/${jobId}/complete?ok=${ok ? "true" : "false"}&error=${encodeURIComponent(
        error
      )}&external_message_id=${encodeURIComponent(externalMessageId)}`
    ),
  reportMessageStatus: (
    accountId: string,
    payload: { external_message_id: string; status: string | number }
  ) => request("POST", `/internal/wa/sessions/${accountId}/message-status`, payload),
  /** Push a WhatsApp Business chat-assignment change so the CRM mirrors it. */
  ingestAssignment: (
    accountId: string,
    payload: {
      account_id: string;
      external_chat_id: string;
      agent_id: string;
      agent_name?: string;
    }
  ) =>
    request<{ ok: boolean; lead_id?: string; assignee_id?: string | null }>(
      "POST",
      `/internal/wa/chat-assignment`,
      payload
    ),
  /** Push a contact's WhatsApp username (null = removed) onto its lead. */
  reportUsername: (
    accountId: string,
    payload: { jid: string; username: string | null }
  ) =>
    request<{ ok: boolean; lead_id?: string | null }>(
      "POST",
      `/internal/wa/contact-username`,
      payload
    ),
  /** Push a WhatsApp Business label definition (labels.edit / app-state sync). */
  reportLabel: (
    accountId: string,
    payload: {
      account_id: string;
      labels: Array<{
        id: string;
        name: string;
        color: string;
        predefined_id?: string | null;
        deleted: boolean;
      }>;
    }
  ) => request<{ ok: boolean; count: number }>("POST", `/internal/wa/labels`, payload),
  /** Push a label attached to / removed from a chat (labels.association, chat type). */
  reportLabelAssociation: (
    accountId: string,
    payload: { account_id: string; chat_id: string; label_id: string; action: "add" | "remove" }
  ) =>
    request<{ ok: boolean; lead_id?: string | null; tags?: string[] }>(
      "POST",
      `/internal/wa/label-association`,
      payload
    ),
  reportPresence: (
    accountId: string,
    payload: { chat_jid: string; state: string; ttl_sec?: number; last_seen?: number }
  ) => request("POST", `/internal/wa/sessions/${accountId}/presence`, payload),
  getPairCommand: (accountId: string) =>
    request<{
      account_id: string;
      pairing_state: string;
      status: string;
      wa_jid: string;
      phone?: string;
      pair_mode?: string;
    }>("GET", `/internal/wa/sessions/${accountId}/pair-command`),
};
