"use client";

import { useState } from "react";
import Link from "next/link";
import Shell from "@/components/Shell";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { api } from "@/lib/api";
import { useToast } from "@/components/ui/Toast";

type PlaygroundResult = {
  ok: boolean;
  reply: string;
  provider: string;
  model: string;
  ai_mode: "server" | "byok";
  billing_scope: "platform" | "customer";
  confidence?: number;
  sources?: string[];
  knowledge_hits?: number;
  elapsed_ms?: number;
};

export default function AiPlaygroundPage() {
  const [message, setMessage] = useState("");
  const [leadName, setLeadName] = useState("مشتری تست");
  const [leadStage, setLeadStage] = useState("جدید");
  const [temperature, setTemperature] = useState(0.4);
  const [systemPrompt, setSystemPrompt] = useState("");
  const [roleOverride, setRoleOverride] = useState("");
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<PlaygroundResult | null>(null);
  const [error, setError] = useState("");
  const toast = useToast();

  async function run() {
    const text = message.trim();
    if (!text) {
      toast.push("متن پیام تست را وارد کنید", "err");
      return;
    }
    setLoading(true);
    setError("");
    setResult(null);
    try {
      const out = await api<PlaygroundResult>("/ai/playground", {
        method: "POST",
        body: JSON.stringify({
          message: text,
          lead_name: leadName.trim() || "مشتری تست",
          lead_stage: leadStage.trim() || "جدید",
          temperature,
          system_prompt_override: systemPrompt.trim() || undefined,
          agent_role_override: roleOverride.trim() || undefined
        })
      });
      setResult(out);
    } catch (e) {
      setError(e instanceof Error ? e.message : "خطا در اجرای Playground");
    } finally {
      setLoading(false);
    }
  }

  return (
    <Shell title="پلی‌گراند AI" sub="تست پاسخ دستیار با تنظیمات فعلی">
      <Card
        title="پیام تست"
        help={{
          title: "تست بدون تغییر تنظیمات",
          body: "این پیام با همان حالت فعال (Server AI یا BYOK)، دستیار، دانش سازمانی و سیاست پاسخ فعلی اجرا می‌شود. متن‌های موقت این صفحه ذخیره نمی‌شوند."
        }}
      >
        <div className="ai-settings-stack">
          <label className="full">
            پیام مشتری
            <textarea
              rows={4}
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              placeholder="مثلاً: قیمت پکیج شما چقدر است؟"
              style={{ width: "100%" }}
            />
          </label>
          <div className="form-grid">
            <label>
              نام لید
              <input value={leadName} onChange={(e) => setLeadName(e.target.value)} />
            </label>
            <label>
              مرحله قیف
              <input value={leadStage} onChange={(e) => setLeadStage(e.target.value)} />
            </label>
            <label>
              Temperature
              <input
                type="number"
                min={0}
                max={1.5}
                step={0.05}
                value={temperature}
                onChange={(e) => setTemperature(Number(e.target.value))}
              />
            </label>
          </div>
          <label className="full">
            نقش موقت (اختیاری)
            <input
              value={roleOverride}
              onChange={(e) => setRoleOverride(e.target.value)}
              placeholder="مثلاً مشاور فروش تور"
              style={{ width: "100%" }}
            />
          </label>
          <label className="full">
            دستور سیستمی موقت (اختیاری)
            <textarea
              rows={3}
              value={systemPrompt}
              onChange={(e) => setSystemPrompt(e.target.value)}
              placeholder="خالی = استفاده از تنظیمات ذخیره‌شده"
              style={{ width: "100%" }}
            />
          </label>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <Button loading={loading} onClick={() => void run()}>
              اجرای تست
            </Button>
            <Link href="/ai-settings" className="btn secondary">
              تنظیمات AI
            </Link>
            <Link href="/knowledge" className="btn secondary">
              دانش سازمانی
            </Link>
          </div>
        </div>
      </Card>

      {error ? (
        <Card title="خطا">
          <p style={{ margin: 0, color: "#b42318" }}>{error}</p>
        </Card>
      ) : null}

      {result ? (
        <Card title="نتیجه">
          <div className="ai-settings-stack">
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <span className="hint">
                حالت: {result.ai_mode === "byok" ? "BYOK" : "Server AI"}
              </span>
              <span className="hint">ارائه‌دهنده: {result.provider || "—"}</span>
              <span className="hint">مدل: {result.model || "—"}</span>
              {typeof result.elapsed_ms === "number" ? (
                <span className="hint">{result.elapsed_ms} میلی‌ثانیه</span>
              ) : null}
              {typeof result.knowledge_hits === "number" ? (
                <span className="hint">یافته‌های دانش: {result.knowledge_hits}</span>
              ) : null}
            </div>
            <div
              style={{
                whiteSpace: "pre-wrap",
                lineHeight: 1.9,
                padding: 12,
                borderRadius: 10,
                background: "var(--surface-2, #f6f7f9)"
              }}
            >
              {result.reply}
            </div>
            {result.sources && result.sources.length > 0 ? (
              <details>
                <summary className="hint">منابع دانش استفاده‌شده</summary>
                <ul>
                  {result.sources.map((src, idx) => (
                    <li key={idx} className="hint">
                      {src}
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
          </div>
        </Card>
      ) : null}
    </Shell>
  );
}
