"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Shell from "@/components/Shell";
import { Button } from "@/components/ui/Button";
import { Badge, Card, EmptyState } from "@/components/ui/Card";
import { Modal } from "@/components/ui/Modal";
import { ActionSheet } from "@/components/ui/ActionSheet";
import { PageLoading } from "@/components/ui/Spinner";
import { SearchSelect } from "@/components/ui/SearchSelect";
import { api, mediaUrl } from "@/lib/api";
import { useMutation } from "@/lib/useApi";
import { useToast } from "@/components/ui/Toast";
import { LeadModal } from "@/components/crm/LeadModal";
import { LeadFormFields } from "@/components/crm/LeadFormFields";
import { emptyForm, formToPayload, validateLeadForm, saveLeadAvatar, type EditForm, type LeadAvatarChange } from "@/components/crm/lead-form";
import { TaskDetailModal } from "@/components/crm/TaskDetailModal";
import { ChannelBadge } from "@/components/channels/brand";
import {
  STAGES,
  STAGE_DOT,
  CHANNEL_LABELS,
  LEAD_SOURCE_LABELS,
  LeadAvatar,
  leadPhone,
  leadContactId,
  leadDisplayName,
  LtrText,
  tasksBoardHref,
  tasksByTagHref,
  tagLabel,
  type CrmTask,
  type Lead,
  type Member,
  memberLabel,
  initials
} from "@/components/crm/shared";

