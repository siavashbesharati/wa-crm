# Apply checklist (generic)

Grep targets when applying `docs/PRODUCT_CUSTOMIZATION.md`. Adjust paths to the repo.

## URLs

- Next.js: `app/**/page.tsx`, `middleware.ts`, `next.config` rewrites
- API routers: `prefix=`, `include_router`
- Nginx/deploy: `server_name`, `location`

## Database

- `models.py` / Prisma schema / migrations
- `Field(max_length=…)` must match forms

## Backend

- Pydantic `BaseModel` / Zod schemas
- `HTTPException(detail=…)` — Persian if spec says so

## Frontend forms

- `value` + `onChange` + `maxLength` + `placeholder` + `dir`
- Import/paste boxes separate from AI generation if spec says external-only

## Design tokens

- `globals.css` or `theme.css`: `--accent`, `--text`, `--muted`, title `clamp(...)`

## Types sync

- API response types ≡ form state types ≡ create/update payload

## Verification

- One happy-path walk: create → save → public page
- RTL: snapshot or manual check on longest form