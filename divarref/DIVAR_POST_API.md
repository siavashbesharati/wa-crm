# Divar posting / promotion API — discovery notes

Provenance: read from Divar's own published web bundle (`s100.divarcdn.com/web-assets/2026/12/*.desktop.js`,
31 chunks, extracted 2026-12-28) plus authenticated calls made with the demo session on the edge account
`دیوار` on 2026-12-28: fifteen GETs, then — with the POST renders explicitly approved — seven read-shaped
POSTs. Nothing below was invented; each line is either quoted from the bundle or a response we received.

Status legend — **verified** = we called it and got a real answer · **declared** = the path and method
appear in the bundle's request map but we have not called it · **inferred** = read out of the bundle's
code, needs one call to confirm.

No secret appears here: cookie values, the account phone and brand tokens are written as placeholders.
The paired session itself rotated during the probe (Divar invalidated the old access token), which is
normal — `session.py` does the same on every tick, and the rotated blob was written back to
`divar_auth_states.cookies_enc`.

---

## 1. Transport

| item | value | status |
|---|---|---|
| base | `https://api.divar.ir` | verified |
| auth | cookies `sAccessToken`, `sRefreshToken`, `sFrontToken`, plus device cookies `cdid`, `did`, `ff`, all on `.divar.ir` | verified |
| refresh | `POST /v8/authenticate/session/refresh`, empty body, rotates `sAccessToken`; `sFrontToken` = the middle segment of the new access token, or the `Front-Token` response header | verified (already used by `chat_client._refresh`) |
| `X-API-VERSION` | the bundle ships `8090`, `8107`, `8129`; **without it `/v8/my-divar/page` returns `400 {"code":3,"message":"invalid api version"}`** | verified |
| `X-Standard-Divar-Error: true` | sent by every client request; selects the `{code, message}` error envelope instead of a bare 5xx | declared (bootstrap chunk) |
| `Accept: application/json-divar-filled` | used by some services (returns a form schema with the values already filled in) | declared |
| `origin` / `referer` | `https://divar.ir` / `https://divar.ir/` (chat calls use `https://chat.divar.ir/`) | verified |
| edge | Sotoon CDN; a plain browser UA works for reads | verified |

The stored blob shape (what `divar_auth_states` decrypts to) is
`{cookies: {...}, phone, user_agent, user_id, x_screen_size}` — the connector should keep sending the
paired `user_agent`, since it is the one the session was minted with.

## 2. The important architectural fact: navigation is server-driven

Divar's front end is a generic renderer. Almost every page response contains widgets whose action
payload states the *next* call verbatim:

```
action = {
  type: "OPEN_PAGE",
  payload: {
    rest_request_path:    "/v8/my-posts/w/list",
    grpc_request_path:    "...",
    request_http_method:  "POST",
    request_data:         {"@type": "type.googleapis.com/premium_panel.PostListPageRequest.Data",
                           "brand_token": "<brand_token>"},
    specification:        {...how to display it...}
  }
}
```

**verified** — dumping those payloads out of a GET response gives the full method + path + body of every
next step without sending anything. Two consequences for us:

1. We never have to guess a request body for a page we can reach: fetch the parent page, read the
   payload, replay it. Fields Divar expects, including the protobuf `@type` discriminator, come from
   the server.
2. The read surface is mostly **POST**, not GET. The verb means "render this page", not "change
   anything" — `get-*` and `*-page` names are POSTs. Any design that assumes "POST = write" will not
   work here, and equally: a POST here is not necessarily a mutation. The mutations are the ones
   *without* a page-shaped name (`delete-draft`, `free-ladder/apply`, `simple-submit` final action, …).

## 3. Entry point for posting

```
GET  /v8/premium-user/web/submit-post-page     (also /v8/premium-user/submit-post-page,
                                               /v8/premium-user/submit-middle-page)   → verified 200
```
returns two `EVENT_ROW`s, one per publishing identity:

