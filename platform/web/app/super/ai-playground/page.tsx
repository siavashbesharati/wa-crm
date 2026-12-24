"use client";

import { useEffect, useState, type CSSProperties } from "react";
import Link from "next/link";
import SuperShell from "@/components/SuperShell";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/Button";
import { Badge, Card } from "@/components/ui/Card";
import { PageLoading } from "@/components/ui/Spinner";
import { SearchSelect } from "@/components/ui/SearchSelect";
import { useToast } from "@/components/ui/Toast";

type AiDefaults = {
  provider?: string;
  model?: string;
  gemini_model?: string;
  base_url?: string;
  system_prompt: string;
  llm_configured?: boolean;
  gemini_api_key_configured?: boolean;
  api_key_configured?: boolean;
  active_key_masked?: string;
  gemini_api_key_masked?: string;
  api_key_masked?: string;
};

type Business = {
  org_id: string;
  name: string;
  plan: string;
  status: string;
};

type TraceEvent = {
  stage: string;
  at_ms: number;
  [key: string]: unknown;
};

type PlayResult = {
  ok: boolean;
  error?: string;
  reply: string;
  confidence: number;
  sources: string[];
  provider: string;
  model: string;
  system_prompt_used: string;
  knowledge_hits: number;
  org_id: string;
  org_name: string;
  elapsed_ms: number;
  llm_trace?: TraceEvent[];
};

const STAGES = ["جدید", "پیگیری", "پیشنهاد", "خرید", "بسته"];

const TRACE_TONES: Record<string, "default" | "accent" | "success" | "danger"> = {
  config: "default",
  request: "accent",
  attempt: "default",
  response: "success",
  retry: "accent",
  done: "success",
  error: "danger"
};

function traceTone(stage: string): "default" | "accent" | "success" | "danger" {
  return TRACE_TONES[stage] || "default";
}

const preStyle: CSSProperties = {
  margin: "6px 0 0",
  padding: 10,
  borderRadius: 8,
  background: "var(--surface, #fff)",
  border: "1px solid var(--border, #e2e8f0)",
  overflow: "auto",
  maxHeight: 240,
  fontSize: 12,
  whiteSpace: "pre-wrap",
  wordBreak: "break-word"
};

function LlmTraceLog({ events }: { events: TraceEvent[] }) {
  return (
    <div style={{ display: "grid", gap: 8 }}>
      {events.map((ev, i) => {
        const body = typeof ev.body === "string" ? ev.body : "";
        const payload = typeof ev.payload === "string" ? ev.payload : "";
        const message = typeof ev.message === "string" ? ev.message : "";
        const hint = typeof ev.hint === "string" ? ev.hint : "";
        const url = typeof ev.url === "string" ? ev.url : "";
        const method = typeof ev.method === "string" ? ev.method : "";
        const errorType = typeof ev.error_type === "string" ? ev.error_type : "";
        return (
          <div
            key={`${i}-${ev.stage}-${ev.at_ms}`}
            style={{
              border: "1px solid var(--border, #e2e8f0)",
              borderRadius: 10,
              padding: 10,
              background: "var(--surface-2, #f8fafc)"
            }}
          >
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
              <Badge tone={traceTone(ev.stage)}>{ev.stage}</Badge>
              <span className="hint" dir="ltr">
                +{ev.at_ms}ms
              </span>
              {ev.status_code != null ? <Badge>{String(ev.status_code)}</Badge> : null}
              {ev.duration_ms != null ? (
                <span className="hint" dir="ltr">
                  {String(ev.duration_ms)} ms
                </span>
              ) : null}
              {ev.attempt != null ? (
                <span className="hint" dir="ltr">
                  attempt {String(ev.attempt)}
                  {ev.max_attempts != null ? `/${String(ev.max_attempts)}` : ""}
                </span>
              ) : null}
              {ev.reason != null ? <span className="hint" dir="ltr">{String(ev.reason)}</span> : null}
              {ev.wait_s != null ? (
                <span className="hint" dir="ltr">
                  wait {String(ev.wait_s)}s
                </span>
              ) : null}
            </div>
            <div dir="ltr" style={{ marginTop: 6, fontSize: 12 }}>
              {method || url ? (
                <div style={{ wordBreak: "break-all" }}>
                  <strong>{method}</strong> {url}
                </div>
              ) : null}
              {errorType ? <div>{errorType}</div> : null}
              {message ? <div style={{ color: "var(--danger, #dc2626)" }}>{message}</div> : null}
              {hint ? <div>{hint}</div> : null}
              {ev.provider != null ? (
                <div className="hint">
                  provider={String(ev.provider)} model={String(ev.model ?? "")}
                </div>
              ) : null}
              {ev.headers ? (
                <pre style={preStyle}>{JSON.stringify(ev.headers, null, 2)}</pre>
              ) : null}
              {payload ? <pre style={preStyle}>{payload}</pre> : null}
              {body ? <pre style={preStyle}>{body}</pre> : null}
            </div>
          </div>
        );
      })}
    </div>
  );
}

