"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Shell from "@/components/Shell";
import { Badge, EmptyState } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/ui/Modal";
import { PageLoading } from "@/components/ui/Spinner";
import { SearchSelect } from "@/components/ui/SearchSelect";
import {
  IconBack,
  IconClose,
  IconDownload,
  IconPaperclip,
  IconPhone,
  IconPlus,
  IconWhatsApp
} from "@/components/ui/Icons";
import { api, downloadFile } from "@/lib/api";
import { useToast } from "@/components/ui/Toast";
import { formatJalali } from "@/lib/jalali";

type TicketAttachment = {
  name: string;
  mime: string;
  size: number;
  url: string;
};

type TicketRow = {
  id: string;
  subject: string;
  status: string;
  priority: string;
  category: string;
  created_at: string | null;
  updated_at: string | null;
  message_count?: number;
};

type TicketMessage = {
  id: string;
  sender_side: string;
  body: string;
  user_name: string;
  created_at: string | null;
  attachment?: TicketAttachment | null;
};

type TicketDetail = TicketRow & { messages: TicketMessage[] };

type TicketCreated = { ticket: TicketDetail; message_id?: string };

const STATUS_FA: Record<string, string> = {
  open: "باز",
  in_progress: "در حال بررسی",
  resolved: "حل‌شده",
  closed: "بسته"
};

const CAT_FA: Record<string, string> = {
  general: "عمومی",
  billing: "پرداخت / اشتراک",
  technical: "فنی",
  ai: "هوش مصنوعی"
};

const PRIORITY_FA: Record<string, string> = {
  low: "کم",
  normal: "عادی",
  high: "فوری"
};

const MAX_ATTACHMENT_BYTES = 8 * 1024 * 1024;

function statusTone(s: string): "accent" | "danger" | "success" | "default" {
  if (s === "resolved") return "success";
  if (s === "closed") return "danger";
  if (s === "open" || s === "in_progress") return "accent";
  return "default";
}

function formatBytes(size: number): string {
  if (!size) return "۰ بایت";
  const units = ["بایت", "کیلوبایت", "مگابایت"];
  let value = size;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const digits = new Intl.NumberFormat("fa-IR", {
    maximumFractionDigits: unit === 0 ? 0 : 1
  }).format(value);
  return `${digits} ${units[unit]}`;
}