export default function LeadsPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [leads, setLeads] = useState<Lead[]>([]);
  const [members, setMembers] = useState<Member[]>([]);
  const [loading, setLoading] = useState(true);
  const [nameFilter, setNameFilter] = useState("");
  const [identityFilter, setIdentityFilter] = useState("");
  const [typeFilter, setTypeFilter] = useState("");
  const [stageFilter, setStageFilter] = useState("");
  const [assigneeFilter, setAssigneeFilter] = useState("");
  const [channelFilter, setChannelFilter] = useState("");
  const [formOpen, setFormOpen] = useState(false);
  const [editingLead, setEditingLead] = useState<Lead | null>(null);
  const [editForm, setEditForm] = useState<EditForm | null>(null);
  const [avatarChange, setAvatarChange] = useState<LeadAvatarChange>({
    file: null,
    remove: false
  });
  const [deleteTarget, setDeleteTarget] = useState<Lead | null>(null);
  const [deleteConfirmName, setDeleteConfirmName] = useState("");
  const [detailLead, setDetailLead] = useState<Lead | null>(null);
  const [detailTask, setDetailTask] = useState<CrmTask | null>(null);
  const [openTaskComposer, setOpenTaskComposer] = useState(false);
  const [menuLead, setMenuLead] = useState<Lead | null>(null);
  const [menuAnchor, setMenuAnchor] = useState<HTMLElement | null>(null);
  const [tagsPop, setTagsPop] = useState<Lead | null>(null);
  const tagsPopCloseTimer = useRef<number | null>(null);
  const { busy, run } = useMutation();
  const toast = useToast();

  function clearTagsPopTimer() {
    if (tagsPopCloseTimer.current != null) {
      window.clearTimeout(tagsPopCloseTimer.current);
      tagsPopCloseTimer.current = null;
    }
  }

  function openTagsPop(lead: Lead) {
    clearTagsPopTimer();
    setMenuLead(null);
    setMenuAnchor(null);
    setTagsPop(lead);
  }

  function closeRowMenu() {
    setMenuLead(null);
    setMenuAnchor(null);
  }

  function openRowMenu(lead: Lead, anchor?: HTMLElement) {
    setTagsPop(null);
    if (menuLead?.id === lead.id) {
      setMenuLead(null);
      setMenuAnchor(null);
      return;
    }
    setMenuAnchor(anchor ?? null);
    setMenuLead(lead);
  }

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [l, m] = await Promise.all([
        api<Lead[]>("/leads"),
        api<Member[]>("/orgs/members")
      ]);
      setLeads(l);
      setMembers(m);
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    return () => clearTagsPopTimer();
  }, []);

  useEffect(() => {
    const id = searchParams.get("lead");
    if (!id || leads.length === 0) return;
    const found = leads.find((l) => l.id === id);
    if (found) {
      setDetailLead(found);
      setOpenTaskComposer(false);
    }
  }, [searchParams, leads]);

  const channelOptions = useMemo(() => {
    const set = new Set<string>();
    for (const l of leads) {
      if (l.source_channel) set.add(l.source_channel);
    }
    return Array.from(set).sort();
  }, [leads]);

  function memberMeta(value: string) {
    const m = members.find((item) => item.user_id === value);
    if (!m) return undefined;
    return {
      avatar: mediaUrl(m.avatar_url) || undefined,
      initial: initials(memberLabel(m)),
      hint: m.phone
    };
  }

  const hasActiveFilters = !!(
    nameFilter.trim() ||
    typeFilter ||
    stageFilter ||
    assigneeFilter ||
    channelFilter ||
    identityFilter.trim()
  );

  const filtered = useMemo(() => {
    return leads.filter((l) => {
      if (typeFilter === "group" && l.chat_type !== "group") return false;
      if (typeFilter === "bot" && l.chat_type !== "bot") return false;
      if (typeFilter === "pv" && (l.chat_type === "group" || l.chat_type === "bot"))
        return false;
      if (stageFilter && l.stage !== stageFilter) return false;
      if (assigneeFilter === "__none__" && l.assignee_id) return false;
      if (
        assigneeFilter &&
        assigneeFilter !== "__none__" &&
        l.assignee_id !== assigneeFilter
      ) {
        return false;
      }
      if (channelFilter === "__none__" && l.source_channel) return false;
      if (
        channelFilter &&
        channelFilter !== "__none__" &&
        l.source_channel !== channelFilter
      ) {
        return false;
      }
      const idNeedle = identityFilter.trim().toLowerCase().replace(/[\s\-()]/g, "");
      if (idNeedle) {
        const idHay = [l.phone, l.external_chat_id, l.group_id]
          .filter(Boolean)
          .join(" ")
          .toLowerCase()
          .replace(/[\s\-()]/g, "");
        if (!idHay.includes(idNeedle)) return false;
      }
      const nameNeedle = nameFilter.trim().toLowerCase();
      if (nameNeedle && !l.name.toLowerCase().includes(nameNeedle)) return false;
      return true;
    });
  }, [leads, nameFilter, typeFilter, stageFilter, assigneeFilter, channelFilter, identityFilter]);

  function clearFilters() {
    setNameFilter("");
    setTypeFilter("");
    setStageFilter("");
    setAssigneeFilter("");
    setChannelFilter("");
    setIdentityFilter("");
  }

  function openCreate() {
    setEditingLead(null);
    setEditForm(emptyForm());
    setAvatarChange({ file: null, remove: false });
    setFormOpen(true);
  }

  function openContact(l: Lead, withTask = true) {
    setDetailLead(l);
    setOpenTaskComposer(withTask);
  }

  function closeDetail() {
    setDetailLead(null);
    setOpenTaskComposer(false);
    if (searchParams.get("lead")) router.replace("/leads");
  }

  function closeForm() {
    setFormOpen(false);
    setEditingLead(null);
    setEditForm(null);
    setAvatarChange({ file: null, remove: false });
  }

  async function saveForm() {
    if (!editForm) return;
    const problem = validateLeadForm(editForm);
    if (problem) {
      toast.push(problem, "err");
      return;
    }
    const payload = formToPayload(editForm);
    const saved = editingLead
      ? await run(
          () =>
            api<Lead>(`/leads/${editingLead.id}`, {
              method: "PATCH",
              body: JSON.stringify(payload)
            }),
          { success: "لید ویرایش شد" }
        )
      : await run(
          () =>
            api<Lead>("/leads", {
              method: "POST",
              body: JSON.stringify(payload)
            }),
          { success: "لید افزوده شد" }
        );
    if (saved) {
      if (avatarChange.file || avatarChange.remove) {
        try {
          await saveLeadAvatar(saved.id, avatarChange);
        } catch (e) {
          toast.push(
            e instanceof Error ? e.message : "ذخیره تصویر مخاطب ناموفق بود",
            "err"
          );
        }
      }
      closeForm();
      await load();
    }
  }

  useEffect(() => {
    setDetailLead((prev) => {
      if (!prev) return prev;
      return leads.find((x) => x.id === prev.id) || null;
    });
  }, [leads]);

  async function assign(leadId: string, assigneeId: string) {
    await run(
      () =>
        api(`/leads/${leadId}/assign?assignee_id=${encodeURIComponent(assigneeId)}`, {
          method: "POST"
        }),
      { success: "ارجاع ذخیره شد" }
    );
    await load();
  }

  async function setStage(leadId: string, stage: string) {
    await run(
      () =>
        api(`/leads/${leadId}`, {
          method: "PATCH",
          body: JSON.stringify({ stage })
        }),
      { success: "مرحله به‌روز شد" }
    );
    await load();
  }

  async function setBotPaused(leadId: string, paused: boolean) {
    await run(
      () =>
        api(`/leads/${leadId}`, {
          method: "PATCH",
          body: JSON.stringify({ bot_paused: paused })
        }),
      { success: paused ? "ربات متوقف شد" : "ربات دوباره فعال شد" }
    );
    await load();
  }

  function openDeleteConfirm(l: Lead) {
    setDeleteTarget(l);
    setDeleteConfirmName("");
  }

  function closeDeleteConfirm() {
    setDeleteTarget(null);
    setDeleteConfirmName("");
  }

  const deleteNameMatches =
    !!deleteTarget && deleteConfirmName.trim() === deleteTarget.name.trim();

  async function confirmDeleteLead() {
    if (!deleteTarget || !deleteNameMatches) return;
    const l = deleteTarget;
    const ok = await run(
      () => api(`/leads/${l.id}`, { method: "DELETE" }),
      { success: "لید حذف شد" }
    );
    if (ok) {
      closeDeleteConfirm();
      if (editingLead?.id === l.id) closeForm();
      await load();
    }
  }
  async function clearAllLeads() {
    if (leads.length === 0) return;
    if (
      !window.confirm(
        `همه ${leads.length} لید این کسب‌وکار پاک شوند؟ این عمل پیام‌ها و لینک‌های مرتبط را هم حذف می‌کند و برگشت‌پذیر نیست.`
      )
    ) {
      return;
    }
    const typed = window.prompt('برای تأیید، کلمه «پاک» را بنویسید:');
    if (typed !== "پاک") {
      toast.push("لغو شد", "err");
      return;
    }
    const ok = await run(
      () => api<{ ok: boolean; deleted: number }>("/leads/clear-all", { method: "DELETE" }),
      { success: "همه لیدها پاک شدند" }
    );
    if (ok) {
      closeForm();
      await load();
    }
  }

 

  const isEditing = !!editingLead;
  return (
    <Shell
      title="مخاطبین"
      sub="فهرست مخاطبین — روی نام کلیک کنید تا جزئیات باز شود و برایش وظیفه بسازید"
      search={nameFilter}
      onSearch={setNameFilter}
    >
      {loading ? (
        <PageLoading variant="list" />
      ) : (
        <>
          <Card
            title={`فهرست (${filtered.length}${filtered.length !== leads.length ? ` از ${leads.length}` : ""})`}
            help={{
              title: "فهرست لیدها",
              body: "همه سرنخ‌های مشترک تیم. روی نام کلیک کنید تا جزئیات باز شود.",
              tips: [
                "فیلترها بالای جدول هستند ",
                "پاک‌سازی همه فقط برای مدیر/مالک است و برگشت‌پذیر نیست."
              ]
            }}
            actions={
              <div className="row-actions">
                <Button size="sm" onClick={openCreate}>
                  افزودن لید
                </Button>
               
                <Button
                  variant="danger"
                  size="sm"
                  loading={busy}
                  disabled={leads.length === 0}
                  onClick={clearAllLeads}
                >
                  پاک‌سازی همه
                </Button>
              </div>
            }
          >
            {leads.length === 0 ? (
              <EmptyState
                title="هنوز لیدی نیست"
                text="از صفحه کانال‌ها واتساپ یا دیوار یا بله را وصل کنید، یا با دکمه «افزودن لید» یک مخاطب بسازید."
              />
            ) : (
              <>
                <div className="leads-toolbar">
                  <label className="leads-toolbar-field">
                    <span>نوع</span>
                    <SearchSelect
                      value={typeFilter}
                      onChange={setTypeFilter}
                      placeholder="همه"
                      ariaLabel="فیلتر نوع"
                    >
                      <option value="">همه</option>
                      <option value="pv">مخاطب</option>
                      <option value="group">گروه</option>
                      <option value="bot">ربات</option>
                    </SearchSelect>
                  </label>
                  <label className="leads-toolbar-field">
                    <span>کانال</span>
                    <SearchSelect
                      value={channelFilter}
                      onChange={setChannelFilter}
                      placeholder="همه"
                      ariaLabel="فیلتر کانال"
                    >
                      <option value="">همه</option>
                      <option value="__none__">بدون کانال</option>
                      {channelOptions.map((ch) => (
                        <option key={ch} value={ch}>
                          {CHANNEL_LABELS[ch] || LEAD_SOURCE_LABELS[ch] || ch}
                        </option>
                      ))}
                    </SearchSelect>
                  </label>
                  <label className="leads-toolbar-field">
                    <span>مرحله</span>
                    <SearchSelect
                      value={stageFilter}
                      onChange={setStageFilter}
                      placeholder="همه"
                      ariaLabel="فیلتر مرحله"
                    >
                      <option value="">همه</option>
                      {STAGES.map((s) => (
                        <option key={s} value={s}>
                          {s}
                        </option>
                      ))}
                    </SearchSelect>
                  </label>
                  <label className="leads-toolbar-field">
                    <span>ارجاع</span>
                    <SearchSelect
                      value={assigneeFilter}
                      onChange={setAssigneeFilter}
                      placeholder="همه"
                      ariaLabel="فیلتر ارجاع"
                      optionMeta={memberMeta}
                    >
                      <option value="">همه</option>
                      <option value="__none__">بدون ارجاع</option>
                      {members.map((m) => (
                        <option key={m.user_id} value={m.user_id}>
                          {memberLabel(m)}
                        </option>
                      ))}
                    </SearchSelect>
                  </label>
                  <label className="leads-toolbar-field leads-toolbar-grow">
                    <span>تلفن / شناسه</span>
                    <input
                      className="ltr-text"
                      dir="ltr"
                      type="text"
                      value={identityFilter}
                      onChange={(e) => setIdentityFilter(e.target.value)}
                      placeholder="جستجوی شماره یا شناسه مخاطب…"
                      aria-label="فیلتر تلفن یا شناسه مخاطب"
                    />
                  </label>
                  {hasActiveFilters ? (
                    <Button variant="secondary" size="sm" onClick={clearFilters}>
                      پاک فیلتر
                    </Button>
                  ) : null}
                </div>

                <div className="leads-desktop-only" style={{ overflow: "auto" }}>
                  <table className="leads-table leads-table-compact">
                    <thead>
                      <tr>
                        <th>نام</th>
                        <th>نوع</th>
                        <th>تلفن</th>
                        <th>شناسه مخاطب</th>
                        <th>کانال</th>
                        <th>مرحله</th>
                        <th>ارجاع</th>
                        <th aria-label="عملیات" />
                      </tr>
                    </thead>
                    <tbody>
                      {filtered.length === 0 ? (
                        <tr>
                          <td colSpan={8} style={{ textAlign: "center", padding: "28px 12px" }}>
                            <span style={{ color: "var(--muted)", fontWeight: 600 }}>
                              نتیجه‌ای با این فیلتر نیست — فیلترها را تغییر دهید.
                            </span>
                          </td>
                        </tr>
                      ) : (
                        filtered.map((l) => {
                          const tags = l.tags || [];
                          const visibleTags = tags.slice(0, 2);
                          const extraTags = tags.length - visibleTags.length;
                          return (
                            <tr key={l.id}>
                              <td>
                                <div className="lead-name-cell">
                                  <LeadAvatar lead={l} />
                                  <div className="lead-name-cell-body">
                                    <button
                                      type="button"
                                      className="lead-name-link"
                                      onClick={() => openContact(l)}
                                    >
                                      <strong>{leadDisplayName(l)}</strong>
                                    </button>
                                    <div className="lead-row-meta">
                                  {l.bot_paused ? (
                                    <button
                                      type="button"
                                      className="lead-bot-paused-chip"
                                      title="کلیک برای شروع دوباره ربات"
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        void setBotPaused(l.id, false);
                                      }}
                                    >
                                      ربات متوقف
                                    </button>
                                  ) : null}
                                  {visibleTags.map((t) => (
                                    <Link
                                      key={t}
                                      className="lead-tag-link"
                                      href={tasksByTagHref(t)}
                                      title={`وظایف با برچسب ${tagLabel(t)}`}
                                      onClick={(e) => e.stopPropagation()}
                                    >
                                      <Badge tone="accent">{tagLabel(t)}</Badge>
                                    </Link>
                                  ))}
                                  {extraTags > 0 ? (
                                    <button
                                      type="button"
                                      className="lead-tag-more"
                                      aria-label="برچسب‌های بیشتر"
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        openTagsPop(l);
                                      }}
                                    >
                                      +{extraTags}
                                    </button>
                                  ) : null}
                                  {(l.lead_score || 0) > 0 ? (
                                    <span className="lead-score-pill">
                                      {Math.round(l.lead_score || 0)}
                                    </span>
                                  ) : null}
                                    </div>
                                  </div>
                                </div>
                              </td>
                              <td>
                                {l.chat_type === "group" ? (
                                  <Badge tone="accent">گروه</Badge>
                                ) : l.chat_type === "bot" ? (
                                  <Badge tone="accent">ربات</Badge>
                                ) : (
                                  <span className="muted-cell">مخاطب</span>
                                )}
                              </td>
                              <td>
                                <LtrText>{leadPhone(l) || "—"}</LtrText>
                              </td>
                              <td>
                                <LtrText className="muted-cell">
                                  {l.chat_type === "group"
                                    ? l.group_id || "—"
                                    : leadContactId(l) || "—"}
                                </LtrText>
                              </td>
                              <td>
                                {l.source_channel ? (
                                  CHANNEL_LABELS[l.source_channel] ? (
                                    <ChannelBadge channel={l.source_channel} />
                                  ) : (
                                    <span className="muted-cell">
                                      {LEAD_SOURCE_LABELS[l.source_channel] || l.source_channel}
                                    </span>
                                  )
                                ) : (
                                  <span className="muted-cell">—</span>
                                )}
                              </td>
                              <td>
                                <div className="row-actions">
                                  <span className={`stage-dot ${STAGE_DOT[l.stage] || "new"}`} />
                                  <SearchSelect
                                    value={l.stage}
                                    onChange={(value) => setStage(l.id, value)}
                                    size="sm"
                                    ariaLabel="مرحله"
                                  >
                                    {STAGES.map((s) => (
                                      <option key={s} value={s}>
                                        {s}
                                      </option>
                                    ))}
                                  </SearchSelect>
                                </div>
                              </td>
                              <td>
                                <SearchSelect
                                  value={l.assignee_id || ""}
                                  onChange={(value) => assign(l.id, value)}
                                  placeholder="بدون ارجاع"
                                  ariaLabel="ارجاع"
                                  optionMeta={memberMeta}
                                  size="sm"
                                >
                                  <option value="">بدون ارجاع</option>
                                  {members.map((m) => (
                                    <option key={m.user_id} value={m.user_id}>
                                      {memberLabel(m)}
                                    </option>
                                  ))}
                                </SearchSelect>
                              </td>
                              <td className="leads-actions-cell">
                                <Button
                                  variant="secondary"
                                  size="sm"
                                  aria-haspopup="menu"
                                  aria-label={`عملیات ${leadDisplayName(l)}`}
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    openRowMenu(l, e.currentTarget);
                                  }}
                                >
                                  ⋯
                                </Button>
                              </td>
                            </tr>
                          );
                        })
                      )}
                    </tbody>
                  </table>
                </div>

                <div className="leads-mobile-only">
                  {filtered.length === 0 ? (
                    <EmptyState
                      title="نتیجه‌ای نیست"
                      text="فیلترها را تغییر دهید یا مخاطب جدید اضافه کنید."
                    />
                  ) : (
                    <div className="leads-card-list contacts-list">
                      {filtered.map((l) => {
                        const tags = l.tags || [];
                        const assignee = members.find((m) => m.user_id === l.assignee_id);
                        const phone = leadPhone(l);
                        return (
                          <article
                            key={l.id}
                            className="leads-card contacts-row"
                            onClick={() => openContact(l)}
                          >
                            <div className="leads-card-top">
                              <div className="contacts-row-main">
                                <div className="contacts-row-identity">
                                  <LeadAvatar lead={l} />
                                  <button
                                    type="button"
                                    className="lead-name-link"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      openContact(l);
                                    }}
                                  >
                                    <h3 className="leads-card-name">{leadDisplayName(l)}</h3>
                                  </button>
                                </div>
                                <div className="leads-card-meta">
                                  {l.source_channel ? (
                                    CHANNEL_LABELS[l.source_channel] ? (
                                      <ChannelBadge channel={l.source_channel} />
                                    ) : (
                                      <span>{LEAD_SOURCE_LABELS[l.source_channel] || l.source_channel}</span>
                                    )
                                  ) : null}
                                  <span className={`stage-dot ${STAGE_DOT[l.stage] || "new"}`} />
                                  <span>{l.stage}</span>
                                  {phone ? <LtrText>{phone}</LtrText> : null}
                                  {assignee ? (
                                    <span>{memberLabel(assignee)}</span>
                                  ) : (
                                    <span>بدون ارجاع</span>
                                  )}
                                  {l.bot_paused ? <Badge tone="danger">ربات متوقف</Badge> : null}
                                  {tags.slice(0, 2).map((t) => (
                                    <Link
                                      key={t}
                                      href={tasksByTagHref(t)}
                                      onClick={(e) => e.stopPropagation()}
                                    >
                                      <Badge tone="accent">{tagLabel(t)}</Badge>
                                    </Link>
                                  ))}
                                  {tags.length > 2 ? (
                                    <button
                                      type="button"
                                      className="lead-tag-more"
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        openTagsPop(l);
                                      }}
                                    >
                                      +{tags.length - 2}
                                    </button>
                                  ) : null}
                                </div>
                              </div>
                              <Button
                                variant="secondary"
                                size="sm"
                                aria-label="عملیات"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  openRowMenu(l, e.currentTarget);
                                }}
                              >
                                ⋯
                              </Button>
                            </div>
                          </article>
                        );
                      })}
                    </div>
                  )}
                </div>
              </>
            )}
          </Card>

          <ActionSheet
            open={!!menuLead}
            title={menuLead ? leadDisplayName(menuLead) : undefined}
            anchor={menuAnchor}
            onClose={closeRowMenu}
            items={
              menuLead
                ? [
                    {
                      id: "detail",
                      label: "جزئیات",
                      onSelect: () => openContact(menuLead, false)
                    },
                    {
                      id: "task",
                      label: "وظیفه جدید",
                      onSelect: () => openContact(menuLead, true)
                    },
                    {
                      id: "board",
                      label: "برد وظایف",
                      href: tasksBoardHref(menuLead.id)
                    },
                    {
                      id: "bot",
                      label: menuLead.bot_paused ? "شروع ربات" : "توقف ربات",
                      disabled: busy,
                      onSelect: () => void setBotPaused(menuLead.id, !menuLead.bot_paused)
                    },
                    {
                      id: "delete",
                      label: "حذف",
                      tone: "danger",
                      onSelect: () => openDeleteConfirm(menuLead)
                    }
                  ]
                : []
            }
          />

          <ActionSheet
            open={!!tagsPop}
            title="برچسب‌ها"
            onClose={() => setTagsPop(null)}
            items={
              tagsPop
                ? (tagsPop.tags || []).map((t) => ({
                    id: t,
                    label: tagLabel(t),
                    href: tasksByTagHref(t)
                  }))
                : []
            }
          />

          <Modal
            open={formOpen && !!editForm}
            title={isEditing ? `ویرایش: ${editingLead?.name}` : "افزودن لید"}
            onClose={closeForm}
            presentation="auto"
            footer={
              <>
                <Button loading={busy} onClick={saveForm}>
                  {isEditing ? "ذخیره" : "افزودن"}
                </Button>
                <Button variant="secondary" onClick={closeForm}>
                  انصراف
                </Button>
                {isEditing && editingLead ? (
                  <Button variant="danger" onClick={() => openDeleteConfirm(editingLead)}>
                    حذف لید
                  </Button>
                ) : null}
              </>
            }
          >
            {editForm ? (
              <div className="form-grid">
                <LeadFormFields
                  form={editForm}
                  onChange={setEditForm}
                  members={members}
                  showChannelIds={isEditing}
                  avatarUrl={editingLead?.avatar_url}
                  avatarChange={avatarChange}
                  onAvatarChange={setAvatarChange}
                />
              </div>
            ) : null}
          </Modal>

          <Modal
            open={!!deleteTarget}
            title="تأیید حذف لید"
            onClose={closeDeleteConfirm}
            presentation="auto"
            footer={
              <>
                <Button
                  variant="danger"
                  loading={busy}
                  disabled={!deleteNameMatches}
                  onClick={confirmDeleteLead}
                >
                  حذف قطعی
                </Button>
                <Button variant="secondary" onClick={closeDeleteConfirm}>
                  انصراف
                </Button>
              </>
            }
          >
            {deleteTarget ? (
              <div className="delete-confirm-body">
                <p className="delete-confirm-text">
                  حذف «<strong>{deleteTarget.name}</strong>» برگشت‌پذیر نیست. پیام‌ها و
                  اتصال‌های کانال پاک می‌شوند و ارجاع وظایف و صف ارسال از این مخاطب
                  برداشته می‌شود.
                </p>
                <label>
                  برای تأیید، نام مخاطب را دقیقاً بنویسید
                  <input
                    value={deleteConfirmName}
                    onChange={(e) => setDeleteConfirmName(e.target.value)}
                    placeholder={deleteTarget.name}
                    autoFocus
                  />
                </label>
              </div>
            ) : null}
          </Modal>
          <LeadModal
            open={!!detailLead}
            lead={detailLead}
            members={members}
            startWithTaskComposer={openTaskComposer}
            onClose={closeDetail}
            onChanged={load}
            onTaskOpen={(task) => {
              closeDetail();
              setDetailTask(task);
            }}
          />
          <TaskDetailModal
            open={!!detailTask}
            task={detailTask}
            members={members}
            leads={leads}
            onClose={() => setDetailTask(null)}
            onChanged={load}
          />
        </>      )}
    </Shell>
  );
}