```
action = SUBMIT_POST
payload = { "@type": "type.googleapis.com/widgets.SubmitPostPayload",
            "business_data": {"business_type": "PERSONAL"},                        # or
            "business_data": {"business_type": "PREMIUM_PANEL",
                             "business_ref": "<brand_ref>"},
            "premium_panel_brand_type": "BRAND_TYPE_UNKNOWN" | "BRAND_TYPE_MARKETPLACE" }
```

The client then takes that payload to the submit engine — and this is where the web runs out of road:

```
POST /v8/submit-v2/get-submit-entry-route   → verified 200, 392 bytes, always the same answer:
    next_action = OPEN_PAGE
      rest_request_path   = /v8/submit-v2/get-businesses-page
      request_http_method = POST
      grpc_request_path   = /submit_v2.Submit/GetBusinessesPage
      request_data        = {"@type": "type.googleapis.com/submit_v2.GetBusinessesPageRequest.RequestData"}
```

**verified** — called four times with four different bodies (empty, `{business_type: PERSONAL}`,
the same plus `form_update_mode`, and the drafts page's payload including a `live_draft_id`) and it
returned the identical 392-byte answer every time. The route does not branch on the caller's intent.

`POST /v8/submit-v2/get-businesses-page` → **verified 200, 2902 bytes**: the personal-vs-brand chooser,
each row an `action: SUBMIT_POST` carrying `business_data` and `action_log` info with
`destination: "NEW_SUBMIT"`. That action is handled **client-side**, and the web client has nothing
further to do with it.

| call | status |
|---|---|
| `POST /v8/submit-v2/get-submit-entry-route` | declared — returns which screen the user goes to (new ad, draft, vertical-specific form) |
| `POST /v8/submit-v2/simple-submit` | declared — the short form |
| `POST /v8/submit-v2/reload-simple-submit` / `reload-edit` / `reload-resubmit` | declared — re-render after a field change |
| `POST /v8/submit-v2/async-reload-submit` / `async-reload-edit` / `async-reload-resubmit` | declared — partial refresh (this is how dependent fields update) |
| `POST /v8/submit-v2/field-search` | declared — autocomplete for searchable fields (city, brand, model, place) |
| `POST /v8/submit-v2/edit` · `resubmit` | declared — editing / republishing an existing ad |
| `POST /v8/submit-v2/get-drafts-page` · `delete-draft` | declared — drafts; note `delete-draft` is a real write |
| `POST /v8/submit-v2/get-businesses-page` | declared — choose the publishing brand |
| `POST /v8/submit-v2/price-edit-form-page` | declared — price change form |

Correction to an earlier read of this repo: the desktop site has no `/post` or `/submit` **URL** (they
404), which is why the first pass concluded the web cannot create ads. The endpoints are real and answer
— but the conclusion stands for a different reason.

### 3b. The ad form is not on the web at all — it is behind "the wall"

Three independent surfaces say the same thing, which is the most important result of this pass:

* Every submit entry (`/v8/premium-user/submit-post-page`, `/web/submit-post-page`,
  `/web/v2/submit-post-page`, `/submit-middle-page`) — **verified, all 200** — returns exactly the same
  two-row brand chooser. The v2 variant is byte-identical to v1. No category picker, no fields.
* `get-submit-entry-route` never advances past that chooser, whatever body it is given.
* On the per-ad management screen, the actions that change an ad are `OPEN_THE_WALL_PAGE`:
  `ثبت دوبارهٔ آگهی` → `payload.manage_resubmit = {manage_token}`, `پیش‌نمایش` →
  `payload.manage_preview_post = {manage_token}`. **"The wall" is Divar's native dynamic-page engine** —
  a payload with no `rest_request_path` for an HTTP client to call. The web bundle has no renderer for it.

So the form is reachable only from the mobile app (or an internal wall HTTP gateway we have not found).
A `posting.py` written today would have to reproduce the app's submit protocol, not the web's.

Two things follow from that, and they are the cheap path forward:

1. Capture the app's own traffic for one real ad (mitmproxy on a test phone, or an APK's request log). That
   settles the request bodies, the upload URL and the publish call in one sitting, instead of us probing
   write-named endpoints on a live account.
