// Desktop build: stash the routes that cannot exist without a Node server, run
// `next build` in export mode, then restore them no matter how the build failed.
//
// These are not broken code — they are the hosted site's SEO surface. A static export
// cannot render a dynamic [slug] route whose slugs are unknown at build time, and it has
// no /_next/image or streaming response to serve an RSS feed from. On a customer laptop
// there is no public blog to index, so the routes are absent rather than server-rendered.
//
//   node scripts/desktop-build.mjs
//
// Stash lives inside the project so a killed build cannot scatter source files; if that
// happens, restore by hand:
//   mv .desktop-stash/app/* app/ && rmdir -p .desktop-stash/app
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { cp, mkdir, rm, rename } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const WEB_ROOT = path.resolve(fileURLToPath(import.meta.url), "..", "..");
const STASH = path.join(WEB_ROOT, ".desktop-stash");

const EXCLUDED = [
  "app/blog",
  "app/feed.xml",
  "app/sitemap.ts",
  "app/robots.ts",
];

function nextBinary() {
  const local = path.join(WEB_ROOT, "node_modules", ".bin", process.platform === "win32" ? "next.cmd" : "next");
  return existsSync(local) ? local : "next";
}

async function stashRoutes() {
  const moved = [];
  for (const rel of EXCLUDED) {
    const from = path.join(WEB_ROOT, rel);
    if (!existsSync(from)) continue;
    const to = path.join(STASH, rel);
    await mkdir(path.dirname(to), { recursive: true });
    await rename(from, to);
    moved.push(rel);
    console.log(`stashed ${rel}`);
  }
  return moved;
}

async function restoreRoutes(moved) {
  for (const rel of [...moved].reverse()) {
    const from = path.join(STASH, rel);
    const to = path.join(WEB_ROOT, rel);
    if (!existsSync(from)) continue;
    await mkdir(path.dirname(to), { recursive: true });
    // copy+remove instead of rename: Windows refuses to rename onto a path that a
    // failed build may have recreated.
    await cp(from, to, { recursive: true });
    await rm(from, { recursive: true, force: true });
    console.log(`restored ${rel}`);
  }
  await rm(STASH, { recursive: true, force: true });
}

function runBuild() {
  return new Promise((resolve) => {
    const child = spawn(nextBinary(), ["build"], {
      cwd: WEB_ROOT,
      stdio: "inherit",
      shell: process.platform === "win32",
      env: { ...process.env, BIDAR_WEB_TARGET: "export", NEXT_PUBLIC_DESKTOP: "1" },
    });
    child.on("error", (err) => {
      console.error(`failed to start next build: ${err.message}`);
      resolve(1);
    });
    child.on("close", (code) => resolve(code ?? 1));
  });
}

const moved = await stashRoutes();
let code = 1;
try {
  code = await runBuild();
} finally {
  await restoreRoutes(moved);
}
if (code === 0) {
  console.log("\nstatic export written to ./out (routes served by the packaged API)");
}
process.exit(code);
