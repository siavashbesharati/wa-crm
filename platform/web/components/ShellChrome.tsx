"use client";

import Link from "next/link";
import Image from "next/image";
import { usePathname, useRouter } from "next/navigation";
import {
  clearSession,
  getSession,
  logoutOrg,
  ORG_KEY,
  isNetworkErrorMessage,
  mediaUrl,
  resolveApiBaseUrl
} from "@/lib/api";
import { getCachedOrgMe, loadOrgMe } from "@/lib/me-cache";
import { IS_DESKTOP } from "@/lib/build-target";
import { useEffect, useState, type ReactNode } from "react";
import { PageLoading } from "@/components/ui/Spinner";
import { BottomNav } from "@/components/ui/BottomNav";
import { LiveClock } from "@/components/ui/LiveClock";
import { ReminderBell } from "@/components/ui/ReminderBell";
import VersionFooter from "@/components/ui/VersionFooter";
import EntitlementBanner from "@/components/ui/EntitlementBanner";
import LaptopOfflineBanner from "@/components/ui/LaptopOfflineBanner";
import {
  IconAd,
  IconBilling,
  IconCampaigns,
  IconChannels,
  IconClose,
  IconDownload,
  IconGroups,
  IconHome,
  IconInbox,
  IconMore,
  IconPeople,
  IconSettings,
  IconSpark,
  IconSupport,
  IconTasks,
  IconTeam,
  IconWiki
} from "@/components/ui/Icons";

const DEMO_BANNER_KEY = "demo_banner_dismissed";

/** Utility pages whose main content is centered at 70% width on desktop. */
const CENTERED_CONTENT_PATHS = new Set([
  "/sprints",
  "/campaigns",
  "/divar",
  "/groups",
  "/leads",
  "/ai-settings",
  "/ai-playground",
  "/team",
  "/preferences"
]);

type NavItem = {
  href: string;
  label: string;
  Icon: typeof IconHome;
  adminOnly?: boolean;
};

/** The surfaces a customer opens every day. Nothing else competes with them. */
const PRIMARY_GROUPS: { label: string; items: NavItem[] }[] = [
  {
    label: "کار روز",
    items: [
      { href: "/home", label: "میز کار", Icon: IconHome },
      { href: "/inbox", label: "صندوق ورودی", Icon: IconInbox },
      { href: "/leads", label: "مخاطبین", Icon: IconPeople },
      { href: "/tasks", label: "وظایف", Icon: IconTasks }
    ]
  },
  {
    label: "دانش",
    items: [
      { href: "/ai-coach", label: "ایجنت هوش مصنوعی", Icon: IconSpark },
      { href: "/knowledge", label: "ویکی", Icon: IconWiki }
    ]
  }
];

/** Secondary destinations: one tap away, not eighteen at once. */
const MORE_GROUPS: { label: string; items: NavItem[] }[] = [
  {
    label: "اتصال",
    items: [
      { href: "/channels", label: "کانال‌ها", Icon: IconChannels },
      { href: "/groups", label: "گروه‌ها", Icon: IconGroups },
      { href: "/campaigns", label: "کمپین‌ها", Icon: IconCampaigns },
      { href: "/divar", label: "دیوار", Icon: IconAd }
    ]
  },
  {
    label: "تنظیمات",
    items: [
      { href: "/workspaces", label: "فضاهای کاری", Icon: IconGroups },
      { href: "/ai-settings", label: "تنظیمات AI", Icon: IconSettings },
      { href: "/team", label: "تیم", Icon: IconTeam, adminOnly: true },
      { href: "/preferences", label: "ترجیحات حساب", Icon: IconSettings },
      { href: "/support", label: "پشتیبانی", Icon: IconSupport }
    ]
  },
  {
    label: "ابزار داخلی",
    items: [
      { href: "/sprints", label: "اسپرینت‌ها", Icon: IconTasks, adminOnly: true },
      { href: "/ai-playground", label: "پلی‌گراند AI", Icon: IconSpark, adminOnly: true },
      { href: "/referral", label: "همکاری در فروش", Icon: IconPeople, adminOnly: true },
      { href: "/blog", label: "وبلاگ", Icon: IconWiki, adminOnly: true }
    ]
  }
];

/** desktop-build.mjs excludes app/blog from the export, so the entry would only 404. */
const VISIBLE_MORE_GROUPS = IS_DESKTOP
  ? MORE_GROUPS.map((group) => ({
      ...group,
      items: group.items.filter((item) => item.href !== "/blog")
    }))
  : MORE_GROUPS;


function isNavActive(pathname: string, href: string) {
  if (href === "/home") return pathname === "/home" || pathname === "/";
  return pathname === href || pathname.startsWith(`${href}/`);
}

