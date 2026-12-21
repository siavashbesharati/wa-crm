"use client";

import { useEffect, useState } from "react";
import SuperShell from "@/components/SuperShell";
import { api } from "@/lib/api";
import { Badge, Card } from "@/components/ui/Card";
import { PageLoading } from "@/components/ui/Spinner";
import { useToast } from "@/components/ui/Toast";

type Release = {
  version: string;
  filename: string;
  kind: "exe" | "zip";
  size_bytes: number;
  built_at: number;
  sha256: string;
  download_url: string;
};

type ReleasesOut = {
  ok: boolean;
  count: number;
  latest: string;
  releases: Release[];
};

const LATEST_DOWNLOAD_URL = "/api/desktop/download/latest";

function sizeLabel(bytes: number) {
  if (!bytes) return "—";
  const mb = bytes / 1024 / 1024;
  return mb >= 1 ? `${mb.toFixed(1)} MB` : `${(bytes / 1024).toFixed(0)} KB`;
}

export default function SuperDesktopPage() {
  const toast = useToast();
  const [loading, setLoading] = useState(true);
  const [data, setData] = useState<ReleasesOut | null>(null);

  useEffect(() => {
    (async () => {
      try {
        setData(await api<ReleasesOut>("/desktop/releases"));
      } catch (e) {
        toast.push(e instanceof Error ? e.message : "خطا", "err");
      } finally {
        setLoading(false);
      }
    })();
  }, [toast]);

  async function copyLink(downloadPath: string) {
    const url = `${window.location.origin}${downloadPath}`;
    try {
      await navigator.clipboard.writeText(url);
      toast.push("لینک دانلود کپی شد", "ok");
    } catch {
      toast.push(url, "ok");
    }
  }

  async function copyInstall() {
    try {
      await navigator.clipboard.writeText(installCommand);
      toast.push("دستور نصب کپی شد", "ok");
    } catch {
      toast.push("کلیپ‌بورد در دسترس نیست", "err");
    }
  }

  if (loading) {
    return (
      <SuperShell title="نسخه دسکتاپ" sub="نسخه‌های آماده دانلود">
        <PageLoading />
      </SuperShell>
    );
  }

  const releases = data?.releases || [];
  const installCommand = `powershell -NoProfile -ExecutionPolicy Bypass -Command "iwr ${window.location.origin}/api/desktop/install.ps1 -UseBasicParsing | iex"`;

  return (
    <SuperShell title="نسخه دسکتاپ" sub="نسخه‌های ویندوز که روی سرور منتشر شده‌اند">
      <div className="stack" style={{ display: "grid", gap: 16 }}>
        {!releases.length ? (
          <Card
            title="هنوز فایلی منتشر نشده"
            help={{
              title: "چرا خالی است",
              body: "این API فقط پوشه انتشار را می‌خواند؛ چیزی می‌سازد یا امضا نمی‌کند. دو راه بیلد هست: platform/desktop/build-payload.sh روی همین سرور (CPython قابل‌حمل ویندوز + وین‌های آماده، بدون ماشین ویندوز) یا platform/desktop/build.ps1 روی ویندوز با PyInstaller."
            }}
          >
            <p style={{ margin: 0 }}>
              روی سرور <code>platform/desktop/build-payload.sh</code> را اجرا کنید و فایل zip به‌همراه{" "}
              <code>.zip.sha256</code> را در <code>BIDAR_RELEASES_DIR</code> (پیش‌فرض{" "}
              <code>/var/lib/bidar/releases</code>) بگذارید.
            </p>
          </Card>
        ) : (
          <Card
            title={`انتشارها (${releases.length})`}
            help={{
              title: "راستی‌آزمایی",
              body: "SHA-256 از فایل sidecar کنار zip خوانده می‌شود و در نبود آن محاسبه و کش می‌شود. لینک دانلود عمومی است؛ کلید لایسنس هنگام فعال‌سازی بررسی می‌شود."
            }}
          >
            <table>
              <thead>
                <tr>
                  <th>نسخه</th>
                  <th>حجم</th>
                  <th>ساخت</th>
                  <th>SHA-256</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {releases.map((release) => (
                  <tr key={release.filename}>
                    <td>
                      <strong>{release.version}</strong>
                      {release.version === data?.latest ? (
                        <>
                          {" · "}
                          <Badge tone="accent">آخرین</Badge>
                        </>
                      ) : null}
                    </td>
                    <td>{sizeLabel(release.size_bytes)}</td>
                    <td>{new Date(release.built_at * 1000).toLocaleString("fa-IR")}</td>
                    <td>
                      <code style={{ fontSize: 11 }}>{release.sha256.slice(0, 12)}…</code>
                    </td>
                    <td>
                      <a className="btn btn-sm" href={release.download_url}>
                        دانلود
                      </a>{" "}
                      <button type="button" className="btn btn-sm" onClick={() => copyLink(release.download_url)}>
                        کپی لینک
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        )}
        {releases[0] ? (
          <Card
            title={`آخرین نسخه: ${releases[0].version}`}
            help={{
              title: "این لینک عمومی است",
              body: "هر کس لینک را داشته باشد فایل را می‌گیرد؛ نسخه دسکتاپ هیچ راز سروری با خود نمی‌برد. کنترل دسترسی به کلید لایسنس هنگام فعال‌سازی سپرده می‌شود، نه به فهرست فایل‌ها."
            }}
          >
            <div dir="ltr" style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
              <a className="btn" href={LATEST_DOWNLOAD_URL} style={{ fontWeight: 700 }}>
                ↓ {releases[0].filename}
              </a>
              <span style={{ opacity: 0.75 }}>
                {sizeLabel(releases[0].size_bytes)} · {releases[0].kind === "exe" ? "تک‌فایل، دو کلیک" : "zip، باید استخراج شود"}
              </span>
              <button type="button" className="btn btn-sm" onClick={() => copyLink(LATEST_DOWNLOAD_URL)}>
                کپی لینک
              </button>
            </div>
          </Card>
        ) : null}
        {releases.some((r) => r.kind === "zip") ? (
          <Card
            title="دستور نصب برای مشتری"
            help={{
              title: "چطور کار می‌کند",
              body: "مشتری همین یک خط را در cmd اجرا می‌کند: نسخه آخر را از همین سرور می‌گیرد، sha256 را می‌سنجد، در %LOCALAPPDATA%\\Bidar باز می‌کند و برنامه را بالا می‌آورد. اجرای دوباره همان خط یعنی آپدیت. نه ادمین لازم دارد، نه پایتون یا نود."
            }}
          >
            <div dir="ltr" style={{ display: "flex", gap: 8, alignItems: "stretch", flexWrap: "wrap" }}>
              <code
                style={{
                  flex: "1 1 420px",
                  fontSize: 11,
                  wordBreak: "break-all",
                  padding: "8px 10px",
                  border: "1px solid var(--line)",
                  borderRadius: 8,
                }}
              >
                {installCommand}
              </code>
              <button type="button" className="btn btn-sm" onClick={copyInstall}>
                کپی دستور
              </button>
            </div>
          </Card>
        ) : null}
      </div>
    </SuperShell>
  );
}
