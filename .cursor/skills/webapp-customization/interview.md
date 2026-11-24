# Interview question bank

Use **AskQuestion** per section. Offer 3–5 options + **Other**. If user picks Other, ask one short follow-up in chat.

## A — Product & brand

1. Product name (display) and legal/short name?
2. One-line tagline?
3. Primary audience (B2B SMB, enterprise, consumer, internal admin)?
4. Voice: formal Persian, conversational, technical, marketing-light?
5. Words to avoid / competitor tone to not copy?

## B — Visual identity

1. Primary accent color (hex or “keep current”)?
2. Light only, dark only, or system preference?
3. Font: Vazirmatn / IRANSans / system / other?
4. UI density: comfortable vs compact?
5. Logo: mark only, wordmark, placement in app shell?

## C — Locale & copy

1. Default UI language; secondary?
2. RTL default? Which fields stay LTR (URLs, codes, phones)?
3. Dates: Jalali long + weekday, short numeric, or Gregorian?
4. Numbers in UI: Persian digits (`fa-IR`) or Latin?
5. Error messages: Persian user-facing always?

## D — URLs & information architecture

1. Public site base path (`/`, `/blog`, separate marketing domain)?
2. App after login base (`/dashboard`, `/inbox`, …)?
3. Admin/super path prefix?
4. Slug rules: Persian kebab, Latin slugify, both?
5. Blog/article pattern (`/blog/[slug]`)?

## E — Database

1. DB engine (SQLite dev, Postgres prod, …)?
2. ID style: UUID string, integer, prefixed (`org_`)?
3. Timestamps: `created_at` / `updated_at` / `published_at` conventions?
4. Soft delete or hard delete?
5. JSON columns for flexible lists (FAQ, settings) — yes/no?

## F — Forms & validation

1. Admin vs public forms — different required fields?
2. Standard field max lengths (title, body, SEO)?
3. File uploads: max MB, MIME allowlist?
4. Confirm before overwrite destructive data?
5. Import flows (paste JSON, CSV) — which modules?

## G — Backend & API

1. API prefix (`/api`) and auth (JWT, session, API key)?
2. Error shape: `{ detail: "..." }` or custom?
3. Pagination: offset/limit or cursor?
4. Platform vs tenant routes split?
5. Idempotency for payments/webhooks?

## H — UI/UX patterns

1. Shell: sidebar, top nav, super-admin separate layout?
2. Lists: table, cards, or mixed?
3. Toasts for success/error — placement, duration?
4. Loading: skeleton vs spinner?
5. Article/blog header: title scale, meta (date, reading time)?

## I — SEO & public content

1. `seo_title` / `seo_description` length targets?
2. Canonical URLs, `noindex` for drafts?
3. JSON-LD (Article, FAQ, Breadcrumb)?
4. Open Graph images: upload vs static?
5. Content workflow: external skill + JSON import vs API AI?

## J — Ops (optional)

1. Repo layout (`platform/web`, `platform/api`, …)?
2. Local dev entry (`start-all.cmd`, docker compose)?
3. Production domain and env var naming?
4. Secrets never in git — where stored?

## Closing questions

1. Anything else mandatory for launch?
2. Write spec to `docs/PRODUCT_CUSTOMIZATION.md` — approve path?
3. Apply changes now, or spec-only for this session?