function NavRow({
  item,
  pathname,
  onOpen
}: {
  item: NavItem;
  pathname: string;
  onOpen: (href: string) => void;
}) {
  return (
    <Link
      href={item.href}
      prefetch
      className={isNavActive(pathname, item.href) ? "active" : ""}
      title={item.label}
      onClick={() => onOpen(item.href)}
    >
      <span className="nav-ico" aria-hidden>
        <item.Icon size={18} />
      </span>
      <span className="label">{item.label}</span>
    </Link>
  );
}

function profileFromMe(me: Awaited<ReturnType<typeof loadOrgMe>> | null) {
  if (!me) {
    return {
      orgName: "",
      userLabel: "",
      avatarUrl: "",
      planId: "",
      planName: "",
      daysRemaining: null as number | null
    };
  }
  const id = me.org?.plan || "";
  const licenseActive = Boolean(me.org?.license_active);
  const membershipActive = Boolean(me.org?.membership_active);
  const trialActive = Boolean(me.org?.trial_active);
  const membershipDays =
    typeof me.org?.membership_days_remaining === "number"
      ? me.org.membership_days_remaining
      : null;
  if (membershipActive) {
    return {
      orgName: me.org?.name || "",
      userLabel: me.user?.display_name || me.user?.phone || "",
      avatarUrl: mediaUrl(me.user?.avatar_url),
      planId: "membership",
      planName: "عضویت ماهانه",
      daysRemaining: membershipDays
    };
  }
  if (trialActive) {
    return {
      orgName: me.org?.name || "",
      userLabel: me.user?.display_name || me.user?.phone || "",
      avatarUrl: mediaUrl(me.user?.avatar_url),
      planId: "trial",
      planName: "دوره آزمایشی ۲۴ ساعته",
      daysRemaining: null
    };
  }
  if (licenseActive) {
    return {
      orgName: me.org?.name || "",
      userLabel: me.user?.display_name || me.user?.phone || "",
      avatarUrl: mediaUrl(me.user?.avatar_url),
      planId: "software",
      planName: "مجوز مادام‌العمر",
      daysRemaining: null
    };
  }
  return {
    orgName: me.org?.name || "",
    userLabel: me.user?.display_name || me.user?.phone || "",
    avatarUrl: mediaUrl(me.user?.avatar_url),
    planId: id,
    planName: me.org?.plan_label || me.org?.limits?.label || id || "—",
    daysRemaining:
      typeof me.org?.days_remaining === "number" ? me.org.days_remaining : null
  };
}

