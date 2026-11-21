"use client";

import Link from "next/link";
import { LeadSearchSelect } from "@/components/crm/LeadSearchSelect";
import { PersianDateField } from "@/components/ui/PersianDateField";
import { SearchSelect } from "@/components/ui/SearchSelect";
import { mediaUrl } from "@/lib/api";
import {
  initials,
  leadHref,
  memberLabel,
  tagLabel,
  type CrmSprint,
  type LeadChoice,
  type Member
} from "./shared";

type Props = {
  sprints: CrmSprint[];
  members: Member[];
  meId: string;
  tagOptions: string[];
  sprintFilter: string | null;
  setSprintFilter: (value: string) => void;
  dueFilter: string;
  setDueFilter: (value: string) => void;
  contactFilter: string;
  setContactFilter: (value: string) => void;
  selectedLead?: LeadChoice | null;
  setSelectedLead?: (lead: LeadChoice | null) => void;
  tagFilter: string;
  setTagFilter: (value: string) => void;
  priorityFilter: string;
  setPriorityFilter: (value: string) => void;
  assigneeFilter: string;
  setAssigneeFilter: (value: string) => void;
  onAddTask: () => void;
};

export function TaskFilters({
  sprints,
  members,
  meId,
  tagOptions,
  sprintFilter,
  setSprintFilter,
  dueFilter,
  setDueFilter,
  contactFilter,
  setContactFilter,
  selectedLead,
  setSelectedLead,
  tagFilter,
  setTagFilter,
  priorityFilter,
  setPriorityFilter,
  assigneeFilter,
  setAssigneeFilter,
  onAddTask
}: Props) {
  function memberMeta(value: string) {
    const target = value === "__me__" ? meId : value;
    const member = members.find((item) => item.user_id === target);
    if (!member) return undefined;
    return {
      avatar: mediaUrl(member.avatar_url) || undefined,
      initial: initials(memberLabel(member)),
      hint: member.phone
    };
  }

  return (
    <div className="task-board-filters">
      <button type="button" className="btn" aria-label="وظیفه جدید" onClick={onAddTask}>
        افزودن تسک جدید
      </button>
      <label>
        اسپرینت
        <SearchSelect
          value={sprintFilter || ""}
          onChange={setSprintFilter}
          placeholder="همه اسپرینت‌ها"
          ariaLabel="اسپرینت"
        >
          <option value="">همه اسپرینت‌ها</option>
          <option value="__none__">بدون اسپرینت</option>
          {sprints.map((sprint) => (
            <option key={sprint.id} value={sprint.id}>
              {sprint.title}
            </option>
          ))}
        </SearchSelect>
      </label>
      <PersianDateField value={dueFilter} onChange={setDueFilter} />
      <label>
        مخاطب مرتبط
        <LeadSearchSelect
          value={contactFilter}
          onChange={setContactFilter}
          onSelected={setSelectedLead}
          selected={selectedLead}
          mode="filter"
          placeholder="همه مخاطبین"
          ariaLabel="مخاطب مرتبط"
        />
      </label>
      <label>
        ارجاع به
        <SearchSelect
          value={assigneeFilter}
          onChange={setAssigneeFilter}
          placeholder="همه افراد"
          ariaLabel="ارجاع به"
          optionMeta={memberMeta}
        >
          <option value="">همه افراد</option>
          <option value="__me__">فقط من</option>
          <option value="__none__">بدون مسئول</option>
          {members
            .filter((member) => member.user_id !== meId)
            .map((member) => (
              <option key={member.user_id} value={member.user_id}>
                {memberLabel(member)}
              </option>
            ))}
        </SearchSelect>
      </label>
      <label>
        برچسب
        <SearchSelect
          value={tagFilter}
          onChange={setTagFilter}
          placeholder="همه برچسب‌ها"
          ariaLabel="برچسب"
        >
          <option value="">همه برچسب‌ها</option>
          {tagOptions.map((tag) => (
            <option key={tag} value={tag}>
              {tagLabel(tag)}
            </option>
          ))}
        </SearchSelect>
      </label>
      <label>
        اولویت
        <SearchSelect
          value={priorityFilter}
          onChange={setPriorityFilter}
          placeholder="همه اولویت‌ها"
          ariaLabel="اولویت"
        >
          <option value="">همه اولویت‌ها</option>
          <option value="1">بحرانی</option>
          <option value="2">بالا</option>
          <option value="3">متوسط</option>
          <option value="4">پایین</option>
        </SearchSelect>
      </label>
      {selectedLead ? (
        <Link className="btn secondary sm" href={leadHref(selectedLead.id)}>
          کارت مخاطب
        </Link>
      ) : null}
      {tagFilter ? (
        <button
          type="button"
          className="btn secondary sm"
          onClick={() => setTagFilter("")}
        >
          پاک برچسب ({tagLabel(tagFilter)})
        </button>
      ) : null}
    </div>
  );
}