export default function SuperAiPlaygroundPage() {
  const toast = useToast();
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [cfg, setCfg] = useState<AiDefaults | null>(null);
  const [businesses, setBusinesses] = useState<Business[]>([]);

  const [orgId, setOrgId] = useState("");
  const [message, setMessage] = useState("سلام، قیمت پلن رشد چقدره؟");
  const [leadName, setLeadName] = useState("مشتری تست");
  const [leadStage, setLeadStage] = useState("جدید");
  const [agentRole, setAgentRole] = useState("");
  const [systemOverride, setSystemOverride] = useState("");
  const [useOverride, setUseOverride] = useState(false);
  const [temperature, setTemperature] = useState(0.4);
  const [result, setResult] = useState<PlayResult | null>(null);
  const [showPrompt, setShowPrompt] = useState(false);

  const [baseUrlInput, setBaseUrlInput] = useState("");
  const [apiKeyInput, setApiKeyInput] = useState("");
  const [models, setModels] = useState<string[]>([]);
  const [modelOverride, setModelOverride] = useState("");
  const [modelsBusy, setModelsBusy] = useState(false);
  const [modelsHint, setModelsHint] = useState("");

  useEffect(() => {
    (async () => {
      setLoading(true);
      try {
        const [ai, biz] = await Promise.all([
          api<AiDefaults>("/admin/ai-defaults", { platform: true }),
          api<Business[]>("/admin/businesses", { platform: true }).catch(() => [])
        ]);
        setCfg(ai);
        setBusinesses(biz || []);
        setBaseUrlInput(ai.base_url || "");
        if (ai.llm_configured || ai.api_key_configured || ai.gemini_api_key_configured) {
          void fetchModels({ baseUrl: ai.base_url || "", silent: true });
        }
      } catch (e) {
        toast.push(e instanceof Error ? e.message : "خطا", "err");
      } finally {
        setLoading(false);
      }
    })();
  }, [toast]);

  async function fetchModels(opts: { baseUrl?: string; apiKey?: string; silent?: boolean } = {}) {
    setModelsBusy(true);
    setModelsHint("");
    try {
      const res = await api<{ ok: boolean; provider: string; models: string[] }>(
        "/admin/ai-models",
        {
          method: "POST",
          platform: true,
          body: JSON.stringify({
            base_url: (opts.baseUrl ?? baseUrlInput).trim(),
            api_key: (opts.apiKey ?? apiKeyInput).trim()
          })
        }
      );
      const list = res.models || [];
      setModels(list);
      setModelOverride((prev) => (prev && list.includes(prev) ? prev : ""));
      setModelsHint(
        list.length
          ? `${list.length.toLocaleString("fa-IR")} مدل بارگذاری شد`
          : "مدلی برای این کلید برنگشت"
      );
    } catch (e) {
      const msg = e instanceof Error ? e.message : "خطا در بارگذاری مدل‌ها";
      setModels([]);
      setModelsHint(msg);
      if (!opts.silent) toast.push(msg, "err");
    } finally {
      setModelsBusy(false);
    }
  }

  async function run() {
    if (!message.trim()) {
      toast.push("پیام مشتری را وارد کنید", "err");
      return;
    }
    if (
      !apiKeyInput.trim() &&
      !cfg?.llm_configured &&
      !cfg?.gemini_api_key_configured &&
      !cfg?.api_key_configured
    ) {
      toast.push("اول کلید API را اینجا یا در تنظیمات AI وارد کنید", "err");
      return;
    }
    setBusy(true);
    setResult(null);
    try {
      const res = await api<PlayResult>("/admin/ai-playground", {
        method: "POST",
        platform: true,
        body: JSON.stringify({
          message: message.trim(),
          org_id: orgId,
          lead_name: leadName.trim() || "مشتری تست",
          lead_stage: leadStage,
          agent_role_override: agentRole.trim(),
          system_prompt_override: useOverride ? systemOverride.trim() : "",
          temperature,
          base_url_override: baseUrlInput.trim(),
          api_key_override: apiKeyInput.trim(),
          model_override: modelOverride
        })
      });
      setResult(res);
      if (res.ok === false) {
        toast.push(res.error || "درخواست LLM ناموفق بود", "err");
      }
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setBusy(false);
    }
  }

  return (
    <SuperShell
      title="زمین‌بازی AI"
      sub="تست پاسخ با کلید، مدل و پرامپت پیکربندی‌شده پلتفرم"
      actions={
        <Link href="/super/ai" className="btn secondary">
          تنظیمات AI
        </Link>
      }
    >
      {loading || !cfg ? (
        <PageLoading />
      ) : (
        <div className="stack" style={{ display: "grid", gap: 16 }}>
          <Card
            title="پیکربندی فعال"
            help={{
              title: "پیکربندی",
              body: "همین کلید و مدل ذخیره‌شده در تنظیمات AI برای تولید پاسخ استفاده می‌شود."
            }}
          >
            <p style={{ margin: 0 }}>
              وضعیت:{" "}
              <Badge
                tone={
                  cfg.llm_configured || cfg.api_key_configured || cfg.gemini_api_key_configured
                    ? "accent"
                    : "danger"
                }
              >
                {cfg.llm_configured || cfg.api_key_configured || cfg.gemini_api_key_configured
                  ? "آماده"
                  : "تنظیم نشده"}
              </Badge>
              {(cfg.active_key_masked || cfg.api_key_masked || cfg.gemini_api_key_masked) && (
                <>
                  {" · "}
                  <code>
                    {cfg.active_key_masked || cfg.api_key_masked || cfg.gemini_api_key_masked}
                  </code>
                </>
              )}
              {" · "}
              ارائه‌دهنده: <strong>{cfg.provider || "—"}</strong>
              {" · "}
              مدل: <strong>{cfg.model || cfg.gemini_model || "—"}</strong>
              {cfg.base_url ? (
                <>
                  {" · "}
                  <span className="hint" dir="ltr">
                    {cfg.base_url}
                  </span>
                </>
              ) : null}
            </p>
            {!(cfg.llm_configured || cfg.api_key_configured || cfg.gemini_api_key_configured) ? (
              <p className="hint" style={{ marginTop: 10 }}>
                برای تست، از{" "}
                <Link href="/super/ai">تنظیمات AI</Link> کلید و Base URL را ذخیره کنید.
              </p>
            ) : null}
          </Card>

          <Card
            title="اتصال و انتخاب مدل"
            help={{
              title: "بارگذاری مدل‌ها",
              body: "کلید و Base URL را وارد کنید؛ لیست مدل‌های مجاز این کلید خودکار بارگذاری و در فهرست مدل نمایش داده می‌شود. خالی گذاشتن، از مقادیر ذخیره‌شده تنظیمات AI استفاده می‌کند."
            }}
            actions={
              <Button
                variant="secondary"
                loading={modelsBusy}
                onClick={() => void fetchModels({ silent: false })}
              >
                بارگذاری مدل‌ها
              </Button>
            }
          >
            <div className="form-grid">
              {(cfg.provider || "openai_compatible").toLowerCase() === "gemini" ? (
                <label className="full">
                  کلید Gemini{" "}
                  {cfg.gemini_api_key_configured ? (
                    <span className="hint">
                      (ذخیره‌شده: <code>{cfg.gemini_api_key_masked}</code> — خالی = استفاده از همان)
                    </span>
                  ) : null}
                  <input
                    type="password"
                    value={apiKeyInput}
                    onChange={(e) => setApiKeyInput(e.target.value)}
                    placeholder="AIza…"
                    autoComplete="off"
                    dir="ltr"
                    style={{ textAlign: "left" }}
                  />
                </label>
              ) : (
                <>
                  <label className="full">
                    Base URL
                    <input
                      value={baseUrlInput}
                      onChange={(e) => setBaseUrlInput(e.target.value)}
                      placeholder="https://api.groq.com/openai/v1"
                      dir="ltr"
                      style={{ textAlign: "left" }}
                    />
                  </label>
                  <label className="full">
                    API Key{" "}
                    {cfg.api_key_configured ? (
                      <span className="hint">
                        (ذخیره‌شده: <code>{cfg.api_key_masked}</code> — خالی = استفاده از همان)
                      </span>
                    ) : null}
                    <input
                      type="password"
                      value={apiKeyInput}
                      onChange={(e) => setApiKeyInput(e.target.value)}
                      placeholder="gsk_… / sk-…"
                      autoComplete="off"
                      dir="ltr"
                      style={{ textAlign: "left" }}
                    />
                  </label>
                </>
              )}
              <label className="full">
                مدل
                <SearchSelect
                  value={modelOverride}
                  onChange={setModelOverride}
                  placeholder={cfg.model || cfg.gemini_model || "پیش‌فرض تنظیمات"}
                  ariaLabel="انتخاب مدل"
                >
                  <option value="">
                    پیش‌فرض تنظیمات ({cfg.model || cfg.gemini_model || "—"})
                  </option>
                  {models.map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                </SearchSelect>
              </label>
              {modelsHint ? (
                <p className="full hint" style={{ margin: 0 }}>
                  {modelsHint}
                </p>
              ) : null}
            </div>
          </Card>

          <Card
            title="سناریو تست"
            help={{
              title: "سناریو",
              body: "می‌توانید فقط پرامپت پلتفرم را تست کنید یا یک کسب‌وکار انتخاب کنید تا دانش و پالیسی همان سازمان هم اعمال شود."
            }}
          >
            <div className="form-grid">
              <label className="full">
                کسب‌وکار (اختیاری — برای دانش سازمانی)
                <SearchSelect
                  value={orgId}
                  onChange={setOrgId}
                  placeholder="بدون سازمان — فقط پلتفرم"
                  ariaLabel="کسب‌وکار"
                >
                  <option value="">بدون سازمان — فقط پلتفرم</option>
                  {businesses.map((b) => (
                    <option key={b.org_id} value={b.org_id}>
                      {b.name} ({b.plan})
                    </option>
                  ))}
                </SearchSelect>
              </label>
              <label>
                نام لید تست
                <input value={leadName} onChange={(e) => setLeadName(e.target.value)} />
              </label>
              <label>
                مرحله  قیف 
                <SearchSelect value={leadStage} onChange={setLeadStage} ariaLabel="مرحله قیف">
                  {STAGES.map((s) => (
                    <option key={s} value={s}>
                      {s}
                    </option>
                  ))}
                </SearchSelect>
              </label>
              <label>
                نقش عامل (اختیاری)
                <input
                  value={agentRole}
                  onChange={(e) => setAgentRole(e.target.value)}
                  placeholder="مثلاً مشاور فروش تور"
                />
              </label>
              <label>
                دما (temperature)
                <input
                  type="number"
                  min={0}
                  max={1.5}
                  step={0.05}
                  value={temperature}
                  onChange={(e) => setTemperature(Number(e.target.value))}
                />
              </label>
              <label className="full">
                پیام مشتری
                <textarea
                  rows={4}
                  value={message}
                  onChange={(e) => setMessage(e.target.value)}
                  placeholder="پیام نمونه مشتری…"
                />
              </label>
              <label className="full" style={{ display: "flex", gap: 10, alignItems: "center" }}>
                <input
                  type="checkbox"
                  checked={useOverride}
                  onChange={(e) => setUseOverride(e.target.checked)}
                />
                <span>سیستم‌پرامپت موقت (جایگزین پرامپت ذخیره‌شده — ذخیره نمی‌شود)</span>
              </label>
              {useOverride ? (
                <label className="full">
                  سیستم‌پرامپت تست
                  <textarea
                    rows={5}
                    value={systemOverride}
                    onChange={(e) => setSystemOverride(e.target.value)}
                    placeholder={cfg.system_prompt || "پرامپت تست…"}
                  />
                </label>
              ) : (
                <div className="full hint" style={{ whiteSpace: "pre-wrap" }}>
                  پرامپت فعلی پلتفرم:
                  {"\n"}
                  {(cfg.system_prompt || "—").slice(0, 400)}
                  {(cfg.system_prompt || "").length > 400 ? "…" : ""}
                </div>
              )}
            </div>
            <div style={{ marginTop: 14, display: "flex", gap: 10, flexWrap: "wrap" }}>
              <Button
                loading={busy}
                onClick={run}
                disabled={
                  !(cfg.llm_configured || cfg.api_key_configured || cfg.gemini_api_key_configured)
                }
              >
                اجرای تست
              </Button>
              <Button
                variant="secondary"
                disabled={busy}
                onClick={() => {
                  setMessage("سلام، قیمت پلن رشد چقدره؟");
                  setResult(null);
                }}
              >
                نمونه پیام
              </Button>
            </div>
          </Card>

          {result && result.ok === false ? (
            <Card
              title="درخواست ناموفق"
              help={{
                title: "خطا",
                body: "درخواست به سرویس LLM انجام نشد. جزئیات دقیق در لاگ پایین آمده است."
              }}
            >
              <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 12 }}>
                <Badge tone="danger">ناموفق</Badge>
                <Badge>{result.elapsed_ms.toLocaleString("fa-IR")} ms</Badge>
                {result.org_name ? <Badge>{result.org_name}</Badge> : null}
              </div>
              <div
                style={{
                  whiteSpace: "pre-wrap",
                  padding: 14,
                  borderRadius: 12,
                  background: "var(--surface-2, #f1f5f9)",
                  lineHeight: 1.7,
                  color: "var(--danger, #dc2626)"
                }}
              >
                {result.error || "خطای نامشخص"}
              </div>
            </Card>
          ) : null}

          {result && result.ok ? (
            <Card
              title="نتیجه"
              help={{
                title: "نتیجه",
                body: "پاسخ واقعی مدل با تنظیمات فعال. منابع از دانش کسب‌وکار انتخاب‌شده می‌آیند."
              }}
              actions={
                <Button variant="secondary" onClick={() => setShowPrompt((v) => !v)}>
                  {showPrompt ? "مخفی کردن پرامپت" : "نمایش پرامپت استفاده‌شده"}
                </Button>
              }
            >
              <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 12 }}>
                <Badge tone="accent">{result.provider}</Badge>
                <Badge>{result.model}</Badge>
                <Badge tone="success">
                  اطمینان {(result.confidence * 100).toFixed(0)}٪
                </Badge>
                <Badge>{result.elapsed_ms.toLocaleString("fa-IR")} ms</Badge>
                {result.org_name ? <Badge>{result.org_name}</Badge> : null}
                <Badge>
                  دانش: {result.knowledge_hits.toLocaleString("fa-IR")}
                </Badge>
              </div>
              <div
                style={{
                  whiteSpace: "pre-wrap",
                  padding: 14,
                  borderRadius: 12,
                  background: "var(--surface-2, #f1f5f9)",
                  lineHeight: 1.7
                }}
              >
                {result.reply}
              </div>
              {result.sources?.length ? (
                <div style={{ marginTop: 14 }}>
                  <div className="hint" style={{ marginBottom: 6 }}>
                    منابع دانش
                  </div>
                  <ul style={{ margin: 0, paddingInlineStart: 18 }}>
                    {result.sources.map((s, i) => (
                      <li key={`${i}-${s.slice(0, 24)}`} className="hint">
                        {s}
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
              {showPrompt ? (
                <pre
                  style={{
                    marginTop: 14,
                    marginBottom: 0,
                    padding: 12,
                    borderRadius: 10,
                    background: "var(--surface-2, #f1f5f9)",
                    overflow: "auto",
                    maxHeight: 280,
                    fontSize: 12,
                    whiteSpace: "pre-wrap"
                  }}
                >
                  {result.system_prompt_used || "—"}
                </pre>
              ) : null}
            </Card>
          ) : null}

          {result?.llm_trace?.length ? (
            <Card
              title="لاگ درخواست LLM"
              help={{
                title: "لاگ دقیق",
                body: "هر مرحله از تماس با سرویس LLM: پیکربندی، بدنه درخواست، پاسخ، تلاش‌های دوباره و خطا. کلید API به‌صورت [REDACTED] نمایش داده می‌شود."
              }}
              actions={
                <Button variant="secondary" onClick={() => setResult(null)}>
                  پاک کردن لاگ
                </Button>
              }
            >
              <LlmTraceLog events={result.llm_trace} />
            </Card>
          ) : null}
        </div>
      )}
    </SuperShell>
  );
}