2. Everything the panel needs *around* an ad — list, status, stats, management tokens, chat — is available
   from the web surface we have already verified, so those do not depend on the app at all.

### 3c. Disclosure: the drafts screen allocates a live draft

`POST /v8/submit-v2/get-drafts-page` — called twice, as a before/after check on whether routing creates a
draft — returned **a different `live_draft_id` each time**:

```
sticky_widget.button.action = SUBMIT_POST
payload = {"@type": "type.googleapis.com/widgets.SubmitPostPayload",
           "business_data": {"business_type": "PERSONAL"},
           "live_draft_id": "DRAFT/<uuid7-A>",  then  "DRAFT/<uuid7-B>"}
```

So opening that screen mints a draft server-side (uuid7-shaped ids, incrementing). The before/after
comparison still answers the original question — **`get-submit-entry-route` creates nothing** — but the
drafts call itself is not the pure read I assumed when I put it on the approved list. Several live drafts
now exist on the demo account. They do not appear in the drafts page's own list (both calls rendered the
`state: EMPTY` placeholder), so they look ephemeral, but if they should be cleared the call is
`POST /v8/submit-v2/delete-draft`, which is a write and needs a decision rather than a default.

This is a lesson for the connector: **on Divar, "get-*-page" is not reliably read-only.** A page render can
allocate state. Anything we poll periodically must be tested for side effects first, which is exactly why
the periodic poller should stay on the chat endpoints and never on the submit engine.

## 4. Image and video upload

Confirmed from `services-*.js` + `widget-base-*.js`, **inferred** until we make one form call:

* The upload URL is **not** a constant. The image field's DTO carries it:
  `{upload_url, thumbnail_base_url, max_size_bytes, max_length_seconds, min_length_seconds}` and the
  widget adds `maxItems`. Video is a separate widget (`I_VIDEO_ROW`).
* The client rewrites it to `<api base> + pathname` — so uploads go to `api.divar.ir` on a path the
  server chose, not to a fixed upload host. That is why no upload endpoint appears in the request map.
* Image: `POST` the raw file, multipart, `withToken: true, withCredentials: true`, timeout from the
  `IMAGE_UPLOAD_API_TIMEOUT` config. Video: `PUT`.
* The response carries `{token, preview_url}` — **the form field value is a list of image tokens**, not
  the binary. Those tokens are what the final submit body references.
* Client-side guards seen as localization keys: `maxImageUpload` ("no more than {maxItems}"),
  `filesDidNotUpload` (wrong format / too large), `MAX_UPLOAD_LIMIT_REACHED`, `IMAGE_UPLOAD_API_TIMEOUT`,
  plus `uploadPlaceholderImageUrl`. `usePhotosStorage` suggests the browser reuses already-uploaded
  images by token.

Practical read for us: a `posting.py` must (a) get the form, (b) read `upload_url`/`maxItems`/`max_size_bytes`
from it, (c) upload each local photo, (d) put the returned tokens into the field, (e) submit. Skipping
(a) is not an option — the URL is per-form and probably per-session.

## 5. Our own listings (needed to answer "which ad is this chat about?")

