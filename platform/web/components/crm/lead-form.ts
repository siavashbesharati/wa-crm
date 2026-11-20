import { STAGES, type Lead } from "./shared";

export type EditForm = {
  first_name: string;
  last_name: string;
  phone: string;
  email: string;
  contact_id: string;
  group_id: string;
  chat_type: string;
  lead_type: string;
  property_type: string;
  source_channel: string;
  city: string;
  region: string;
  address: string;
  budget: string;
  stage: string;
  notes: string;
  tags: string;
  bot_paused: boolean;
  assignee_id: string;
};

export type BoardOrderUpdate = {
  id: string;
  stage: string;
  board_order: number;
};

export function emptyForm(): EditForm {
  return {
    first_name: "",
    last_name: "",
    phone: "",
    email: "",
    contact_id: "",
    group_id: "",
    chat_type: "pv",
    lead_type: "",
    property_type: "",
    source_channel: "manual",
    city: "",
    region: "",
    address: "",
    budget: "",
    stage: STAGES[0],
    notes: "",
    tags: "",
    bot_paused: false,
    assignee_id: ""
  };
}

export function toEditForm(l: Lead): EditForm {
  const phone = (l.phone || "").trim();
  const phoneLooksLikeId =
    phone.includes("@lid") || phone.includes("@c.us") || phone.includes("@s.whatsapp.net");
  // Channel leads only carry a display name; split it once so the standard
  // first/last fields are populated when someone edits them.
  const rawName = (l.name || "").trim();
  let first = (l.first_name || "").trim();
  let last = (l.last_name || "").trim();
  if (!first && !last && rawName) {
    const parts = rawName.split(/\s+/);
    first = parts[0] || "";
    last = parts.slice(1).join(" ");
  }
  return {
    first_name: first,
    last_name: last,
    phone: phoneLooksLikeId ? "" : phone,
    email: l.email || "",
    contact_id: (l.wa_lid || l.external_chat_id || (phoneLooksLikeId ? phone : "") || "").trim(),
    group_id: l.group_id || "",
    chat_type:
      l.chat_type === "group" ? "group" : l.chat_type === "bot" ? "bot" : "pv",
    lead_type: l.lead_type || "",
    property_type: l.property_type || "",
    source_channel: l.source_channel || "",
    city: l.city || "",
    region: l.region || "",
    address: l.address || "",
    budget: l.budget != null ? String(l.budget) : "",
    stage: l.stage || STAGES[0],
    notes: l.notes || "",
    tags: (l.tags || []).join(", "),
    bot_paused: !!l.bot_paused,
    assignee_id: l.assignee_id || ""
  };
}

/** Shared POST/PATCH payload for both the quick modal and the detail editor. */
export function formToPayload(form: EditForm) {
  const isGroup = form.chat_type === "group";
  const contactId = form.contact_id.trim();
  const tags = form.tags
    .split(/[,،]/)
    .map((t) => t.trim())
    .filter(Boolean);
  const budgetDigits = form.budget.replace(/[^\d]/g, "");
  return {
    name: `${form.first_name} ${form.last_name}`.replace(/\s+/g, " ").trim(),
    first_name: form.first_name.trim(),
    last_name: form.last_name.trim(),
    phone: isGroup ? "" : form.phone.trim(),
    email: form.email.trim(),
    lead_type: form.lead_type,
    property_type: form.property_type,
    source_channel: form.source_channel,
    city: form.city.trim(),
    region: form.region.trim(),
    address: form.address.trim(),
    budget: budgetDigits ? Number(budgetDigits) : null,
    group_id: isGroup ? form.group_id.trim() : "",
    chat_type: form.chat_type,
    stage: form.stage,
    notes: form.notes,
    tags,
    assignee_id: form.assignee_id || null,
    bot_paused: form.bot_paused,
    wa_lid: isGroup ? "" : contactId,
    external_chat_id: isGroup ? null : contactId || null
  };
}

export function validateLeadForm(form: EditForm): string | null {
  const hasName = !!(form.first_name.trim() || form.last_name.trim());
  const hasContact =
    form.chat_type === "group"
      ? !!form.group_id.trim()
      : !!form.phone.trim() || !!form.email.trim();
  if (!hasName && !hasContact) {
    return "حداقل نام، موبایل یا ایمیل را وارد کنید";
  }
  if (form.email.trim() && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(form.email.trim())) {
    return "ایمیل معتبر نیست";
  }
  return null;
}

export function sortLeadsForBoard(leads: Lead[]): Lead[] {
  const stageRank = new Map<string, number>(
    STAGES.map((s, i): [string, number] => [s, i])
  );
  return [...leads].sort((a, b) => {
    const sa = stageRank.get(a.stage) ?? STAGES.length;
    const sb = stageRank.get(b.stage) ?? STAGES.length;
    if (sa !== sb) return sa - sb;
    const oa = a.board_order ?? 0;
    const ob = b.board_order ?? 0;
    if (oa !== ob) return oa - ob;
    return a.name.localeCompare(b.name, "fa");
  });
}

export function leadsInStage(leads: Lead[], stage: string): Lead[] {
  return sortLeadsForBoard(leads).filter((l) => l.stage === stage);
}

export function buildBoardReorder(
  leads: Lead[],
  dragId: string,
  targetStage: string,
  targetId: string | null,
  insertBefore: boolean
): { next: Lead[]; updates: BoardOrderUpdate[] } {
  const dragged = leads.find((l) => l.id === dragId);
  if (!dragged) return { next: leads, updates: [] };

  const sourceStage = dragged.stage;
  let columnItems = leadsInStage(leads, targetStage).filter((l) => l.id !== dragId);

  let insertIndex = columnItems.length;
  if (targetId) {
    const targetIndex = columnItems.findIndex((l) => l.id === targetId);
    if (targetIndex >= 0) {
      insertIndex = insertBefore ? targetIndex : targetIndex + 1;
    }
  }

  const movedLead: Lead = { ...dragged, stage: targetStage };
  columnItems.splice(insertIndex, 0, movedLead);

  const updates: BoardOrderUpdate[] = columnItems.map((l, i) => ({
    id: l.id,
    stage: targetStage,
    board_order: i
  }));

  if (sourceStage !== targetStage) {
    const sourceItems = leadsInStage(leads, sourceStage).filter((l) => l.id !== dragId);
    for (let i = 0; i < sourceItems.length; i += 1) {
      updates.push({
        id: sourceItems[i].id,
        stage: sourceStage,
        board_order: i
      });
    }
  }

  const updateMap = new Map(updates.map((u) => [u.id, u]));
  const next = leads.map((l) => {
    const u = updateMap.get(l.id);
    return u ? { ...l, stage: u.stage, board_order: u.board_order } : l;
  });
  return { next, updates };
}
