"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import Shell from "@/components/Shell";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Modal } from "@/components/ui/Modal";
import { PageLoading } from "@/components/ui/Spinner";
import { Switch } from "@/components/ui/Switch";
import { SearchSelect } from "@/components/ui/SearchSelect";
import { api } from "@/lib/api";
import { useMutation } from "@/lib/useApi";
import { useToast } from "@/components/ui/Toast";
import { STAGES } from "@/components/crm/shared";

type Persona = {
  id: string;
  name: string;
  agent_role: string;
  account_count: number;
  doc_count: number;
};

type GroupReplyMode = "off" | "keywords";

type Policy = {
  auto_send_enabled: boolean;
  group_auto_send_enabled: boolean;
  group_reply_mode: GroupReplyMode;
  group_keywords: string[];
  min_confidence: number;
  allowed_stages: string[];
  business_hours_only: boolean;
  hours_start: string;
  hours_end: string;
  agent_role: string;
  system_prompt: string;
  payment_guidance: string;
  fallback_message: string;
  auto_apply_stage: boolean;
  pause_bot_on_escalate: boolean;
};

type AiCredentials = {
  mode: "server" | "byok";
  provider: "openai_compatible" | "gemini";
  base_url: string;
  model: string;
  gemini_model: string;
  temperature: number;
  max_tokens: number;
  top_p: number;
  reasoning_effort: string;
  system_prompt: string;
  server_configured?: boolean;
  byok_configured?: boolean;
  has_api_key: boolean;
  has_gemini_api_key: boolean;
  has_custom_settings: boolean;
  has_custom_api_key: boolean;
  has_custom_gemini_api_key: boolean;
  platform_api_key_configured: boolean;
  platform_gemini_key_configured: boolean;
  saved_byok?: Partial<AiCredentials>;
  membership_active?: boolean;
  membership_status?: string;
  membership_period_end?: string | null;
  trial_active?: boolean;
  trial_status?: string;
  trial_eligible?: boolean;
  trial_can_start?: boolean;
  trial_started_at?: string | null;
  trial_ends_at?: string | null;
  trial_remaining_seconds?: number;
  trial_quota_limit?: number;
  trial_quota_used?: number;
  trial_quota_remaining?: number;
  server_ai_active?: boolean;
  server_ai_source?: string;
  ai_monthly_quota?: number;
  ai_monthly_used?: number;
  ai_monthly_remaining?: number;
  ai_byok_enabled?: boolean;
  presets: Record<string, { label: string; base_url: string; model: string }>;
};

function keywordsToText(list: string[] | undefined): string {
  return (list || []).join("\n");
}

function textToKeywords(text: string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const part of text.replace(/\n/g, ",").split(",")) {
    const kw = part.trim();
    if (!kw) continue;
    const key = kw.toLocaleLowerCase("fa");
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(kw);
  }
  return out;
}