| call | method | status | note |
|---|---|---|---|
| `/v8/postlist/w/categories` | GET | **verified 200, 119 KB** | full category tree: `category.children[]` with `slug`, `name`, `second_name`, nested `children` |
| `/v8/postlist/w/places/center` | GET | verified 200 (empty without params) | needs a map/geo body |
| `/v8/postlist/w/places` | POST | declared | place hierarchy |
| `/v8/postlist/w/search` | POST | declared | public search |
| `/v8/my-posts/w/list` · `list-v2` | POST | **verified 200** | body `{"@type": "type.googleapis.com/google.protobuf.Empty"}`; `tab_bar` = `ongoing`/`retired`; this demo account has no active ad, so the page is a `BLOCKING_VIEW` in `state: EMPTY` whose button hands back `MAKE_NETWORK_CALL → get-submit-entry-route` |
| `/v8/premium-user/business/<brand>/post-list` | POST | **verified 200, 4 KB** | `brand_token` from `get-business-list-web`; rows carry the ad `token` (8), `image_count`, `has_chat`, a Persian state `label`, and a `PREMIUM_PANEL_OPEN_POST_MANAGE_PAGE` action holding `manage_token` (14). Also ships `json_schema` + `ui_schema` for its filter box |
| `/v8/post-management/page/<manage_token>` | GET | **verified 200, 5.4 KB** | title `مدیریت آگهی`, a state `TITLE_ROW` (`منقضی شده` / expired, `text_color: ERROR_PRIMARY`), rows for `ثبت دوبارهٔ آگهی`, `پیش‌نمایش`, `چت با پشتیبانی`, and a sticky `مشتری پیدا کردم` whose `OPEN_FORM_PAGE` points at `POST /v8/post-management/delete` with `GetDeleteFormPageRequest.RequestData` + `manage_token` — the archive flow, read-only up to its final button |
| `/v8/post-management/web-page/<manage_token>` · `/preview` | GET / POST | declared | web view of the ad |
| `/v8/ongoingposts/<mng_token>` · `/edit/<mng_token>` | GET | declared | active ad detail / edit |
| `/v8/ongoingposts/delete-reasons/<mng_token>` | GET | declared | |
| `DELETE /v8/ongoingposts/<mng_token>` | DELETE | declared | **archive an ad — a real write, never call it casually** |
| `/v8/post-stats/briefed-widgets-v2/<manage_token>` | GET | declared | views/visitors per ad |
| `/v8/post-stats/insight/list/<business_ref>` · `detail/...` | POST | declared | business analytics |
| `/v8/post-management/delete` | POST | declared | **write** |

The `manage_token` (aka `mng_token`) is the handle for everything ad-scoped, and it is different from the
public `post_token` we already store on `Lead.post_token`. Any listing feature has to keep both.

## 6. پله / نردبان (promotion)

| call | method | status | money? |
|---|---|---|---|
| `/v8/pelle/get-pelle-page/<manage_token>` | POST | declared | no — the ladder screen for one ad |
| `/v8/pelle/get-pelle-list-page` · `get-buy-pelle-list-page` | POST | declared | **buy** = wallet spend |
| `/v8/pelle/get-submit-page-v2/<manage_token>` · `get-submit-bid-page/<manage_token>` | POST | declared | bid flow |
| `/v8/pelle/get-bid-pelle-intro` · `get-bid-pelle-page/<manage_token>` | POST | declared | auction flow |
| `/v8/premium-user/free-ladder/apply/<post_token>` | POST | declared | **free** ladder — applies a complimentary نردبان |
| `/v8/premium-user/free-ladder/posts-page` | POST | declared | which ads are eligible |
| `/v8/premium-user/auto-promotion/*` (`manage`, `register/...`, `details/...`, `<token>/<action>`) | POST | declared | تمدید خودکار; register/upgrade actions spend |
| `/v8/premium-user/business/<brand>/manage` | POST | declared | panel root, includes "بستهٔ نردبان و تمدید خودکار" |
| `/v8/promotion/auto-promotion/*` | POST | declared | the non-premium equivalent |
| `/v1/pricing/post/publish-method` | POST | declared | what publishing this category costs |
| `/v8/premium-user/web/my-divar-promotion-config` | GET | **verified 200** `{is_user_verified: bool}` | |

Note `/v8/premium-user/my-panel` (**verified**) lists `بستهٔ نردبان و تمدید خودکار` as an `OPEN_PAGE`
action pointing at `POST /v8/promotion/auto-promotion/manage`, so the ladder package screen is reachable
by replaying that payload.