export default function ShellChrome({
  title,
  sub,
  children,
  actions,
  search,
  onSearch,
  onNavigate,
  hideTabBar = false,
  fullBleed = false,
  hideTopBar = false
}: {
  title: string;
  sub: string;
  children: ReactNode;
  actions?: ReactNode;
  search?: string;
  onSearch?: (v: string) => void;
  onNavigate?: (href: string) => void;
  hideTabBar?: boolean;
  fullBleed?: boolean;
  hideTopBar?: boolean;
}) {
  const pathname = usePathname();
  const router = useRouter();
  const cached = getCachedOrgMe();
  const initial = profileFromMe(cached);

  const [ready, setReady] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [orgName, setOrgName] = useState(initial.orgName);
  const [userLabel, setUserLabel] = useState(initial.userLabel);
  const [avatarUrl, setAvatarUrl] = useState(initial.avatarUrl);
  const [planId, setPlanId] = useState(initial.planId);
  const [planName, setPlanName] = useState(initial.planName);
  const [daysRemaining, setDaysRemaining] = useState<number | null>(
    initial.daysRemaining
  );
  const [demoBannerDismissed, setDemoBannerDismissed] = useState(false);
  const [role, setRole] = useState(cached?.role || "");
  const [moreOpen, setMoreOpen] = useState(false);

  useEffect(() => {
    try {
      setDemoBannerDismissed(sessionStorage.getItem(DEMO_BANNER_KEY) === "1");
    } catch {
      /* ignore */
    }
  }, []);

  useEffect(() => {
    if (!getSession()) {
      setReady(false);
      router.replace("/login");
      return;
    }
    let cancelled = false;
    loadOrgMe(true)
      .then((me) => {
        if (cancelled) return;
        setRole(me.role || "");
        const needsSetup =
          me.needs_onboarding || (me.onboarding_step && me.onboarding_step !== "done");
        // Onboarding runs on its own page; never bounce away from the page we send the user to.
        if (needsSetup && !window.location.pathname.startsWith("/on-boarding")) {
          router.replace("/on-boarding");
          return;
        }
        const next = profileFromMe(me);
        setOrgName(next.orgName);
        setUserLabel(next.userLabel);
        setAvatarUrl(next.avatarUrl);
        setPlanId(next.planId);
        setPlanName(next.planName);
        setDaysRemaining(next.daysRemaining);
        setReady(true);
      })
      .catch((err) => {
        if (cancelled) return;
        const msg = err instanceof Error ? err.message : "";
        if (isNetworkErrorMessage(msg) || getSession()) {
          const cachedProfile = profileFromMe(getCachedOrgMe());
          setOrgName(cachedProfile.orgName);
          setUserLabel(cachedProfile.userLabel);
          setAvatarUrl(cachedProfile.avatarUrl);
          setPlanId(cachedProfile.planId);
          setPlanName(cachedProfile.planName);
          setDaysRemaining(cachedProfile.daysRemaining);
          setReady(true);
          return;
        }
        clearSession();
        setReady(false);
        router.replace("/login");
      });
    return () => {
      cancelled = true;
    };
  }, [router]);

  useEffect(() => {
    function onStorage(e: StorageEvent) {
      if (e.key !== ORG_KEY && e.key !== null) return;
      if (!getSession()) {
        setReady(false);
        router.replace("/login");
      }
    }
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, [router]);

  useEffect(() => {
    function onProfileUpdated() {
      loadOrgMe(true)
        .then((me) => {
          setRole(me.role || "");
          const next = profileFromMe(me);
          setOrgName(next.orgName);
          setUserLabel(next.userLabel);
          setAvatarUrl(next.avatarUrl);
          setPlanId(next.planId);
          setPlanName(next.planName);
          setDaysRemaining(next.daysRemaining);
        })
        .catch(() => {
          /* keep the last known profile */
        });
    }
    window.addEventListener("org-profile-updated", onProfileUpdated);
    return () => window.removeEventListener("org-profile-updated", onProfileUpdated);
  }, []);

  if (!ready) {
    return (
      <div className="page-loading shell-boot" style={{ minHeight: "100dvh" }}>
        <PageLoading />
      </div>
    );
  }

  const isAdmin = role === "owner" || role === "admin";
  const moreGroups = VISIBLE_MORE_GROUPS.map((group) => ({
    ...group,
    items: group.items.filter((item) => !item.adminOnly || isAdmin)
  })).filter((group) => group.items.length > 0);
  // An item the customer is already looking at must never hide inside a closed group.
  const moreActive = moreGroups.some((group) =>
    group.items.some((item) => isNavActive(pathname, item.href))
  );
  const showMore = moreOpen || moreActive;

  const initials = (userLabel || "ک").trim().slice(0, 1);
  const billingSub =
    planId === "trial"
      ? "دوره آزمایشی ۲۴ ساعته · فعال"
      : planId === "software"
      ? "مجوز مادام‌العمر · عضویت غیرفعال"
      : planId === "membership"
        ? daysRemaining === 0
          ? "عضویت ماهانه · منقضی شده"
          : `عضویت ماهانه · ${(daysRemaining ?? 0).toLocaleString("fa-IR")} روز باقی‌مانده`
        : daysRemaining === null
          ? planId === "starter" || !planId
            ? `${planName} · بدون مجوز فعال`
            : `${planName} · تمدید اشتراک`
          : daysRemaining === 0
            ? `${planName} · منقضی شده`
            : `${planName} · ${daysRemaining.toLocaleString("fa-IR")} روز باقی‌مانده`;

  function navTo(href: string) {
    onNavigate?.(href);
  }

  function doLogout() {
    void logoutOrg().finally(() => {
      setReady(false);
      router.replace("/login");
    });
  }

  const tabHidden = hideTabBar;
  const normalizedPath = pathname.replace(/\/+$/, "") || "/";
  const shellClass = [
    "app-shell",
    "has-tabbar",
    collapsed ? "collapsed" : "",
    tabHidden ? "tabbar-hidden" : "",
    fullBleed ? "full-bleed" : "",
    hideTopBar ? "topbar-hidden" : "",
    CENTERED_CONTENT_PATHS.has(normalizedPath) ? "centered-content" : ""
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className={shellClass}>
      <aside className="sidebar desktop-sidebar">
        <div className="sidebar-top">
          <div className="brand-block">
            <Image
              className="sidebar-brand-logo"
              src="/favicons/android-chrome-192x192.png?v=20261122"
              alt=""
              width={40}
              height={40}
              priority
            />
            <div className="brand-copy">
              <div className="brand">بیدار</div>
              <div className="brand-sub">bidar</div>
            </div>
          </div>
          <button
            type="button"
            className="icon-btn sidebar-collapse-btn"
            aria-label={collapsed ? "باز کردن منو" : "جمع کردن منو"}
            onClick={() => setCollapsed((v) => !v)}
          >
            ☰
          </button>
        </div>

        <Link
          href="/preferences"
          prefetch
          className="user-chip"
          title="ترجیحات حساب"
          onClick={() => navTo("/preferences")}
        >
          <div className="user-avatar">
            {avatarUrl ? (
              <img src={avatarUrl} alt="" />
            ) : (
              initials
            )}
          </div>
          <div className="user-meta">
            <strong>{userLabel || "کاربر"}</strong>
            <span>{orgName || "سازمان"}</span>
          </div>
        </Link>

        <nav className="nav">
          {PRIMARY_GROUPS.map((group) => (
            <div key={group.label} className="nav-group">
              <div className="nav-group-label">{group.label}</div>
              {group.items.map((item) => (
                <NavRow key={item.href} item={item} pathname={pathname} onOpen={navTo} />
              ))}
            </div>
          ))}

          {moreGroups.length > 0 && (
            <div className="nav-group">
              <button
                type="button"
                className="nav-more"
                aria-expanded={showMore}
                title="بخش‌های بیشتر"
                onClick={() => setMoreOpen((open) => !open)}
              >
                <span className="nav-ico" aria-hidden>
                  <IconMore size={18} />
                </span>
                <span className="label">{showMore ? "بستن" : "بیشتر"}</span>
              </button>
              {showMore &&
                moreGroups.map((group) => (
                  <div key={group.label} className="nav-subgroup">
                    <div className="nav-group-label">{group.label}</div>
                    {group.items.map((item) => (
                      <NavRow key={item.href} item={item} pathname={pathname} onOpen={navTo} />
                    ))}
                  </div>
                ))}
            </div>
          )}
        </nav>

        <div className="sidebar-foot">
          {!IS_DESKTOP ? (
            <a
              className="btn secondary"
              href={`${resolveApiBaseUrl()}/desktop/download/latest`}
              download
              title="دانلود نسخه دسکتاپ ویندوز"
            >
              <span className="nav-ico" aria-hidden>
                <IconDownload size={16} />
              </span>
              <span className="label">دانلود نسخه دسکتاپ</span>
            </a>
          ) : null}
          <Link
            className={`billing-cta-btn${daysRemaining === 0 ? " expired" : ""}`}
            href="/billing"
            prefetch
            title="اشتراک و پرداخت"
            onClick={() => navTo("/billing")}
          >
            <span className="billing-cta-ico" aria-hidden>
              <IconBilling size={16} />
            </span>
            <span className="label billing-cta-meta">
              <strong>اشتراک</strong>
              <em>{billingSub}</em>
            </span>
          </Link>
          <button className="btn secondary" onClick={doLogout}>
            <span className="label">خروج</span>
          </button>
          <VersionFooter />
        </div>
      </aside>

      <div className="main-wrap">
        <EntitlementBanner />
        <LaptopOfflineBanner />
        {getSession()?.is_demo && !demoBannerDismissed ? (
          <div className="demo-banner" role="status">
            <span className="demo-banner-dot" aria-hidden />
            <span className="demo-banner-label">حساب دمو</span>
            <span className="demo-banner-text">
              شما در حال مشاهدهٔ یک حساب دمو هستید — همهٔ داده‌ها از پیش بارگذاری
              شده‌اند. برای استفادهٔ واقعی، از دکمهٔ خروج استفاده کنید.
            </span>
            <button
              type="button"
              className="demo-banner-close"
              aria-label="بستن هشدار دمو"
              onClick={() => {
                setDemoBannerDismissed(true);
                try {
                  sessionStorage.setItem(DEMO_BANNER_KEY, "1");
                } catch {
                  /* ignore */
                }
              }}
            >
              <IconClose size={16} />
            </button>
          </div>
        ) : null}
        {!hideTopBar ? (
          <header className="topbar">
            <div className="topbar-titles">
              <h1 className="page-title">{title}</h1>
              {sub ? <p className="page-sub">{sub}</p> : null}
            </div>
            <LiveClock calendarHref="/tasks/calendar" />
            <div className="topbar-end">
              <ReminderBell />
              {onSearch && (
                <input
                  className="top-search"
                  type="search"
                  enterKeyHint="search"
                  placeholder="جستجو…"
                  value={search || ""}
                  onChange={(e) => onSearch(e.target.value)}
                  aria-label="جستجو"
                />
              )}
              {actions ? <div className="topbar-actions">{actions}</div> : null}
            </div>
          </header>
        ) : null}
        <main
          className={`main${tabHidden ? " main-no-tabbar" : ""}${fullBleed ? " main-full-bleed" : ""}`}
        >
          {children}
        </main>
      </div>

      <BottomNav
        hidden={tabHidden}
        onNavigate={navTo}
        onLogout={doLogout}
      />
    </div>
  );
}