export default function AiSettingsPage() {
  const [policy, setPolicy] = useState<Policy | null>(null);
  const [credentials, setCredentials] = useState<AiCredentials | null>(null);
  const [apiKeyDraft, setApiKeyDraft] = useState("");
  const [geminiKeyDraft, setGeminiKeyDraft] = useState("");
  const [keywordsText, setKeywordsText] = useState("");
  const [modelOptions, setModelOptions] = useState<string[]>([]);
  const [modelsMessage, setModelsMessage] = useState("");
  const [testResult, setTestResult] = useState("");
  const [testing, setTesting] = useState(false);
  const [loadingModels, setLoadingModels] = useState(false);
  const [loading, setLoading] = useState(true);
  const [personas, setPersonas] = useState<Persona[]>([]);
  const [personaDraft, setPersonaDraft] = useState<{ id: string; name: string; agent_role: string } | null>(null);
  const [personaSaving, setPersonaSaving] = useState(false);
  const [personaDelete, setPersonaDelete] = useState<Persona | null>(null);
  const { busy, run } = useMutation();
  const toast = useToast();

  useEffect(() => {
    (async () => {
      setLoading(true);
      try {
        const [p, aiCredentials, people] = await Promise.all([
          api<Policy>("/ai/policy"),
          api<AiCredentials>("/ai/credentials"),
          api<Persona[]>("/ai/personas").catch(() => [] as Persona[])
        ]);
        setPersonas(people || []);
        const mode: GroupReplyMode =
          p.group_reply_mode === "keywords" || p.group_auto_send_enabled
            ? "keywords"
            : "off";
        setPolicy({
          ...p,
          group_reply_mode: mode,
          auto_apply_stage: !!p.auto_apply_stage,
          pause_bot_on_escalate: p.pause_bot_on_escalate !== false
        });
        setCredentials(aiCredentials);
        setKeywordsText(keywordsToText(p.group_keywords));
      } catch (e) {
        toast.push(e instanceof Error ? e.message : "خطا", "err");
      } finally {
        setLoading(false);
      }
    })();
  }, [toast]);

  async function save(next?: Partial<Policy>, nextKeywordsText?: string) {
    if (!policy) return;
    const patch: Partial<Policy> =
      next && typeof next === "object" && !("nativeEvent" in next) ? next : {};
    const merged: Policy = { ...policy, ...patch };
    const keywords = textToKeywords(
      typeof nextKeywordsText === "string" ? nextKeywordsText : keywordsText
    );
    let mode: GroupReplyMode = merged.group_reply_mode === "keywords" ? "keywords" : "off";
    if (!merged.auto_send_enabled) mode = "off";
    if (mode === "keywords" && keywords.length === 0) {
      toast.push("برای پاسخ گروهی حداقل یک کلمه کلیدی وارد کنید", "err");
      return;
    }
    const body = {
      ...merged,
      group_reply_mode: mode,
      group_keywords: keywords,
      group_auto_send_enabled: mode === "keywords"
    };
    const ok = await run(
      () => api("/ai/policy", { method: "PUT", body: JSON.stringify(body) }),
      { success: "تنظیمات پاسخ خودکار ذخیره شد" }
    );
    if (!ok) return;
    setPolicy({ ...merged, ...body });
    setKeywordsText(keywordsToText(keywords));
  }

  async function saveAiSettings() {
    if (!credentials) return;
    const body = {
      mode: credentials.mode,
      provider: credentials.provider,
      base_url: credentials.base_url,
      model: credentials.model,
      gemini_model: credentials.gemini_model,
      temperature: credentials.temperature,
      max_tokens: credentials.max_tokens,
      top_p: credentials.top_p,
      reasoning_effort: credentials.reasoning_effort,
      api_key: apiKeyDraft.trim() || undefined,
      gemini_api_key: geminiKeyDraft.trim() || undefined
    };
    const saved = await run(
      () =>
        api<AiCredentials>("/ai/credentials", {
          method: "PUT",
          body: JSON.stringify(body)
        }),
      { success: "تنظیمات اختصاصی AI ذخیره شد" }
    );
    if (!saved) return;
    setCredentials(saved);
    setApiKeyDraft("");
    setGeminiKeyDraft("");
    setTestResult("");
  }

  async function clearCurrentProviderKey() {
    if (!credentials) return;
    const body =
      credentials.provider === "gemini"
        ? { clear_gemini_api_key: true }
        : { clear_api_key: true };
    const saved = await run(
      () =>
        api<AiCredentials>("/ai/credentials", {
          method: "PUT",
          body: JSON.stringify(body)
        }),
      { success: "کلید اختصاصی حذف شد" }
    );
    if (!saved) return;
    setCredentials(saved);
    setApiKeyDraft("");
    setGeminiKeyDraft("");
  }

  async function resetAiSettings() {
    const saved = await run(
      () =>
        api<AiCredentials>("/ai/credentials", {
          method: "PUT",
          body: JSON.stringify({ reset_platform_defaults: true })
        }),
      { success: "تنظیمات AI به پیش‌فرض پلتفرم برگشت" }
    );
    if (!saved) return;
    setCredentials(saved);
    setApiKeyDraft("");
    setGeminiKeyDraft("");
  }

  async function savePersona() {
    if (!personaDraft) return;
    const name = personaDraft.name.trim();
    if (!name) {
      toast.push("نام شخصیت لازم است", "err");
      return;
    }
    setPersonaSaving(true);
    try {
      const body = JSON.stringify({ name, agent_role: personaDraft.agent_role });
      if (personaDraft.id) {
        await api(`/ai/personas/${personaDraft.id}`, { method: "PATCH", body });
      } else {
        await api("/ai/personas", { method: "POST", body });
      }
      setPersonaDraft(null);
      toast.push("شخصیت ذخیره شد", "ok");
      setPersonas(await api<Persona[]>("/ai/personas").catch(() => personas));
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setPersonaSaving(false);
    }
  }

  async function deletePersona(persona: Persona) {
    setPersonaSaving(true);
    try {
      await api(`/ai/personas/${persona.id}`, { method: "DELETE" });
      setPersonaDelete(null);
      toast.push("شخصیت حذف شد؛ شماره‌ها و صفحه‌هایش به نام خود کسب‌وکار برگشتند", "ok");
      setPersonas(await api<Persona[]>("/ai/personas").catch(() => personas));
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setPersonaSaving(false);
    }
  }

  async function switchProviderMode(next: "server" | "byok") {
    if (!credentials) return;
    if (next === "server") {
      const saved = await run(
        () =>
          api<AiCredentials>("/ai/credentials", {
            method: "PUT",
            body: JSON.stringify({ mode: "server" })
          }),
        { success: "حالت Server AI فعال شد" }
      );
      if (!saved) return;
      setCredentials(saved);
      setTestResult("");
      setModelOptions([]);
      return;
    }
    const saved = credentials.saved_byok || {};
    setCredentials({
      ...credentials,
      mode: "byok",
      provider: saved.provider || credentials.provider || "openai_compatible",
      base_url: saved.base_url || credentials.base_url || "",
      model: saved.model || credentials.model || "",
      gemini_model: saved.gemini_model || credentials.gemini_model || "gemini-2.0-flash",
      temperature: saved.temperature ?? credentials.temperature ?? 0.4,
      max_tokens: saved.max_tokens ?? credentials.max_tokens ?? 2048,
      top_p: saved.top_p ?? credentials.top_p ?? 1.0,
      reasoning_effort: saved.reasoning_effort || credentials.reasoning_effort || "",
      has_api_key: saved.has_api_key ?? credentials.has_api_key,
      has_gemini_api_key: saved.has_gemini_api_key ?? credentials.has_gemini_api_key
    });
    setTestResult("");
  }

  async function testProviderConnection() {
    if (!credentials) return;
    setTesting(true);
    setTestResult("");
    try {
      const body =
        credentials.mode === "server"
          ? { mode: "server" }
          : {
              mode: "byok",
              provider: credentials.provider,
              base_url: credentials.base_url.trim(),
              model: credentials.model.trim(),
              gemini_model: credentials.gemini_model.trim(),
              api_key: apiKeyDraft.trim() || undefined,
              gemini_api_key: geminiKeyDraft.trim() || undefined
            };
      const result = await api<{
        ok: boolean;
        error?: string;
        latency_ms?: number;
        configured?: boolean;
      }>("/ai/credentials/test", { method: "POST", body: JSON.stringify(body) });
      if (result.ok) {
        setTestResult(
          credentials.mode === "server"
            ? "Server AI در حال حاضر متصل است."
            : `اتصال موفق بود${result.latency_ms ? ` — ${result.latency_ms} میلی‌ثانیه` : ""}`
        );
      } else {
        setTestResult(result.error || "اتصال ناموفق بود");
      }
    } catch (e) {
      setTestResult(e instanceof Error ? e.message : "تست اتصال ناموفق بود");
    } finally {
      setTesting(false);
    }
  }

  async function fetchProviderModels() {
    if (!credentials || credentials.provider !== "openai_compatible") return;
    setLoadingModels(true);
    setModelsMessage("");
    try {
      const result = await api<{ ok: boolean; models: string[]; message?: string }>(
        "/ai/credentials/models",
        {
          method: "POST",
          body: JSON.stringify({
            provider: credentials.provider,
            base_url: credentials.base_url.trim(),
            api_key: apiKeyDraft.trim() || undefined
          })
        }
      );
      if (!result.ok) {
        setModelOptions([]);
        setModelsMessage(result.message || "دریافت فهرست مدل‌ها ناموفق بود");
      } else if (result.models.length === 0) {
        setModelOptions([]);
        setModelsMessage(result.message || "مدل‌ها توسط ارائه‌دهنده اعلام نشد؛ نام مدل را دستی وارد کنید");
      } else {
        setModelOptions(result.models);
        setModelsMessage(`${result.models.length} مدل دریافت شد`);
      }
    } catch (e) {
      setModelsMessage(e instanceof Error ? e.message : "دریافت فهرست مدل‌ها ناموفق بود");
    } finally {
      setLoadingModels(false);
    }
  }

  function applyPreset(key: string) {
    const preset = credentials?.presets?.[key];
    if (!credentials || !preset) return;
    setCredentials({
      ...credentials,
      provider: "openai_compatible",
      base_url: preset.base_url,
      model: preset.model
    });
  }

  async function setAutoSendEnabled(enabled: boolean) {
    if (!policy) return;
    const next: Policy = {
      ...policy,
      auto_send_enabled: enabled,
      group_reply_mode: enabled ? policy.group_reply_mode : "off",
      group_auto_send_enabled: enabled ? policy.group_auto_send_enabled : false
    };
    setPolicy(next);
    await save(next);
  }

  function toggleStage(stage: string) {
    if (!policy) return;
    const cur = new Set(policy.allowed_stages || []);
    if (cur.has(stage)) cur.delete(stage);
    else cur.add(stage);
    setPolicy({ ...policy, allowed_stages: STAGES.filter((s) => cur.has(s)) });
  }

  const groupMode = policy?.group_reply_mode === "keywords" ? "keywords" : "off";

  return (
    <Shell title="تنظیمات AI" sub="پاسخ خودکار و مراحل مجاز">
      {loading || !policy ? (
        <PageLoading />
      ) : (
        <>
          <Card
            title="ارائه‌دهنده هوش مصنوعی"
            help={{
              title: "Server AI یا BYOK",
              body: "Server AI از زیرساخت و کلیدهای بیدار استفاده می‌کند و نیازی به Base URL، کلید یا مدل ندارد. در حالت BYOK اتصال مستقیم به ارائه‌دهنده سازگار با OpenAI با کلید خود شما انجام می‌شود. تغییر حالت، تنظیمات دستیار و دانش سازمانی را تغییر نمی‌دهد."
            }}
          >
            {credentials ? (
              <div className="ai-settings-stack">
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <Button
                    variant={credentials.mode === "server" ? "primary" : "secondary"}
                    onClick={() => void switchProviderMode("server")}
                  >
                    Server AI
                  </Button>
                  <Button
                    variant={credentials.mode === "byok" ? "primary" : "secondary"}
                    onClick={() => void switchProviderMode("byok")}
                  >
                    BYOK — کلید خودم
                  </Button>
                </div>

                {credentials.mode === "server" ? (
                  <>
                    <p className="hint" style={{ margin: 0 }}>
                      در حالت Server AI، اتصال و مدل توسط تیم بیدار مدیریت می‌شود و شما فقط
                      تنظیمات دستیار، دانش سازمانی و رفتار پاسخ را می‌بینید.
                    </p>
                    <p className="hint" style={{ margin: 0 }}>
                      وضعیت سرویس:{" "}
                      {credentials.server_configured
                        ? "آماده است"
                        : "در دسترس نیست یا نیاز به ورود با شماره موبایل دارد"}
                    </p>
                    {credentials.membership_active ? (
                      <p className="hint" style={{ margin: 0 }}>
                        سهمیه Server AI این دوره عضویت:{" "}
                        {Number(credentials.ai_monthly_used || 0).toLocaleString("fa-IR")} از{" "}
                        {Number(credentials.ai_monthly_quota || 0).toLocaleString("fa-IR")} مکالمه
                        {" · "}
                        {Number(credentials.ai_monthly_remaining || 0).toLocaleString("fa-IR")}{" "}
                        باقی‌مانده — در شروع دوره بعدی خودکار بازنشانی می‌شود.
                      </p>
                    ) : credentials.trial_active || credentials.server_ai_source === "trial" ? (
                      <>
                        <p className="hint" style={{ margin: 0 }}>
                          دوره آزمایشی ۲۴ ساعته فعال است
                          {credentials.trial_ends_at
                            ? ` تا ${new Date(credentials.trial_ends_at).toLocaleString("fa-IR")}`
                            : ""}
                          . سهمیه Server AI آزمایشی:{" "}
                          {Number(credentials.trial_quota_used || 0).toLocaleString("fa-IR")} از{" "}
                          {Number(credentials.trial_quota_limit || 0).toLocaleString("fa-IR")} مکالمه
                          {" · "}
                          {Number(credentials.trial_quota_remaining || 0).toLocaleString("fa-IR")}{" "}
                          باقی‌مانده.
                        </p>
                        {!credentials.server_ai_active ? (
                          <p className="hint" style={{ margin: 0, color: "#b42318" }}>
                            سهمیه Server AI دوره آزمایشی تمام شده است؛ برای ادامه عضویت ماهانه را
                            تهیه کنید یا از BYOK استفاده کنید.
                          </p>
                        ) : (
                          <p className="hint" style={{ margin: 0 }}>
                            بعد از پایان ۲۴ ساعت، خدمات آزمایشی خودکار متوقف می‌شوند و عضویت ماهانه
                            برای ادامه Server AI لازم است.
                          </p>
                        )}
                      </>
                    ) : (
                      <p className="hint" style={{ margin: 0, color: "#b42318" }}>
                        عضویت ماهانه فعال نیست؛ Server AI با عضویت فعال یا دوره آزمایشی رایگان ۲۴
                        ساعته (در نسخه وب) در دسترس است. برای شروع دوره آزمایشی به صفحه{" "}
                        <Link href="/billing">اشتراک</Link> بروید. می‌توانید از BYOK (کلید خودتان)
                        بدون کسر سهمیه استفاده کنید.
                      </p>
                    )}
                    <p className="hint" style={{ margin: 0 }}>
                      BYOK همیشه در دسترس است و هیچ مکالمه‌ای از سهمیه Server AI کم نمی‌کند.
                    </p>
                    <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                      <Button
                        variant="secondary"
                        loading={testing}
                        onClick={() => void testProviderConnection()}
                      >
                        بررسی وضعیت Server AI
                      </Button>
                      <Link href="/ai-playground" className="btn secondary">
                        تست در Playground
                      </Link>
                    </div>
                    {testResult ? <p className="hint">{testResult}</p> : null}
                  </>
                ) : (
                  <>
                    <p className="hint" style={{ margin: 0 }}>
                      کلید API فقط رمزنگاری‌شده ذخیره می‌شود و هرگز در رابط کاربری یا لاگ‌ها
                      نمایش داده نمی‌شود. در این حالت درخواست‌ها با کلید و هزینه حساب شما به
                      ارائه‌دهنده ارسال می‌شوند و به Server AI متصل نمی‌شوند.
                    </p>

                    <label className="full">
                      نوع اتصال
                      <SearchSelect
                        value={credentials.provider}
                        onChange={(value) =>
                          setCredentials({
                            ...credentials,
                            provider: value === "gemini" ? "gemini" : "openai_compatible"
                          })
                        }
                        ariaLabel="ارائه‌دهنده AI"
                      >
                        <option value="openai_compatible">OpenAI-compatible</option>
                        <option value="gemini">Google Gemini</option>
                      </SearchSelect>
                    </label>

                    {credentials.provider === "openai_compatible" ? (
                      <>
                        <div className="full" style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                          {Object.entries(credentials.presets || {}).map(([key, preset]) => (
                            <Button
                              key={key}
                              variant="secondary"
                              onClick={() => applyPreset(key)}
                            >
                              پیش‌فرض {preset.label}
                            </Button>
                          ))}
                        </div>
                        <label className="full">
                          Base URL
                          <input
                            dir="ltr"
                            value={credentials.base_url}
                            onChange={(e) =>
                              setCredentials({ ...credentials, base_url: e.target.value })
                            }
                            placeholder="https://api.groq.com/openai/v1"
                          />
                        </label>
                        <label className="full">
                          API Key{" "}
                          {credentials.has_api_key ? (
                            <span className="hint">(کلید ذخیره شده — برای تغییر، کلید جدید وارد کنید)</span>
                          ) : null}
                          <input
                            type="password"
                            autoComplete="new-password"
                            dir="ltr"
                            value={apiKeyDraft}
                            onChange={(e) => setApiKeyDraft(e.target.value)}
                            placeholder="کلید API خود را وارد کنید"
                          />
                        </label>
                        <label className="full">
                          مدل
                          <div style={{ display: "flex", gap: 8 }}>
                            <input
                              dir="ltr"
                              list="byok-model-list"
                              value={credentials.model}
                              onChange={(e) =>
                                setCredentials({ ...credentials, model: e.target.value })
                              }
                              placeholder="نام مدل را انتخاب یا وارد کنید"
                              style={{ flex: 1 }}
                            />
                            <Button
                              variant="secondary"
                              loading={loadingModels}
                              onClick={() => void fetchProviderModels()}
                            >
                              دریافت مدل‌ها
                            </Button>
                          </div>
                          <datalist id="byok-model-list">
                            {modelOptions.map((m) => (
                              <option key={m} value={m} />
                            ))}
                          </datalist>
                          {modelsMessage ? (
                            <span className="hint" style={{ display: "block", marginTop: 4 }}>
                              {modelsMessage}
                            </span>
                          ) : null}
                        </label>
                      </>
                    ) : (
                      <>
                        <label className="full">
                          کلید Gemini{" "}
                          {credentials.has_gemini_api_key ? (
                            <span className="hint">(کلید ذخیره شده)</span>
                          ) : null}
                          <input
                            type="password"
                            autoComplete="new-password"
                            value={geminiKeyDraft}
                            onChange={(e) => setGeminiKeyDraft(e.target.value)}
                            placeholder="کلید Google AI Studio"
                          />
                        </label>
                        <label className="full">
                          مدل Gemini
                          <input
                            dir="ltr"
                            value={credentials.gemini_model}
                            onChange={(e) =>
                              setCredentials({ ...credentials, gemini_model: e.target.value })
                            }
                            placeholder="gemini-2.0-flash"
                          />
                        </label>
                      </>
                    )}

                    <div className="form-grid">
                      <label>
                        Temperature
                        <input
                          type="number"
                          min={0}
                          max={2}
                          step={0.05}
                          value={credentials.temperature}
                          onChange={(e) =>
                            setCredentials({
                              ...credentials,
                              temperature: Number(e.target.value)
                            })
                          }
                        />
                      </label>
                      <label>
                        Max tokens
                        <input
                          type="number"
                          min={64}
                          max={8192}
                          step={64}
                          value={credentials.max_tokens}
                          onChange={(e) =>
                            setCredentials({
                              ...credentials,
                              max_tokens: Number(e.target.value)
                            })
                          }
                        />
                      </label>
                      <label>
                        Top P
                        <input
                          type="number"
                          min={0}
                          max={1}
                          step={0.05}
                          value={credentials.top_p}
                          onChange={(e) =>
                            setCredentials({ ...credentials, top_p: Number(e.target.value) })
                          }
                        />
                      </label>
                      {credentials.provider === "openai_compatible" ? (
                        <label>
                          Reasoning effort
                          <SearchSelect
                            value={credentials.reasoning_effort}
                            onChange={(value) =>
                              setCredentials({ ...credentials, reasoning_effort: value })
                            }
                            placeholder="خاموش"
                            ariaLabel="Reasoning effort"
                          >
                            <option value="">خاموش</option>
                            <option value="low">low</option>
                            <option value="medium">medium</option>
                            <option value="high">high</option>
                          </SearchSelect>
                        </label>
                      ) : null}
                    </div>

                    <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                      <Button loading={busy} onClick={() => void saveAiSettings()}>
                        ذخیره BYOK
                      </Button>
                      <Button
                        variant="secondary"
                        loading={testing}
                        onClick={() => void testProviderConnection()}
                      >
                        تست اتصال
                      </Button>
                      {credentials.provider === "gemini"
                        ? credentials.has_gemini_api_key && (
                            <Button
                              variant="secondary"
                              loading={busy}
                              onClick={() => void clearCurrentProviderKey()}
                            >
                              حذف کلید Gemini
                            </Button>
                          )
                        : credentials.has_api_key && (
                            <Button
                              variant="secondary"
                              loading={busy}
                              onClick={() => void clearCurrentProviderKey()}
                            >
                              حذف کلید API
                            </Button>
                          )}
                      <Button
                        variant="ghost"
                        onClick={() => void switchProviderMode("server")}
                      >
                        بازگشت به Server AI
                      </Button>
                    </div>
                    {testResult ? (
                      <p
                        className="hint"
                        style={{ color: testResult.includes("موفق") || testResult.includes("آماده") ? undefined : "#b42318" }}
                      >
                        {testResult}
                      </p>
                    ) : null}
                    <p className="hint" style={{ margin: 0 }}>
                      تنظیمات اتصال فعلی: {credentials.byok_configured ? "کامل" : "ناقص"}
                    </p>
                  </>
                )}
              </div>
            ) : null}
          </Card>

          <Card title="نقش دستیار (این کسب‌وکار)">
            <label className="full" style={{ display: "block" }}>
              <strong>نقش و لحن پاسخ‌گویی</strong>
              <div className="hint" style={{ margin: "4px 0 8px" }}>
                مثلاً «مشاور فروش تورهای خارجی» — با ذخیره، بلافاصله روی پاسخ‌های بعدی اعمال
                می‌شود. پیکربندی سریع:{" "}
                <Link href="/ai-coach">پیکربندی با ایجنت هوش مصنوعی</Link>
              </div>
              <input
                value={policy.agent_role || ""}
                onChange={(e) => setPolicy({ ...policy, agent_role: e.target.value })}
                placeholder="مثلاً مشاور فروش و پشتیبانی بیدار"
                style={{ width: "100%" }}
              />
            </label>
            <label className="full" style={{ display: "block", marginTop: 14 }}>
              <strong>دستور سیستمی دستیار</strong>
              <div className="hint" style={{ margin: "4px 0 8px" }}>
                این متن مستقل از ارائه‌دهنده (Server AI یا BYOK) ذخیره می‌شود و با تغییر حالت
                اتصال از بین نمی‌رود.
              </div>
              <textarea
                rows={5}
                value={policy.system_prompt || ""}
                onChange={(e) => setPolicy({ ...policy, system_prompt: e.target.value })}
                placeholder="دستورها و قواعد پاسخ‌گویی این کسب‌وکار"
                style={{ width: "100%" }}
              />
            </label>
            <label className="full" style={{ display: "block", marginTop: 14 }}>
              <strong>راهنمای پرداخت مشتری</strong>
              <div className="hint" style={{ margin: "4px 0 8px" }}>
                فقط وقتی مشتری قصد خرید نشان می‌دهد به پاسخ اضافه می‌شود، حداکثر یک بار در
                هر ۲۴ ساعت؛ اگر خالی بماند هرگز استفاده نمی‌شود.
              </div>
              <textarea
                rows={3}
                value={policy.payment_guidance || ""}
                onChange={(e) =>
                  setPolicy({ ...policy, payment_guidance: e.target.value })
                }
                placeholder="متن لینک یا مسیر پرداخت که فقط وقتی مشتری قصد خرید دارد پیشنهاد می‌شود"
                style={{ width: "100%" }}
              />
            </label>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 12 }}>
              <Button loading={busy} onClick={() => void save()}>
                ذخیره نقش و دستور دستیار
              </Button>
              <Link href="/ai-coach" className="btn secondary">
                پروفایل کامل ایجنت
              </Link>
              <Link href="/knowledge" className="btn secondary">
                مدیریت دانش سازمانی
              </Link>
              <Link href="/ai-playground" className="btn secondary">
                Playground
              </Link>
            </div>
          </Card>

          <Card
            title="شخصیت‌های جدا برای شماره‌های جدا"
            help={{
              title: "شخصیت پاسخ‌گویی",
              body: "یک شخصیت یعنی یک کسب‌وکار کوچک‌تر داخل همان سازمان: دستور خودش را دارد و فقط دانش مخصوص خودش را به کار می‌برد.",
              tips: [
                "شماره‌ها را بعداً از صفحۀ کانال‌ها به شخصیت وصل کنید؛ یک شخصیت می‌تواند چند شماره داشته باشد.",
                "شمارۀ بدون شخصیت با دستور خودِ کسب‌وکار پاسخ می‌دهد و صفحۀ دانشِ اختصاصی هیچ شخصیتی را نمی‌خواند.",
                "روشن‌کردن پاسخ خودکار، حداقل اطمینان، مراحل مجاز و ساعت کاری در سطح سازمان می‌ماند؛ شخصیت نمی‌تواند این را باز کند."
              ]
            }}
          >
            <div className="persona-list">
              {personas.length === 0 ? (
                <p className="hint">
                  هنوز شخصیتی نساخته‌اید. همهٔ شماره‌ها فعلاً با «نقش دستیار» بالا پاسخ می‌دهند.
                </p>
              ) : (
                personas.map((p) => (
                  <div className="persona-row" key={p.id}>
                    <div className="persona-row-main">
                      <strong>{p.name}</strong>
                      <span className="hint">
                        {(p.agent_role || "").trim()
                          ? "دستور جدا"
                          : "بی‌دستور — نقش سازمانی را به‌کار می‌برد"}
                        {" · "}
                        {p.account_count.toLocaleString("fa-IR")} شماره ·{" "}
                        {p.doc_count.toLocaleString("fa-IR")} صفحۀ دانش
                      </span>
                    </div>
                    <div className="persona-row-actions">
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() =>
                          setPersonaDraft({ id: p.id, name: p.name, agent_role: p.agent_role || "" })
                        }
                      >
                        ویرایش
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => setPersonaDelete(p)}>
                        حذف
                      </Button>
                    </div>
                  </div>
                ))
              )}
            </div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 12 }}>
              <Button
                variant="secondary"
                onClick={() => setPersonaDraft({ id: "", name: "", agent_role: "" })}
              >
                شخصیت جدید
              </Button>
              <Link href="/channels" className="btn secondary">
                وصل‌کردن شماره‌ها
              </Link>
              <Link href="/knowledge" className="btn secondary">
                اختصاص صفحۀ دانش
              </Link>
            </div>
          </Card>

          <Modal
            open={!!personaDraft}
            title={personaDraft?.id ? "ویرایش شخصیت" : "شخصیت جدید"}
            onClose={() => {
              if (!personaSaving) setPersonaDraft(null);
            }}
            presentation="sheet"
            panelClassName="pair-modal"
            footer={
              <>
                <Button variant="secondary" disabled={personaSaving} onClick={() => setPersonaDraft(null)}>
                  انصراف
                </Button>
                <Button
                  loading={personaSaving}
                  disabled={!(personaDraft?.name || "").trim()}
                  onClick={() => void savePersona()}
                >
                  ذخیره شخصیت
                </Button>
              </>
            }
          >
            {personaDraft ? (
              <div className="pair-form">
                <p className="pair-lead">
                  نام را کوتاه و به زبان خودتان بگذارید: همین نام در صفحۀ کانال‌ها و کنار صفحۀ دانش
                  نمایش داده می‌شود.
                </p>
                <label>
                  نام شخصیت
                  <input
                    autoFocus
                    value={personaDraft.name}
                    maxLength={120}
                    dir="auto"
                    placeholder="مثلاً نجاری شعبۀ کرج"
                    onChange={(e) => setPersonaDraft({ ...personaDraft, name: e.target.value })}
                  />
                </label>
                <label>
                  دستور و لحن این کسب‌وکار
                  <textarea
                    rows={7}
                    value={personaDraft.agent_role}
                    dir="auto"
                    placeholder="این شماره برای چه کاری است، چه چیزی می‌فروشد، قیمت و ضمانت را چطور بگوید، و هرگز چه چیزی را وعده ندهد."
                    onChange={(e) => setPersonaDraft({ ...personaDraft, agent_role: e.target.value })}
                  />
                </label>
                <p className="hint">
                  پرکردن این متن، «نقش دستیار» سازمان را برای شماره‌های این شخصیت کنار می‌گذارد؛ خالی
                  بگذاریدید همان نقش سازمانی می‌ماند و فقط دانش جدا می‌شود.
                </p>
              </div>
            ) : null}
          </Modal>

          <Modal
            open={!!personaDelete}
            title="حذف شخصیت"
            onClose={() => {
              if (!personaSaving) setPersonaDelete(null);
            }}
            presentation="sheet"
            panelClassName="pair-modal"
            footer={
              <>
                <Button variant="secondary" disabled={personaSaving} onClick={() => setPersonaDelete(null)}>
                  نگه‌داشتن
                </Button>
                <Button
                  variant="danger"
                  loading={personaSaving}
                  onClick={() => personaDelete && void deletePersona(personaDelete)}
                >
                  حذف شخصیت
                </Button>
              </>
            }
          >
            {personaDelete ? (
              <p className="pair-lead">
                «{personaDelete.name}» حذف شود؟ شماره‌هایش{' '}
                <strong>{personaDelete.account_count.toLocaleString("fa-IR")}</strong> تا حالا با دستور
                خودِ کسب‌وکار پاسخ می‌دهند و{' '}
                <strong>{personaDelete.doc_count.toLocaleString("fa-IR")}</strong> صفحۀ دانشش مشترک
                می‌ماند — هیچ صفحه‌ای پاک نمی‌شود.
              </p>
            ) : null}
          </Modal>

          <Card
            title="پاسخ خودکار"
            help={{
              title: "پاسخ خودکار",
              body: "وقتی روشن باشد، به پیام‌های ورودی در مراحل مجاز خودکار پاسخ می‌فرستد. هر پاسخ موفق AI مستقیماً ارسال می‌شود.",
              tips: [
                "معمولاً فقط مرحله «جدید» را مجاز کنید.",
                "در واتساپ مشتری می‌تواند با «توقف» یا «stop» ربات را برای همان چت خاموش کند و با «شروع» یا «start» روشن کند.",
                "پیام‌های گروه همیشه ذخیره می‌شوند؛ پاسخ گروهی فقط طبق حالت انتخاب‌شده انجام می‌شود."
              ]
            }}
          >
            <div className="ai-settings-stack">
              <Switch
                label="فعال‌سازی پاسخ خودکار"
                hint="با روشن/خاموش شدن، همان لحظه روی سرور ذخیره می‌شود."
                checked={policy.auto_send_enabled}
                onChange={(v) => {
                  void setAutoSendEnabled(v);
                }}
              />

              <div className="ai-stages-block">
                <strong>پاسخ در گروه‌های واتساپ</strong>
                <div className="hint" style={{ marginTop: 4 }}>
                  همه پیام‌های گروه در سرور ذخیره می‌شوند. فقط حالت پاسخ را انتخاب کنید.
                </div>
                <div className="ai-stage-chips" style={{ marginTop: 10 }}>
                  <button
                    type="button"
                    className={`ai-stage-chip${groupMode === "off" ? " active" : ""}`}
                    disabled={!policy.auto_send_enabled}
                    onClick={() =>
                      setPolicy({
                        ...policy,
                        group_reply_mode: "off",
                        group_auto_send_enabled: false
                      })
                    }
                  >
                    عدم پاسخ (پیش‌فرض)
                  </button>
                  <button
                    type="button"
                    className={`ai-stage-chip${groupMode === "keywords" ? " active" : ""}`}
                    disabled={!policy.auto_send_enabled}
                    onClick={() =>
                      setPolicy({
                        ...policy,
                        group_reply_mode: "keywords",
                        group_auto_send_enabled: true
                      })
                    }
                  >
                    پاسخ با کلمات کلیدی
                  </button>
                </div>
                {groupMode === "keywords" && policy.auto_send_enabled ? (
                  <label className="full" style={{ display: "block", marginTop: 12 }}>
                    <strong>کلمات کلیدی گروه</strong>
                    <div className="hint" style={{ margin: "4px 0 8px" }}>
                      اگر پیام گروه یکی از این کلمات را داشته باشد، AI پاسخ می‌دهد؛ وگرنه فقط
                      ذخیره می‌شود. هر خط یا با ویرگول جدا کنید.
                    </div>
                    <textarea
                      rows={4}
                      value={keywordsText}
                      onChange={(e) => setKeywordsText(e.target.value)}
                      placeholder={"قیمت\nخرید\n@bot"}
                      style={{ width: "100%" }}
                    />
                  </label>
                ) : null}
              </div>

              <div className="ai-stages-block">
                <strong>مراحل برد مجاز برای پاسخ خودکار</strong>
                <div className="hint" style={{ marginTop: 4 }}>
                  ربات فقط روی لیدهایی که در این مراحل هستند جواب می‌دهد. اگر فقط «جدید»
                  انتخاب باشد، بعد از رفتن به «پیگیری/پیشنهاد» دیگر پاسخ خودکار نمی‌فرستد
                  (پیشنهاد دستی Inbox همچنان کار می‌کند).
                </div>
                <div className="ai-stage-chips">
                  {STAGES.map((stage) => {
                    const active = (policy.allowed_stages || []).includes(stage);
                    return (
                      <button
                        key={stage}
                        type="button"
                        className={`ai-stage-chip${active ? " active" : ""}`}
                        onClick={() => toggleStage(stage)}
                      >
                        {stage}
                      </button>
                    );
                  })}
                </div>
              </div>

              <Switch
                label="اعمال خودکار مرحله پیشنهادی AI"
                hint="اگر روشن باشد، بعد از تحلیل گفتگو مرحله  قیف  (به‌جز مراحل پایانی) خودکار به‌روز می‌شود."
                checked={!!policy.auto_apply_stage}
                onChange={(v) => setPolicy({ ...policy, auto_apply_stage: v })}
              />

              <Switch
                label="توقف ربات هنگام اسکالیشن"
                hint="وقتی ریسک از دست رفتن یا نیاز به کارشناس تشخیص داده شود، ربات برای آن مخاطب متوقف می‌شود."
                checked={policy.pause_bot_on_escalate !== false}
                onChange={(v) => setPolicy({ ...policy, pause_bot_on_escalate: v })}
              />

              <label className="full" style={{ display: "block" }}>
                <strong>حداقل اطمینان برای ارسال خودکار</strong>
                <div className="hint" style={{ margin: "4px 0 8px" }}>
                  اگر امتیاز اطمینان پاسخ کمتر از این مقدار باشد، ارسال خودکار انجام نمی‌شود.
                </div>
                <input
                  type="number"
                  min={0}
                  max={1}
                  step={0.05}
                  value={policy.min_confidence}
                  onChange={(e) =>
                    setPolicy({ ...policy, min_confidence: Number(e.target.value) })
                  }
                />
              </label>

              <Switch
                label="فقط در ساعت کاری"
                hint="خارج از بازه زمانی، پاسخ خودکار ارسال نمی‌شود (غنی‌سازی CRM همچنان انجام می‌شود)."
                checked={!!policy.business_hours_only}
                onChange={(v) => setPolicy({ ...policy, business_hours_only: v })}
              />
              {policy.business_hours_only ? (
                <div className="form-grid ai-hours-grid">
                  <label>
                    از ساعت
                    <input
                      type="time"
                      value={policy.hours_start || "09:00"}
                      onChange={(e) => setPolicy({ ...policy, hours_start: e.target.value })}
                    />
                  </label>
                  <label>
                    تا ساعت
                    <input
                      type="time"
                      value={policy.hours_end || "18:00"}
                      onChange={(e) => setPolicy({ ...policy, hours_end: e.target.value })}
                    />
                  </label>
                </div>
              ) : null}

              <label className="full" style={{ display: "block" }}>
                <strong>پیام جایگزین (Fallback)</strong>
                <div className="hint" style={{ margin: "4px 0 8px" }}>
                  فقط وقتی سرویس AI خطا بدهد (شبکه، rate limit، کلید نامعتبر و…) این متن ارسال
                  می‌شود. پاسخ موفق AI همیشه همان‌طور که تولید شده ارسال می‌شود.
                </div>
                <textarea
                  rows={3}
                  value={policy.fallback_message || ""}
                  onChange={(e) =>
                    setPolicy({ ...policy, fallback_message: e.target.value })
                  }
                  placeholder="خالی = استفاده از پیام سراسری پلتفرم"
                  style={{ width: "100%" }}
                />
              </label>

              <Button loading={busy} onClick={() => void save()}>
                ذخیره تنظیمات
              </Button>
            </div>
          </Card>
        </>
      )}
    </Shell>
  );
}