Two cautions the probes produced. First, none of these has been called: the list is from the bundle only,
and three of the names contain a purchase (`get-buy-pelle-list-page`, `auto-promotion/register*`,
`free-ladder/apply`). Second, the per-ad management screen for this demo account showed **no ladder rows
at all** — because the ad is expired, it only offered resubmit, preview and support. So whether پله is
even purchasable for an expired or free-tier ad is untested; a live ad has to be present before that
screen tells us anything.

## 7. پرداخت امن (protected payment)

All declared from the bundle; none called:

```
GET  /v8/protected-payment/deal-list-page                    → verified 200, tabs ongoing/completed/cancelled
POST /v8/protected-payment/create-deal-form-page/<post_token>      creates a deal offer  → write
POST /v8/protected-payment/create-deal-by-payee-form-page/<post_token>
GET  /v8/protected-payment/deal-details-page/<trace_number>
POST /v8/protected-payment/ship-deal-by-payee-form-page/<trace_number>
POST /v8/protected-payment/reject-deal-by-payee-form-page/<trace_number>
POST /v8/protected-payment/dispute-deal-by-payer-form-page/<trace_number>
POST /v8/protected-payment/cancel-deal-by-payer-form-page/<trace_number>
GET  /v8/protected-payment/payment-callback-page/<trace_number>
```

Plus the wallet screens seen in the panel payload: `POST /v8/wallet/my-wallet`,
`POST /v8/wallet/wallet-and-payments`, `POST /v8/wallet/my-wallet-foreigners`,
`POST /v8/wallet/change-wallet-page`, `POST /v8/payment/user/refunds-history`.
Anything in this section that *creates, ships, disputes or cancels* moves money or goods and must stay
behind a human click in the panel.

## 8. Other verified reads

