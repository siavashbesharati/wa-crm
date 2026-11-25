"use client";

import { useCallback, useEffect, useState } from "react";
import SuperShell from "@/components/SuperShell";
import { api } from "@/lib/api";
import { Badge, Card } from "@/components/ui/Card";
import { PageLoading } from "@/components/ui/Spinner";
import { useToast } from "@/components/ui/Toast";

type ExceptionItem = {
  id: string;
  method: string;
  path: string;
  status_code: number;
  exception_type: string;
  message: string;
  traceback: string;
  created_at: string;
};

type ListResp = { total: number; items: ExceptionItem[] };

export default function SuperErrorsPage() {
  const toast = useToast();
  const [loading, setLoading] = useState(true);
  const [data, setData] = useState<ListResp | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const [clearing, setClearing] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setData(await api<ListResp>("/admin/exception-logs?limit=100", { platform: true }));
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    load();
  }, [load]);

  async function clearAll() {
    if (!confirm("همهٔ لاگ خطاها پاک شود؟")) return;
    setClearing(true);
    try {
      await api("/admin/exception-logs", { method: "DELETE", platform: true });
      toast.push("لاگ‌ها پاک شد", "ok");
      setOpenId(null);
      await load();
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setClearing(false);
    }
  }

  return (
    <SuperShell
      title="لاگ خطاها"
      sub="استثناهای اخیر API — برای عیب‌یاب ingest و کانکتورها"
    >
      {loading || !data ? (
        <PageLoading />
      ) : (
        <div className="stack" style={{ display: "grid", gap: 16 }}>
          <Card title="خلاصه">
            <div className="flex gap-wrap" style={{ alignItems: "center", gap: 12 }}>
              <span>
                تعداد کل: <strong>{data.total.toLocaleString("fa-IR")}</strong>
              </span>
              <button
                type="button"
                className="btn secondary"
                disabled={clearing || data.total === 0}
                onClick={clearAll}
              >
                {clearing ? "…" : "پاک کردن همه"}
              </button>
              <button type="button" className="btn secondary" onClick={load}>
                بروزرسانی
              </button>
            </div>
          </Card>

          <Card title="رویدادها">
            {data.items.length === 0 ? (
              <p style={{ margin: 0, color: "var(--muted)" }}>خطایی ثبت نشده است.</p>
            ) : (
              <div className="stack" style={{ gap: 8 }}>
                {data.items.map((row) => (
                  <div
                    key={row.id}
                    className="card-inset"
                    style={{ padding: 12, cursor: "pointer" }}
                    onClick={() => setOpenId(openId === row.id ? null : row.id)}
                  >
                    <div className="flex gap-wrap" style={{ justifyContent: "space-between", gap: 8 }}>
                      <span>
                        <Badge tone="danger">{row.status_code}</Badge>{" "}
                        <code style={{ fontSize: 12 }}>{row.method}</code>{" "}
                        <span style={{ fontSize: 13 }}>{row.path}</span>
                      </span>
                      <span style={{ fontSize: 12, color: "var(--muted)" }}>
                        {row.exception_type}
                      </span>
                    </div>
                    {row.message ? (
                      <p style={{ margin: "8px 0 0", fontSize: 13 }}>{row.message}</p>
                    ) : null}
                    {openId === row.id && row.traceback ? (
                      <pre
                        style={{
                          marginTop: 10,
                          fontSize: 11,
                          maxHeight: 280,
                          overflow: "auto",
                          whiteSpace: "pre-wrap",
                          direction: "ltr",
                          textAlign: "left",
                        }}
                      >
                        {row.traceback}
                      </pre>
                    ) : null}
                  </div>
                ))}
              </div>
            )}
          </Card>
        </div>
      )}
    </SuperShell>
  );
}