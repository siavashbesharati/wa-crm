---
name: webapp-customization
description: >-
  Runs a structured branding and product interview, then applies decisions across database,
  backend APIs, form fields, UI/UX, URLs, and content rules when creating or modifying web apps.
  Use when the user names this skill, wants global branding setup, new webapp customization,
  or consistent rules before coding (RTL, domains, forms, design tokens).
disable-model-invocation: true
---

# Web app customization (global)

Use this skill **before** large UI or schema changes on **any** project (new or existing). Output is a single **product spec** the agent and humans follow until updated.

## Hard rules

1. **Interview first, code second** — unless the user says “skip interview” or a spec file already exists and they say “apply spec”.
2. **Batch questions** — use the **AskQuestion** tool (2–6 questions per round). Never dump 30 questions in one message.
3. **Read the repo** — after each round, skim stack, routes, models, and existing naming before the next round.
4. **Write the spec** — when the interview is complete (or user says “enough”), create or update [spec-template.md](spec-template.md) as `docs/PRODUCT_CUSTOMIZATION.md` in the project (or path user chooses).
5. **Apply in layer order** (see below). Minimal diff; match local conventions.

## When invoked — opening move

Say briefly what this skill does, then **Round 0** (AskQuestion):

- Greenfield vs existing app?
- Primary user language / RTL?
- Public product name + domain (if known)?
- Scope: full product vs one module (e.g. blog, admin, checkout)?

Then continue with [interview.md](interview.md) in order. Skip sections marked optional if user’s scope is narrow.

## Interview phases (summary)

| Phase | Topics |
|-------|--------|
| A Product & brand | Name, tagline, audience, tone, competitors to avoid imitating |
| B Visual | Colors, typography, logo usage, light/dark, density |
| C Locale & copy | fa/en, error toast language, formal/informal, dates (Jalali/Gregorian) |
| D URLs & IA | Public routes, slug rules, admin vs app split, canonical domains |
| E Database | Entity names, snake/camel, soft-delete, audit fields, IDs |
| F Forms | Required fields, labels, validation messages, file uploads |
| G Backend/API | Auth model, error shape, pagination, naming `/api/...` |
| H UI/UX | Shell layout, empty states, tables vs cards, mobile |
| I SEO & public | meta, OG, robots, blog/marketing patterns |
| J Ops (optional) | env names, Docker, deploy paths — only if user cares |

Full question bank: [interview.md](interview.md).

## After interview — deliverables

1. **`docs/PRODUCT_CUSTOMIZATION.md`** — filled from [spec-template.md](spec-template.md).
2. **Optional** — user asks for persistent Cursor guidance: thin `.cursor/rules/product-customization.mdc` that points to the doc (no duplicate prose).
3. **Optional** — content-specific skills (e.g. `bidar-blog-article`) referenced in spec under “Content workflows”.

Confirm spec with user in 3–5 bullet summary before apply phase unless they said “apply now”.

## Apply phase — layer order

Work top-down; do not restyle before routes/models agree.

```
1. URLs / routing (Next.js app router, nginx, API prefix)
2. Database (migrations, models, constraints)
3. Backend (Pydantic schemas, routers, validators, error text)
4. Shared types / API client (TypeScript types mirror API)
5. Forms (fields, labels, placeholders, maxLength, RTL/LTR per field)
6. UI tokens (CSS variables, typography scale, component spacing)
7. UX copy (toasts, empty states, confirm dialogs)
8. Public/marketing pages + SEO metadata
```

### Per-layer checklist

- **DB**: table/column names match spec; Persian content in `text` columns, not enums unless listed.
- **API**: field names == JSON keys == form state keys; list breaking renames in spec.
- **Forms**: every field has label, `maxLength` if API has max, `dir="ltr"` for URL/email/slug when RTL.
- **UI**: title sizes, meta lines, reading time rules if spec defines them.
- **URLs**: no duplicate routes; slugs use spec algorithm; admin under `/super` or as defined.

## Re-invocation

- **Modify existing webapp**: load `docs/PRODUCT_CUSTOMIZATION.md` first; ask only **delta** questions (what changed).
- **New webapp in monorepo**: copy spec structure; do not copy another product’s colors/routes blindly.

## Related skills

- Persian blog JSON only: `bidar-blog-article` (external LLM → paste JSON). Not in-app AI.

## Reference files

- [interview.md](interview.md) — question bank by phase
- [spec-template.md](spec-template.md) — output skeleton
- [apply-checklist.md](apply-checklist.md) — file patterns to grep (generic)