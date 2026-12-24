"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import Shell from "@/components/Shell";
import { Button } from "@/components/ui/Button";
import { PageLoading } from "@/components/ui/Spinner";
import { SearchSelect } from "@/components/ui/SearchSelect";
import { api, mediaUrl } from "@/lib/api";
import { useMutation } from "@/lib/useApi";
import { useToast } from "@/components/ui/Toast";

type Member = {
  id: string;
  user_id: string;
  phone: string;
  display_name: string;
  role: string;
  avatar_url?: string;
};
type Org = {
  id: string;
  name: string;
  plan: string;
  plan_label?: string;
  limits: Record<string, unknown>;
  license_active?: boolean;
  membership_active?: boolean;
  trial_active?: boolean;
  membership_days_remaining?: number;
};

const ROLE_LABEL: Record<string, string> = {
  owner: "مالک",
  admin: "مدیر",
  agent: "اپراتور",
  viewer: "بازدیدکننده"
};

function faNum(n: number) {
  return n.toLocaleString("fa-IR");
}

export default function TeamPage() {
  const [members, setMembers] = useState<Member[]>([]);
  const [org, setOrg] = useState<Org | null>(null);
  const [phone, setPhone] = useState("");
  const [role, setRole] = useState("agent");
  const [loading, setLoading] = useState(true);
  const { busy, run } = useMutation();
  const toast = useToast();

  async function load() {
    setLoading(true);
    try {
      const [memberRows, me] = await Promise.all([
        api<Member[]>("/orgs/members"),
        api<{ org: Org }>("/auth/me")
      ]);
      setMembers(memberRows);
      setOrg(me.org);
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function addMember() {
    if (!phone.trim()) {
      toast.push("شماره موبایل را وارد کنید", "err");
      return;
    }
    const ok = await run(
      () =>
        api("/orgs/members", {
          method: "POST",
          body: JSON.stringify({ phone: phone.trim(), role })
        }),
      { success: "عضو به تیم اضافه شد" }
    );
    if (ok) {
      setPhone("");
      await load();
    }
  }

  const seatsLimit = Number(org?.limits?.max_seats || 0);
  const membershipLabel = org?.membership_active
    ? `عضویت ماهانه فعال · ${faNum(Number(org.membership_days_remaining || 0))} روز باقی‌مانده`
    : org?.trial_active
      ? "دوره آزمایشی ۲۴ ساعته فعال"
      : "عضویت ماهانه غیرفعال";
  const licenseLabel = org?.license_active
    ? "مجوز مادام‌العمر نرم‌افزار فعال"
    : "مجوز مادام‌العمر نرم‌افزار غیرفعال";

  return (
    <Shell title="اعضای تیم" sub="مدیریت اعضا، نقش‌ها و دسترسی‌ها">
      {loading ? (
        <PageLoading />
      ) : (
        <div className="team-page">
          <header className="team-head">
            <div className="team-head-copy">
              <h2>{org?.name || "سازمان"}</h2>
              <p>
                {membershipLabel}
                {" · "}
                {licenseLabel}
                {seatsLimit > 0 ? ` · حداکثر ${faNum(seatsLimit)} عضو` : ""}
                {` · ${faNum(members.length)} عضو فعلی`}
              </p>
            </div>
            <Link className="btn secondary sm" href="/billing">
              مدیریت مجوز و عضویت
            </Link>
          </header>

          <form
            className="team-invite"
            aria-label="افزودن عضو"
            onSubmit={(e) => {
              e.preventDefault();
              void addMember();
            }}
          >
            <div className="team-invite-row">
              <input
                type="tel"
                inputMode="tel"
                autoComplete="tel"
                value={phone}
                onChange={(e) => setPhone(e.target.value)}
                placeholder="شماره موبایل عضو جدید"
                aria-label="شماره موبایل عضو جدید"
              />
              <SearchSelect value={role} onChange={setRole} ariaLabel="نقش عضو جدید">
                <option value="agent">اپراتور</option>
                <option value="admin">مدیر</option>
                <option value="viewer">بازدیدکننده</option>
              </SearchSelect>
              <Button type="submit" loading={busy}>
                افزودن به تیم
              </Button>
            </div>
          </form>

          <div className="team-list" role="table" aria-label="اعضای تیم">
            <div className="team-row team-row-head" role="row">
              <span role="columnheader">نام</span>
              <span role="columnheader">موبایل</span>
              <span role="columnheader">نقش</span>
            </div>
            {members.length === 0 ? (
              <div className="team-empty">هنوز عضوی به این تیم اضافه نشده است.</div>
            ) : (
              members.map((m) => (
                <div className="team-row" role="row" key={m.id}>
                  <span className="team-name" role="cell">
                    <span className="team-avatar" aria-hidden>
                      {m.avatar_url ? (
                        <img src={mediaUrl(m.avatar_url)} alt="" />
                      ) : (
                        (m.display_name || "؟").trim().slice(0, 1)
                      )}
                    </span>
                    <span className="team-name-text">{m.display_name || "بدون نام"}</span>
                  </span>
                  <span className="team-phone" role="cell" dir="ltr">
                    {m.phone}
                  </span>
                  <span className="team-role" role="cell">
                    <span className={`team-role-chip${m.role === "owner" ? " owner" : ""}`}>
                      {ROLE_LABEL[m.role] || m.role}
                    </span>
                  </span>
                </div>
              ))
            )}
          </div>
        </div>
      )}
    </Shell>
  );
}
