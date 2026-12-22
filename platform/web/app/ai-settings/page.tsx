"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import Shell from "@/components/Shell";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { PageLoading } from "@/components/ui/Spinner";
import { Switch } from "@/components/ui/Switch";
import { SearchSelect } from "@/components/ui/SearchSelect";
import { api } from "@/lib/api";
import { useMutation } from "@/lib/useApi";
import { useToast } from "@/components/ui/Toast";
import { STAGES } from "@/components/crm/shared";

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
  fallback_message: string;
  auto_apply_stage: boolean;
  pause_bot_on_escalate: boolean;
};

type AiCredentials = {
  provider: "openai_compatible" | "gemini";
  base_url: string;
  model: string;
  gemini_model: string;
  temperature: number;
  max_tokens: number;
  top_p: number;
  reasoning_effort: string;
  system_prompt: string;
  has_custom_settings: boolean;
  has_custom_api_key: boolean;
  has_custom_gemini_api_key: boolean;
  platform_api_key_configured: boolean;
  platform_gemini_key_configured: boolean;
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
  const [loading, setLoading] = useState(true);
  const { busy, run } = useMutation();
  const toast = useToast();

  useEffect(() => {
    (async () => {
      setLoading(true);
      try {
        const [p, aiCredentials] = await Promise.all([
          api<Policy>("/ai/policy"),
          api<AiCredentials>("/ai/credentials")
        ]);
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
      provider: credentials.provider,
      base_url: credentials.base_url,
      model: credentials.model,
      gemini_model: credentials.gemini_model,
      temperature: credentials.temperature,
      max_tokens: credentials.max_tokens,
      top_p: credentials.top_p,
      reasoning_effort: credentials.reasoning_effort,
      system_prompt: credentials.system_prompt,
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
            title="ارائه‌دهنده و تنظیمات مدل AI"
            help={{
              title: "تنظیمات اختصاصی AI",
              body: "این تنظیمات فقط برای کسب‌وکار شما اعمال می‌شوند. اگر بازنشانی کنید، تنظیمات سوپرادمین دوباره به‌عنوان پیش‌فرض استفاده می‌شوند."
            }}
          >
            {credentials ? (
              <div className="ai-settings-stack">
                <p className="hint" style={{ margin: 0 }}>
                  {credentials.provider === "gemini"
                    ? credentials.has_custom_gemini_api_key
                      ? "کلید اختصاصی Gemini این کسب‌وکار فعال است."
                      : credentials.platform_gemini_key_configured
                        ? "از کلید Gemini پیش‌فرض پلتفرم استفاده می‌شود."
                        : "برای این تنظیمات کلید Gemini وارد کنید."
                    : credentials.has_custom_api_key
                      ? "کلید اختصاصی OpenAI-compatible این کسب‌وکار فعال است."
                      : credentials.platform_api_key_configured
                        ? "از کلید OpenAI-compatible پیش‌فرض پلتفرم استفاده می‌شود."
                        : "برای این تنظیمات کلید OpenAI-compatible وارد کنید."}
                </p>
                <p className="hint" style={{ margin: 0 }}>
                  کلیدها در پایگاه داده رمزنگاری می‌شوند و مقدار ذخیره‌شده هرگز نمایش داده نمی‌شود.
                </p>

                <label className="full">
                  ارائه‌دهنده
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
                    <option value="openai_compatible">
                      OpenAI-compatible (Groq / OpenAI / xAI / …)
                    </option>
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
                      {credentials.has_custom_api_key ? (
                        <span className="hint">(کلید اختصاصی ذخیره شده)</span>
                      ) : null}
                      <input
                        type="password"
                        autoComplete="new-password"
                        dir="ltr"
                        value={apiKeyDraft}
                        onChange={(e) => setApiKeyDraft(e.target.value)}
                        placeholder="کلید جدید را وارد کنید"
                      />
                    </label>
                    <label>
                      مدل
                      <input
                        dir="ltr"
                        value={credentials.model}
                        onChange={(e) =>
                          setCredentials({ ...credentials, model: e.target.value })
                        }
                        placeholder="llama-3.3-70b-versatile"
                      />
                    </label>
                  </>
                ) : (
                  <>
                    <label className="full">
                      کلید Gemini{" "}
                      {credentials.has_custom_gemini_api_key ? (
                        <span className="hint">(کلید اختصاصی ذخیره شده)</span>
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
                  <label className="full">
                    سیستم‌پرامپت این کسب‌وکار
                    <textarea
                      rows={5}
                      value={credentials.system_prompt}
                      onChange={(e) =>
                        setCredentials({ ...credentials, system_prompt: e.target.value })
                      }
                      style={{ width: "100%" }}
                    />
                  </label>
                </div>

                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <Button loading={busy} onClick={() => void saveAiSettings()}>
                    ذخیره تنظیمات اختصاصی
                  </Button>
                  {credentials.provider === "gemini"
                    ? credentials.has_custom_gemini_api_key && (
                        <Button
                          variant="secondary"
                          loading={busy}
                          onClick={() => void clearCurrentProviderKey()}
                        >
                          حذف کلید اختصاصی Gemini
                        </Button>
                      )
                    : credentials.has_custom_api_key && (
                        <Button
                          variant="secondary"
                          loading={busy}
                          onClick={() => void clearCurrentProviderKey()}
                        >
                          حذف کلید اختصاصی OpenAI-compatible
                        </Button>
                      )}
                  {credentials.has_custom_settings ||
                  credentials.has_custom_api_key ||
                  credentials.has_custom_gemini_api_key ? (
                    <Button
                      variant="secondary"
                      loading={busy}
                      onClick={() => void resetAiSettings()}
                    >
                      بازگشت همه تنظیمات به پیش‌فرض پلتفرم
                    </Button>
                  ) : null}
                </div>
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
          </Card>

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