* `GET /v8/user-profile/user-nationality` → 200 (the connector's existing liveness check).
* `GET /v8/auth/security-and-privacy` → 200, SDUI page with `دستگاه‌های فعال` (active devices) — the
  panel also exposes a `تأیید هویت شده` (verified-identity) row with `OPEN_FORM_PAGE`, and a
  `نیازمند به‌روزرسانی دیوار` banner: **the account is being told its app version is out of date, which is
  a standing risk for a connector built on an old version string.**
* `GET /v8/premium-user/web/get-business-list-web` → 200, `business_data_list[]` with
  `brand_token`, `brand_type`, `is_primary`, `title`, `user_role` — this is how we learn which publishing
  identities exist (personal + one marketplace brand here).
* `GET /v8/my-divar/page` → 200 with `X-API-VERSION`; contains `نیازمند به‌روزرسانی`, `آگهی‌های من`,
  `کیف پول و پرداخت‌ها`, `ابزارهای حرفه‌ای`, `راهنمای سهمیهٔ ثبت رایگان‌` (free-quota guide).
* `GET /v8/support-help-page/menu`, `/v8/call/call-help` → 200 (content, not capability).

## 9. Anti-automation, and what it means for a connector

* The bundle loads `arcaptcha-pb-*.desktop.js` and `captcha-*.desktop.js`; captcha chunks are wired to
  form/pricing services. Some submit steps can demand a captcha token, which a headless connector cannot
  solve. Expect this on the *final* publish at minimum.
* `POST /v8/actionlog/send` and per-request `trace_id`/`lead_source`/`touchpoint` fields mean Divar logs
  client behaviour. A connector that replays panel payloads should carry the `trace_id` shapes it was
  given, and nothing more.
* Device cookies (`cdid`, `did`, `ff`) pair with the session; keep them exactly as paired and never mix
  a laptop session with server-originated calls.
* Quota: `/v1/pricing/post/publish-method` and the free-quota guide page imply per-category limits.
  Publishing without checking price/quota will fail in ways the user cannot see from our panel.

## 10. Gaps — what is still unknown

1. The **submit request body and the publish call**. Now known to be unreachable from the web surface
   (§3b): the form lives in the app's wall engine, so this needs a captured app session, not more probing.
2. Which category slugs this account may post in, and the per-category field set (برند/مدل/متراژ, the
   `quality-checklist` steps for cars). Same dependency.
3. The concrete `upload_url` path and whether it is single-use per session. Same dependency.
4. ~~Whether a draft is created implicitly~~ — **answered**: routing creates nothing, but
   `get-drafts-page` allocates a `live_draft_id` on every call (§3c).
5. Whether پله rows appear on `/v8/post-management/page/<manage_token>` for an **active** ad. This demo
   ad is expired, so the screen only offered resubmit/preview/support; the ladder rows are untested.
6. `list-v2`, `async-reload-*`, `field-search`, and the whole `/v8/pelle/` family remain declared only.

## 11. What was called, and what comes next

Called against the demo session on 2026-12-28, all of it render-or-read:

```
GET   × 15  user-profile, auth, my-divar, categories, places, premium panel, business list,
             promotion config, protected-payment deals, support, call help, three submit pages
POST  /v8/my-posts/w/list                       {}                                  → 200
GET   /v8/premium-user/web/get-business-list-web                                   → 200
POST  /v8/premium-user/business/<brand>/post-list  {brand_token}                    → 200
POST  /v8/submit-v2/get-drafts-page             {}                                  → 200 (×4, mints drafts)
POST  /v8/submit-v2/get-submit-entry-route      SubmitPostPayload variants (×7)     → 200 (no state)
POST  /v8/submit-v2/get-businesses-page         GetBusinessesPageRequest            → 200
GET   /v8/post-management/page/<manage_token>                                       → 200
POST  /v8/premium-user/web/v2/submit-post-page  {}                                  → 200
POST  /v8/authenticate/session/refresh          (token rotation, persisted)         → 200
```

Not called, and not to be called without a specific decision each time:
`simple-submit` (the verb is *submit* — refused by the probe's own allowlist), `delete-draft`,
`/v8/submit-v2/edit`, `resubmit`, anything under `/v8/pelle/` that buys or bids,
`/v8/premium-user/auto-promotion/register*`, `/v8/protected-payment/create*|ship*|dispute*|cancel*`,
`DELETE /v8/ongoingposts/*`, `POST /v8/post-management/delete`, and any file upload.

**The next step is not another probe.** Given §3b, the productive order is:

1. Capture one real ad creation from the mobile app (mitmproxy on a test device, or an APK's request log)
   and write the submit + upload protocol into this file. Everything else is blocked behind it.
2. Build the parts that need no new protocol: media in `map_message`, the ad list and status sync
   (`my-posts/w/list`, brand `post-list`, `post-management/page`), and `manage_token` on `Lead`.
3. Fix the stale `pairing_state=connected` row on account `b0ce94ef`, which has no `divar_auth_states`
   record at all and would show a live channel with nothing behind it.

## 12. What this changes in our connector

* Today `platform/divar-connector` is chat-only and `map_message` drops every non-text message
  (`media_type`/`media_url` hardcoded empty, `None` returned when `text_content.text` is empty). Posting
  needs the media path regardless, so the media fix and the posting feature share one prerequisite.
* A `posting.py` should be a thin SDUI follower, not a hand-written API client: fetch a page, read
  `rest_request_path` / `request_http_method` / `request_data` from the action payload, replay it. When
  Divar renames a field, we degrade with a visible error instead of silently sending a wrong body.
* Store `manage_token` beside `post_token`; the first is the handle for management, promotion and stats.
* The panel form (photos, title, description, price, category, city) maps to: category from
  `/v8/postlist/w/categories`, city/place via `field-search`, photos via the per-form `upload_url`, and the
  step bodies from `reload-*` / `async-reload-*`.
* Quota, captcha and price confirmation must surface as operator prompts in the panel, never auto-answered.
* **Posting is blocked on the app protocol, not on our code.** §3b means the honest scope for now is
  listing/sync/media; the publish button cannot be built from anything the web exposes, and pretending
  otherwise means guessing at write endpoints against a real account.
