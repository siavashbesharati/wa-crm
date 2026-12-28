/**
 * Database-backed Baileys AuthenticationState (production pattern).
 *
 * Prefer this over useMultiFileAuthState — creds + Signal keys are stored
 * encrypted in the API (wa_auth_states) and reloaded on every connector restart
 * so users do not re-scan QR / re-enter pairing code.
 *
 * Requirements from Baileys session docs:
 * - Persist BOTH creds and keys together (BufferJSON for Buffer/Uint8Array)
 * - keys.set must write (or delete null entries) BEFORE resolving
 * - Listen for creds.update and save promptly
 * - Wrap keys with makeCacheableSignalKeyStore in the socket (session.ts)
 */
import {
  initAuthCreds,
  BufferJSON,
  proto,
  type AuthenticationCreds,
  type AuthenticationState,
  type SignalDataTypeMap,
} from "@whiskeysockets/baileys";
import { createHash } from "node:crypto";
import pino from "pino";
import { api } from "./api-client.js";

const log = pino({ level: process.env.LOG_LEVEL || "info" });

type KeyStore = {
  [T in keyof SignalDataTypeMap]?: { [id: string]: SignalDataTypeMap[T] };
};

function parseJson<T>(raw: string, fallback: T): T {
  if (!raw) return fallback;
  try {
    return JSON.parse(raw, BufferJSON.reviver) as T;
  } catch (err) {
    log.warn({ err }, "auth JSON parse failed — starting fresh creds/keys");
    return fallback;
  }
}

export async function loadAuthState(accountId: string): Promise<{
  state: AuthenticationState;
  saveCreds: () => Promise<void>;
  flush: () => Promise<void>;
  hasPersistedSession: boolean;
}> {
  const remote = await api.getAuth(accountId);
  const creds: AuthenticationCreds = parseJson(remote.creds_json, initAuthCreds());
  const keys: KeyStore = parseJson(remote.keys_json, {});
  const hasPersistedSession = !!(remote.creds_json && remote.creds_json.length > 8);

  if (hasPersistedSession) {
    log.info(
      {
        accountId,
        registered: !!creds.registered,
        me: (creds.me as { id?: string } | undefined)?.id || "",
      },
      "loaded persisted WhatsApp auth"
    );
  } else {
    log.info({ accountId }, "no persisted auth — will need QR or pairing code");
  }

  /**
   * Serialize writes so concurrent keys.set / creds.update cannot race, and coalesce them:
   * the store is one whole-blob value, so persisting per change multiplies its size by the
   * write rate on the server side. saveCreds() only schedules — Baileys awaits keys.set, so
   * it must not block on the network. Durability comes from flush() (session stop) and the
   * process signal handler in index.ts.
   */
  const numEnv = (raw: string | undefined, fallback: number) => {
    const v = Number(raw);
    return Number.isFinite(v) && v > 0 ? v : fallback;
  };
  const debounceMs = Math.max(1000, numEnv(process.env.WA_AUTH_PERSIST_DEBOUNCE_MS, 15000));
  const maxWaitMs = Math.max(debounceMs, numEnv(process.env.WA_AUTH_PERSIST_MAX_WAIT_MS, 60000));

  let saveChain: Promise<void> = Promise.resolve();
  let timer: NodeJS.Timeout | null = null;
  let dirtySince = 0;
  let persistedFingerprint = "";

  const persistNow = async () => {
    const credsJson = JSON.stringify(creds, BufferJSON.replacer);
    const keysJson = JSON.stringify(keys, BufferJSON.replacer);
    const fingerprint = createHash("sha256").update(`${credsJson}\n${keysJson}`).digest("hex");
    if (fingerprint === persistedFingerprint) return;
    await api.putAuth(accountId, credsJson, keysJson);
    persistedFingerprint = fingerprint;
  };

  const arm = () => {
    if (timer) return;
    timer = setTimeout(() => {
      timer = null;
      void drain();
    }, debounceMs);
    timer.unref?.();
  };

  const drain = async (): Promise<void> => {
    if (timer) {
      clearTimeout(timer);
      timer = null;
    }
    dirtySince = 0;
    saveChain = saveChain.then(async () => {
      try {
        await persistNow();
      } catch (err) {
        // A lost write is retried by the next arm(), because a failed persistNow leaves the
        // fingerprint unset. Retrying here too keeps it from waiting on unrelated traffic.
        log.error({ err, accountId }, "persist auth failed — retrying in the next window");
        arm();
      }
    });
    await saveChain;
  };

  const saveCreds = async () => {
    const now = Date.now();
    if (!dirtySince) dirtySince = now;
    // A store that changes faster than the debounce still cannot stay unwritten forever.
    if (now - dirtySince >= maxWaitMs) {
      void drain();
      return;
    }
    arm();
  };

  const flush = async () => {
    await drain();
    await saveChain;
  };

  const state: AuthenticationState = {
    creds,
    keys: {
      get: async (type, ids) => {
        const data: { [id: string]: SignalDataTypeMap[typeof type] } = {};
        for (const id of ids) {
          const value = keys[type]?.[id];
          if (value == null) continue;
          if (type === "app-state-sync-key") {
            // v7: proto helpers keep only .create()/.encode()/.decode() — fromObject was removed
            data[id] = proto.Message.AppStateSyncKeyData.create(
              value as object
            ) as unknown as SignalDataTypeMap[typeof type];
          } else {
            data[id] = value as SignalDataTypeMap[typeof type];
          }
        }
        return data;
      },
      set: async (data) => {
        // Must persist before resolving (Baileys session docs).
        for (const type_ of Object.keys(data) as (keyof SignalDataTypeMap)[]) {
          const entries = data[type_];
          if (!entries) continue;
          const bucket = keys[type_] || (keys[type_] = {});
          for (const [id, value] of Object.entries(entries)) {
            if (value == null) {
              delete bucket[id];
            } else {
              bucket[id] = value as SignalDataTypeMap[typeof type_];
            }
          }
          if (Object.keys(bucket).length === 0) {
            delete keys[type_];
          }
        }
        await saveCreds();
      },
      clear: async () => {
        for (const k of Object.keys(keys) as (keyof SignalDataTypeMap)[]) {
          delete keys[k];
        }
        await saveCreds();
      },
    },
  };

  return { state, saveCreds, flush, hasPersistedSession };
}