function AttachmentField({
  file,
  onChange,
  disabled,
  hint = true,
  label = "افزودن فایل (اختیاری)"
}: {
  file: File | null;
  onChange: (file: File | null) => void;
  disabled?: boolean;
  hint?: boolean;
  label?: string;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  return (
    <div className="ticket-attach">
      <input
        ref={inputRef}
        type="file"
        hidden
        onChange={(e) => {
          const picked = e.target.files?.[0] || null;
          e.target.value = "";
          if (picked) onChange(picked);
        }}
        disabled={disabled}
      />
      {file ? (
        <span className="ticket-attach-chip">
          <IconPaperclip size={13} />
          <span className="ticket-attach-name" dir="auto">
            {file.name}
          </span>
          <span className="ticket-attach-size">{formatBytes(file.size)}</span>
          <button
            type="button"
            className="ticket-attach-remove"
            onClick={() => onChange(null)}
            disabled={disabled}
            aria-label="حذف فایل"
          >
            <IconClose size={12} />
          </button>
        </span>
      ) : (
        <Button
          type="button"
          size="sm"
          variant="secondary"
          disabled={disabled}
          onClick={() => inputRef.current?.click()}
        >
          <IconPaperclip size={13} />
          {label}
        </Button>
      )}
      {hint ? <span className="ticket-attach-hint">حداکثر ۸ مگابایت</span> : null}
    </div>
  );
}

export default function SupportPage() {
  const toast = useToast();
  const [loading, setLoading] = useState(true);
  const [rows, setRows] = useState<TicketRow[]>([]);
  const [detail, setDetail] = useState<TicketDetail | null>(null);
  const [busy, setBusy] = useState(false);
  const [reply, setReply] = useState("");
  const [replyFile, setReplyFile] = useState<File | null>(null);
  const [downloading, setDownloading] = useState<string | null>(null);

  const [composeOpen, setComposeOpen] = useState(false);
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [category, setCategory] = useState("general");
  const [priority, setPriority] = useState("normal");
  const [file, setFile] = useState<File | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api<{ tickets: TicketRow[] }>("/support/tickets");
      setRows(res.tickets || []);
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    load();
  }, [load]);

  async function openDetail(id: string) {
    try {
      const t = await api<TicketDetail>(`/support/tickets/${id}`);
      setDetail(t);
      setReply("");
      setReplyFile(null);
      setComposeOpen(false);
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    }
  }

  function resetCompose() {
    setSubject("");
    setBody("");
    setCategory("general");
    setPriority("normal");
    setFile(null);
  }

  function openCompose() {
    resetCompose();
    setComposeOpen(true);
  }

  function pickFile(f: File | null, apply: (value: File | null) => void) {
    if (f && f.size > MAX_ATTACHMENT_BYTES) {
      toast.push("حجم فایل باید کمتر از ۸ مگابایت باشد", "err");
      return;
    }
    apply(f);
  }

  async function uploadAttachment(ticketId: string, messageId: string, f: File) {
    const form = new FormData();
    form.append("file", f);
    await api(`/support/tickets/${ticketId}/messages/${messageId}/attachment`, {
      method: "POST",
      body: form
    });
  }

  async function createTicket() {
    if (subject.trim().length < 3 || body.trim().length < 5) {
      toast.push("موضوع و متن را کامل وارد کنید", "err");
      return;
    }
    setBusy(true);
    try {
      const res = await api<TicketCreated>("/support/tickets", {
        method: "POST",
        body: JSON.stringify({
          subject: subject.trim(),
          body: body.trim(),
          category,
          priority
        })
      });
      let uploadFailed = false;
      if (file && res.message_id) {
        try {
          await uploadAttachment(res.ticket.id, res.message_id, file);
        } catch {
          uploadFailed = true;
        }
      }
      toast.push(
        uploadFailed ? "تیکت ثبت شد، اما فایل پیوست بارگذاری نشد" : "تیکت ثبت شد",
        uploadFailed ? "err" : "ok"
      );
      resetCompose();
      setComposeOpen(false);
      await load();
      if (res.ticket?.id) await openDetail(res.ticket.id);
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setBusy(false);
    }
  }

  async function sendReply() {
    if (!detail || !reply.trim()) return;
    setBusy(true);
    try {
      const res = await api<TicketCreated>(
        `/support/tickets/${detail.id}/messages`,
        {
          method: "POST",
          body: JSON.stringify({ body: reply.trim() })
        }
      );
      let uploadFailed = false;
      if (replyFile && res.message_id) {
        try {
          await uploadAttachment(detail.id, res.message_id, replyFile);
        } catch {
          uploadFailed = true;
        }
      }
      toast.push(
        uploadFailed ? "پیام ارسال شد، اما فایل پیوست بارگذاری نشد" : "پیام ارسال شد",
        uploadFailed ? "err" : "ok"
      );
      const id = detail.id;
      setReply("");
      setReplyFile(null);
      await load();
      await openDetail(id);
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setBusy(false);
    }
  }

  async function downloadAttachment(attachment: TicketAttachment) {
    setDownloading(attachment.url);
    try {
      const blob = await downloadFile(attachment.url);
      const href = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = href;
      link.download = attachment.name || "attachment";
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(href), 5000);
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "دریافت فایل ناموفق بود", "err");
    } finally {
      setDownloading(null);
    }
  }

  const canCreate = subject.trim().length >= 3 && body.trim().length >= 5;

  return (
    <Shell
      title="پشتیبانی"
      sub="ثبت و پیگیری تیکت با تیم پلتفرم"
      hideTabBar={!!detail}
      actions={
        !detail ? (
          <Button size="sm" onClick={openCompose}>
            <IconPlus size={13} />
            تیکت جدید
          </Button>
        ) : undefined
      }
    >
      {loading ? (
        <PageLoading />
      ) : (
        <div className={`tickets-page${detail ? " tickets-page--detail" : ""}`}>
          <section className="tickets-support-direct" aria-label="پشتیبانی مستقیم">
            <div className="tickets-support-direct-info">
              <span className="tickets-support-direct-kicker">پشتیبانی مستقیم</span>
              <strong>سیاوش بشارتی</strong>
              <a
                className="tickets-support-direct-number"
                href="tel:+989120674032"
                dir="ltr"
              >
                09120674032
              </a>
            </div>
            <div className="tickets-support-direct-actions">
              <a className="btn secondary sm" href="tel:+989120674032">
                <IconPhone size={13} />
                تماس
              </a>
              <a
                className="btn secondary sm"
                href="https://wa.me/989120674032"
                target="_blank"
                rel="noopener noreferrer"
              >
                <IconWhatsApp size={14} />
                واتساپ
              </a>
            </div>
          </section>

          <div className="tickets-layout">
            <section className="tickets-list-pane" aria-label="فهرست تیکت‌ها">
              <div className="tickets-list-head">
                <h2>تیکت‌های من</h2>
                <span className="hint">{rows.length.toLocaleString("fa-IR")} مورد</span>
              </div>
              {!rows.length ? (
                <EmptyState
                  title="تیکتی ندارید"
                  text="اولین درخواست پشتیبانی را ثبت کنید."
                  action={<Button onClick={openCompose}>تیکت جدید</Button>}
                />
              ) : (
                <ul className="tickets-list">
                  {rows.map((t) => {
                    const active = detail?.id === t.id;
                    return (
                      <li key={t.id}>
                        <button
                          type="button"
                          className={`tickets-row${active ? " active" : ""}`}
                          onClick={() => void openDetail(t.id)}
                        >
                          <div className="tickets-row-top">
                            <strong dir="auto">{t.subject}</strong>
                            <Badge tone={statusTone(t.status)}>
                              {STATUS_FA[t.status] || t.status}
                            </Badge>
                          </div>
                          <div className="tickets-row-meta">
                            <span>{CAT_FA[t.category] || t.category}</span>
                            <span>{PRIORITY_FA[t.priority] || t.priority}</span>
                            {typeof t.message_count === "number" ? (
                              <span>{t.message_count.toLocaleString("fa-IR")} پیام</span>
                            ) : null}
                            {t.updated_at || t.created_at ? (
                              <span>{formatJalali(t.updated_at || t.created_at)}</span>
                            ) : null}
                          </div>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )}
            </section>

            {detail ? (
              <section className="tickets-detail-pane" aria-label="جزئیات تیکت">
                <header className="tickets-detail-head">
                  <button
                    type="button"
                    className="tickets-back-btn"
                    aria-label="بازگشت به فهرست"
                    onClick={() => setDetail(null)}
                  >
                    <IconBack size={20} />
                  </button>
                  <div className="tickets-detail-titles">
                    <h2 dir="auto">{detail.subject}</h2>
                    <div className="tickets-row-meta">
                      <span>{CAT_FA[detail.category] || detail.category}</span>
                      <Badge tone={statusTone(detail.status)}>
                        {STATUS_FA[detail.status] || detail.status}
                      </Badge>
                    </div>
                  </div>
                </header>

                <div className="tickets-thread">
                  {(detail.messages || []).map((m) => (
                    <div
                      key={m.id}
                      className={`tickets-bubble${
                        m.sender_side === "platform" ? " platform" : " mine"
                      }`}
                    >
                      <div className="tickets-bubble-meta">
                        {m.sender_side === "platform" ? "پشتیبانی پلتفرم" : "شما"}
                        {m.created_at
                          ? ` · ${new Date(m.created_at).toLocaleString("fa-IR")}`
                          : ""}
                      </div>
                      <div className="tickets-bubble-body" dir="auto">
                        {m.body}
                      </div>
                      {m.attachment ? (
                        <button
                          type="button"
                          className="tickets-attachment"
                          onClick={() => void downloadAttachment(m.attachment!)}
                          disabled={downloading === m.attachment.url}
                        >
                          <IconPaperclip size={13} />
                          <span className="tickets-attachment-name" dir="auto">
                            {m.attachment.name}
                          </span>
                          <span className="tickets-attachment-size">
                            {formatBytes(m.attachment.size)}
                          </span>
                          <IconDownload size={13} />
                        </button>
                      ) : null}
                    </div>
                  ))}
                </div>

                <div className="tickets-composer">
                  <textarea
                    rows={3}
                    value={reply}
                    onChange={(e) => setReply(e.target.value)}
                    placeholder="پیام بعدی…"
                    disabled={busy || detail.status === "closed"}
                  />
                  <div className="tickets-composer-actions">
                    <AttachmentField
                      file={replyFile}
                      onChange={(f) => pickFile(f, setReplyFile)}
                      disabled={busy || detail.status === "closed"}
                      hint={false}
                      label="پیوست"
                    />
                    <Button
                      disabled={busy || !reply.trim() || detail.status === "closed"}
                      loading={busy}
                      onClick={sendReply}
                    >
                      ارسال
                    </Button>
                  </div>
                </div>
              </section>
            ) : (
              <aside className="tickets-detail-empty leads-desktop-only">
                <EmptyState
                  title="یک تیکت را انتخاب کنید"
                  text="از فهرست سمت راست جزئیات را ببینید."
                />
              </aside>
            )}
          </div>
        </div>
      )}

      <Modal
        open={composeOpen}
        title="تیکت جدید"
        onClose={() => {
          if (!busy) setComposeOpen(false);
        }}
        presentation="auto"
        panelClassName="ticket-compose-modal"
        footer={
          <>
            <Button
              variant="secondary"
              disabled={busy}
              onClick={() => setComposeOpen(false)}
            >
              انصراف
            </Button>
            <Button
              disabled={busy || !canCreate}
              loading={busy}
              onClick={createTicket}
            >
              ثبت تیکت
            </Button>
          </>
        }
      >
        <div className="ticket-form">
          <label className="ticket-form-field full">
            <span>موضوع</span>
            <input
              placeholder="مثلاً مشکل اتصال کانال"
              value={subject}
              onChange={(e) => setSubject(e.target.value)}
              disabled={busy}
              autoFocus
            />
          </label>
          <label className="ticket-form-field">
            <span>دسته</span>
            <SearchSelect
              value={category}
              onChange={setCategory}
              disabled={busy}
              ariaLabel="دسته"
            >
              {Object.entries(CAT_FA).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </SearchSelect>
          </label>
          <label className="ticket-form-field">
            <span>اولویت</span>
            <SearchSelect
              value={priority}
              onChange={setPriority}
              disabled={busy}
              ariaLabel="اولویت"
            >
              <option value="low">کم</option>
              <option value="normal">عادی</option>
              <option value="high">فوری</option>
            </SearchSelect>
          </label>
          <label className="ticket-form-field full">
            <span>شرح</span>
            <textarea
              rows={5}
              placeholder="شرح مشکل…"
              value={body}
              onChange={(e) => setBody(e.target.value)}
              disabled={busy}
              dir="auto"
            />
          </label>
          <div className="ticket-form-field full">
            <span>پیوست</span>
            <AttachmentField
              file={file}
              onChange={(f) => pickFile(f, setFile)}
              disabled={busy}
            />
          </div>
        </div>
      </Modal>
    </Shell>
  );
}
