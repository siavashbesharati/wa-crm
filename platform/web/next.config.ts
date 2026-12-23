import type { NextConfig } from "next";
import { execFileSync } from "child_process";
import fs from "fs";
import path from "path";

// Windows treats paths case-insensitively, but Webpack does not: mixed `vps` and `VPS`
// imports produce duplicate React modules and fail static export. Normalize to the
// filesystem's canonical casing before Next resolves the project.
const appRoot = fs.realpathSync.native(path.join(__dirname));
// BIDAR_WEB_TARGET=export builds the desktop app's UI: static files that the packaged
// FastAPI process serves on the same origin, with no Node runtime on the customer's
// laptop. Anything that needs a server (rewrites, image optimization) is dropped only in
// this mode, so the hosted build keeps its current behaviour.
const staticExport = (process.env.BIDAR_WEB_TARGET || "").trim().toLowerCase() === "export";
// Version shown in the UI footer and used by the desktop updater. build.ps1 injects the
// exe's own version via NEXT_PUBLIC_APP_VERSION; hosted builds default to the latest git
// commit count, with VERSION only as a fallback when .git is outside the build context.
function detectVersion(): string {
  const explicit = (process.env.NEXT_PUBLIC_APP_VERSION || "").trim();
  if (explicit) return explicit;
  const repoRoot = path.resolve(appRoot, "..", "..");
  if (fs.existsSync(path.join(repoRoot, ".git"))) {
    try {
      const count = execFileSync("git", ["rev-list", "--count", "HEAD"], {
        cwd: repoRoot,
        encoding: "utf8",
        stdio: ["ignore", "pipe", "ignore"]
      }).trim();
      if (/^[0-9]+$/.test(count)) return `D${count}`;
    } catch {
      /* fall back to the generated VERSION file when git is unavailable */
    }
  }
  // deploy-server.sh writes VERSION next to every server build; a fresh clone has none, and
  // failing the build over a footer label would be worse than showing "dev".
  const stamp = path.join(appRoot, "VERSION");
  return fs.existsSync(stamp) ? fs.readFileSync(stamp, "utf8").trim() : "dev";
}
const defaultVersion = detectVersion();
const nextConfig: NextConfig = {
  env: {
    NEXT_PUBLIC_APP_VERSION: defaultVersion,
    NEXT_PUBLIC_BUILD_STAMP: (process.env.NEXT_PUBLIC_BUILD_STAMP || "").trim()
  },
  reactStrictMode: true,
  // Local dev: browser uses /api (see lib/api.ts); Next proxies to the API container.
  async rewrites() {
    if (staticExport) return [];
    const apiOrigin = (process.env.INTERNAL_API_URL || "http://127.0.0.1:8000").replace(
      /\/api\/?$/,
      ""
    );
    return [{ source: "/api/:path*", destination: `${apiOrigin}/api/:path*` }];
  },
  // A stray lockfile in C:\Users\siavash made Next treat the home folder as
  // the workspace root, so /_next/static chunks 404'd in the browser.
  outputFileTracingRoot: appRoot,
  // `standalone` makes `next build` emit a minimal .next/standalone folder
  // with only the files needed at runtime, ready to copy into a small
  // Docker image. Set to false in CI/dev to keep the dev server fast.
  // (Toggle via NEXT_OUTPUT_STANDALONE=1 in the build environment.)
  output: staticExport ? "export" : process.env.NEXT_OUTPUT_STANDALONE === "1" ? "standalone" : undefined,
  // Next 15 has a load-dependent static-export race (E696). Retrying page generation lets
  // an otherwise valid export recover without weakening the hosted server build.
  experimental: staticExport ? { staticGenerationRetryCount: 3 } : {},
  // The /_next/image endpoint does not exist in a static export; the only next/image
  // usages are two local favicons.
  images: staticExport ? { unoptimized: true } : {},
  turbopack: {
    root: appRoot
  }
};

export default nextConfig;
