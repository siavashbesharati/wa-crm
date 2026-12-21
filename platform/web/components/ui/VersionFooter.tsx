"use client";

import { useCallback, useEffect, useState } from "react";
import { useToast } from "@/components/ui/Toast";
import { IS_DESKTOP } from "@/lib/build-target";
import {
  APP_VERSION,
  BUILD_STAMP,
  UPDATE_SERVER,
  isUpdateAvailable,
  type ReleasesOut
} from "@/lib/version";

export default function VersionFooter() {
  const toast = useToast();
  const [updateVersion, setUpdateVersion] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);

  const check = useCallback(
    async (silent: boolean) => {
      setChecking(true);
      try {
        const res = await fetch(`${UPDATE_SERVER}/api/desktop/releases`);
        if (!res.ok) throw new Error(String(res.status));
        const data = (await res.json()) as ReleasesOut;
        if (isUpdateAvailable(data, APP_VERSION, BUILD_STAMP)) {
          setUpdateVersion(data.latest);
          if (!silent) {
            toast.push(`نسخه ${data.latest} در دسترس است — دانلود شروع شد`, "ok");
            window.open(`${UPDATE_SERVER}/api/desktop/download/latest`, "_blank");
          }
        } else {
          setUpdateVersion(null);
          if (!silent) toast.push("همین حالا آخرین نسخه را دارید", "ok");
        }
      } catch {
        setUpdateVersion(null);
        if (!silent) toast.push("بررسی بروزرسانی ممکن نشد", "err");
      } finally {
        setChecking(false);
      }
    },
    [toast]
  );

  // One silent probe on desktop startup; the hosted site has nothing to check.
  useEffect(() => {
    if (IS_DESKTOP) void check(true);
  }, [check]);

  return (
    <div className="version-foot">
      {IS_DESKTOP ? (
        <button
          type="button"
          className={`btn secondary version-check${updateVersion ? " has-update" : ""}`}
          onClick={() => void check(false)}
          disabled={checking}
        >
          {checking
            ? "در حال بررسی…"
            : updateVersion
              ? `بروزرسانی به ${updateVersion}`
              : "بررسی بروزرسانی"}
        </button>
      ) : null}
      <div className="version-line">
        نسخه {APP_VERSION}
        {BUILD_STAMP ? ` · ${BUILD_STAMP}` : ""}
      </div>
    </div>
  );
}
