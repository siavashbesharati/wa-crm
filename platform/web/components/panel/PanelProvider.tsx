"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useState,
  type ReactNode
} from "react";
import { usePathname, useRouter } from "next/navigation";
import ShellChrome from "@/components/ShellChrome";
import { PageLoading } from "@/components/ui/Spinner";
import { ChannelHealthWatch } from "@/components/channels/ChannelHealthWatch";

export type PanelMeta = {
  title: string;
  sub: string;
  actions?: ReactNode;
  search?: string;
  onSearch?: (v: string) => void;
  hideTabBar?: boolean;
  /** Edge-to-edge main (e.g. WhatsApp-style inbox). */
  fullBleed?: boolean;
  /** Hide the shell topbar (page provides its own chrome). */
  hideTopBar?: boolean;
};

type PanelContextValue = {
  setMeta: (meta: PanelMeta) => void;
  beginNav: (href: string) => void;
  pendingHref: string | null;
};

const PanelContext = createContext<PanelContextValue | null>(null);

const PANEL_PREFIXES = [
  "/home",
  "/leads",
  "/inbox",
  "/tasks",
  "/sprints",
  "/campaigns",
  "/divar",
  "/groups",
  "/channels",
  "/team",
  "/knowledge",
  "/ai-settings",
  "/ai-playground",
  "/ai-coach",
  "/billing",
  "/support",
  "/whatsapp"
];

export function isPanelPath(pathname: string) {
  return PANEL_PREFIXES.some(
    (p) => pathname === p || pathname.startsWith(`${p}/`)
  );
}

export function usePanel() {
  const ctx = useContext(PanelContext);
  if (!ctx) {
    throw new Error("usePanel must be used within PanelProvider");
  }
  return ctx;
}

/** Optional: pages outside panel chrome should not call this. */
export function usePanelOptional() {
  return useContext(PanelContext);
}

export function PanelProvider({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const onPanel = isPanelPath(pathname);
  const [meta, setMetaState] = useState<PanelMeta>({
    title: "پنل",
    sub: "",
    hideTabBar: false,
    fullBleed: false,
    hideTopBar: false
  });
  const [pendingHref, setPendingHref] = useState<string | null>(null);

  const setMeta = useCallback((next: PanelMeta) => {
    setMetaState((prev) => {
      if (
        prev.title === next.title &&
        prev.sub === next.sub &&
        prev.search === next.search &&
        prev.onSearch === next.onSearch &&
        prev.hideTabBar === next.hideTabBar &&
        prev.fullBleed === next.fullBleed &&
        prev.hideTopBar === next.hideTopBar
      ) {
        // Avoid re-render loops from inline `actions={<.../>}` on every page render.
        return prev;
      }
      return next;
    });
  }, []);

  const beginNav = useCallback(
    (href: string) => {
      if (!href || href === pathname) return;
      setPendingHref(href);
      const hit = PANEL_PREFIXES.find((p) => href === p || href.startsWith(`${p}/`));
      if (hit) {
        const labels: Record<string, string> = {
          "/home": "میز کار",
          "/leads": "لیدها",
          "/inbox": "صندوق ورودی",
          "/tasks": "وظایف",
          "/sprints": "اسپرینت‌ها",
          "/campaigns": "کمپین‌ها",
          "/divar": "دیوار",
          "/groups": "گروه‌ها",
          "/channels": "کانال‌ها",
          "/team": "تیم",
          "/knowledge": "دانش AI",
          "/ai-settings": "تنظیمات AI",
          "/ai-playground": "پلی‌گراند AI",
          "/ai-coach": "ایجنت هوش مصنوعی",
          "/billing": "اشتراک و پرداخت",
          "/support": "پشتیبانی"
        };
        setMetaState((m) => ({
          ...m,
          title: labels[hit] || m.title,
          sub: "در حال بارگذاری…",
          actions: undefined,
          search: undefined,
          onSearch: undefined
        }));
      }
    },
    [pathname]
  );

  useEffect(() => {
    setPendingHref(null);
  }, [pathname]);

  useEffect(() => {
    if (!onPanel) return;
    for (const href of PANEL_PREFIXES) {
      try {
        router.prefetch(href);
      } catch {
        /* ignore */
      }
    }
  }, [onPanel, router]);

  const value = useMemo(
    () => ({ setMeta, beginNav, pendingHref }),
    [setMeta, beginNav, pendingHref]
  );

  if (!onPanel) {
    return <>{children}</>;
  }

  const showNavLoading = !!pendingHref && pendingHref !== pathname;

  return (
    <PanelContext.Provider value={value}>
      <ShellChrome
        title={meta.title}
        sub={meta.sub}
        actions={meta.actions}
        search={meta.search}
        onSearch={meta.onSearch}
        onNavigate={beginNav}
        hideTabBar={!!meta.hideTabBar}
        fullBleed={!!meta.fullBleed}
        hideTopBar={!!meta.hideTopBar}
      >
        <div key={pathname} className="page-content">
          {showNavLoading ? <PageLoading /> : children}
        </div>
      </ShellChrome>
      <ChannelHealthWatch />
    </PanelContext.Provider>
  );
}

/** Register page title/actions into the persistent shell. */
export function usePanelPage(meta: PanelMeta) {
  const ctx = usePanelOptional();
  useLayoutEffect(() => {
    if (!ctx) return;
    ctx.setMeta(meta);
    // actions omitted on purpose — often an inline element; title/sub/search drive updates
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    ctx,
    meta.title,
    meta.sub,
    meta.search,
    meta.onSearch,
    meta.hideTabBar,
    meta.fullBleed,
    meta.hideTopBar
  ]);
}
