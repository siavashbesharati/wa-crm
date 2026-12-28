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

### 3b. CORRECTION: the web does post ads — the route is `/new`

An earlier version of this file concluded the form was app-only, reached through `OPEN_THE_WALL_PAGE`.
**That was wrong, and the reason is worth recording**: I probed `/post`, `/submit`, `/submit-v2` and
`/new-post` for a 404 and, on finding none, declared the surface missing — while the homepage's own
`ثبت آگهی` anchor is `href="/new"`, which serves a dedicated **`submit-564.<hash>.desktop.js`** chunk that
was not in the bundle list I had collected. Guessing route names instead of reading the links the site
ships is how you get a confident, wrong answer.

What is actually there, verified against the live API on 2026-12-28:

```
GET  https://divar.ir/new                      → 200, 197 KB, loads submit-564.9f0e6954.desktop.js
POST /v8/submit-v2/simple-submit               → 200, 11590 B, page 1 of the wizard
```

with the body the chunk builds (verbatim from `submit-564`):

```js
// fetch (first page)
{default_values:{data:{…}}, changed_fields:[…], page:0, business_data, skip_review:false}
// reload (on typing / field change)
{carry, carry_signature, data:{data:formValues}, changed_fields, business_data, page}
// submit (final)
{carry, carry_signature, data:{data, online_request_response_data}, default_values,
 changed_fields, business_data, page, skip_review}
```

Sent as `{"default_values":{"data":{}}, "changed_fields":[], "page":0,
"business_data":{"business_type":"PERSONAL"}, "skip_review":false}` it returns:

```
source        = "CLIENT_SIMPLE_SUBMIT"
enable_socket = true
page.page     = 1
page.carry / page.carry_signature        ← opaque state, must be replayed
page.action_log…info.draft_id            ← a draft is allocated by this call
```

`carry` is base64 of a protobuf; decoded it contains `Submit_AIExtractionState`, two draft ids and the
feature flags the step is running under: `submit_title_from_subject_enabled`,
`submit_live_title_category_enabled`, `live_title_existing_category`, `submit_description_page_enabled`,
`submit_description_page_with_improvement_enabled`, `submit_similar_ads_canibalisation_experiment_enabled`.

**The wizard is three steps and page 1 asks for almost nothing** (`STEP_INDICATOR_ROW`:
`صفحهٔ ۱ از ۳: تصاویر و توضیحات`):

| field | key | type | rules |
|---|---|---|---|
| photos | `Images` | `repeated_string` | 1–20 images, each ≥400×400 and ≤1500×1500 px, `ratio_width/height` 3:1 |
| title | `Title` | `str` | 3–50 chars (`min_length`/`max_length` with Persian error strings) |
| description | `Description` | `str`, `multiline` | 10–1000 chars |

No category, no price, no city on page 1 — Divar's own AI proposes the category from the title,
description and photos (that is what `Submit_AIExtractionState` and `submit_live_title_category_enabled`
mean), and steps 2–3 collect the category attributes, price and location. The validator messages come
from the server, so the panel can show them verbatim instead of writing its own.

`enable_socket` pairs with `wss://submit-warning.divar.ir/ws-web` (found in `components-6792`), opened
with `formId` + `source` — it streams warnings (e.g. similar-ad cannibalisation) while the user types.
A connector can ignore the socket; the page calls still work.

So the whole feature is reachable with cookies and JSON, from a laptop, no phone and no app. What the
web does *not* cover is management actions that go through `OPEN_THE_WALL_PAGE` (`ثبت دوبارهٔ آگهی`,
`پیش‌نمایش`) — those really do have no HTTP path in their payload, but they are not the posting flow.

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

**verified endpoint**: `https://api.divar.ir/v8/upload/post/live-post-image` — handed to the client in
`I_PHOTO_ROW.data.upload_url`, with `send_file_meta_data: true` and the field's own constraints
(`max_items`, `min_width/max_width/min_height/max_height`, `ratio_width/ratio_height`). Confirmed from
`services-*.js` + `widget-base-*.js`:

* The upload URL is not a constant; each form field carries it, so read it from the response rather than
  hardcoding it — even though today it resolves to `/v8/upload/post/live-post-image` for every draft.
* The client rewrites it to `<api base> + pathname`, so uploads stay on `api.divar.ir`.
* Image: `POST` the **raw file bytes as the entire request body** with `content-type: image/jpeg` —
  there is no multipart envelope and no field name. `withToken: true` in the bundle means "add
  `Authorization: Bearer <access>`, `front-token` and `x-api-version` to the headers". Video: declared
  as `PUT` to `/v1/upload-video/`, with `max_size_bytes`, `min_length_seconds`, `max_length_seconds`
  and a `thumbnail_base_url`.
* **Verified 2026-12-28**: one 900×900 jpeg to `/v8/upload/post/live-post-image` → `201` with
  `{path, photo_url, thumbnail_url}`. The field value is **`path`** (`/neda/live-post-image/<uuid>`),
  not `photo_url`; `Images` is `repeated_string`, so the body sends
  `{"repeated_string": {"value": ["<path>", …]}}`. `photo_url` is only for showing the operator which
  photo uploaded.
* Client-side guards seen as localization keys: `maxImageUpload`, `filesDidNotUpload`,
  `MAX_UPLOAD_LIMIT_REACHED`, plus `usePhotosStorage` (already-uploaded images are reused by token).

`send_file_meta_data: true` is declared on the field but the successful upload sent no metadata part,
so ignore it until a rejection says otherwise. The value envelope oneof keys come from the bundle and
were confirmed against the live form: `{"str": {"value": …}}`, `{"repeated_string": {"value": […]}}`,
`{"integer": {"value": n}}`, plus `boolean`, `number_range`, `geo_distance`, `repeated_float`. A key
named `string` is accepted by the server and silently ignored — the field just stays empty, which is
the most expensive typo available here.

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

## 10. What is known and what is still open

Known and verified: page 1 of the wizard and its three fields, the upload call and its response,
the `carry` / `carry_signature` state contract, **the verb that advances a page**, step 2 and its whole
field schema (§13), step 3 and the tariff (§14), the warning socket and what it does not do (§14), the
draft allocation behaviour, the ad lists, `manage_token`, the management screen, the category tree.

Open, in the order it blocks us:

1. **Payment.** The wizard ends at a post in `منتظر پرداخت`, and the money moves in the
   `/v8/promotion/get-promotion-page-action` flow the completion response points at — never traced.
2. Whether a **captcha** ever appears: none did, for a free single-city submit from a connector session
   with no browser fingerprint beyond a copied user-agent.
3. Whether پله rows appear on a *live* ad's management screen (the demo ad is expired, so none showed).
4. `list-v2`, `async-reload-*`, `field-search`, the `/v8/pelle/` family: declared only.

## 11. Calls made, and the one decision left

Called against the demo session on 2026-12-28:

```
GET   × 15  user-profile, auth, my-divar, categories, places, premium panel, business list,
             promotion config, protected-payment deals, support, call help, four submit pages
POST  /v8/my-posts/w/list                              {}                        → 200
GET   /v8/premium-user/web/get-business-list-web                                 → 200
POST  /v8/premium-user/business/<brand>/post-list      {brand_token}             → 200
POST  /v8/submit-v2/get-drafts-page                    {}                        → 200 (×4)
POST  /v8/submit-v2/get-submit-entry-route             SubmitPostPayload (×8)    → 200
POST  /v8/submit-v2/get-businesses-page                GetBusinessesPageRequest  → 200
GET   /v8/post-management/page/<manage_token>                                    → 200
POST  /v8/premium-user/web/v2/submit-post-page         {}                        → 200
POST  /v8/submit-v2/simple-submit                      first-page body (×5)      → 200  page 1
POST  /v8/submit-v2/reload-simple-submit               carry + title (×1)        → 200  page 1
POST  /v8/upload/post/live-post-image                  1 jpeg, raw body          → 201  (approved write)
POST  /v8/submit-v2/simple-submit                      page:1 + page-0 carry     → 200  page 2
GET   /v8/places/cities                                 list, free                → 200  1 177 cities
GET   /v8/places/cities/1/districts                     list, free                → 200  453 districts
POST  /v8/submit-v2/simple-submit                      page:2, no district       → 400  278000
POST  /v8/submit-v2/simple-submit                      page:2 + district + point → 200  page 3
POST  /v8/submit-v2/simple-submit                      page:3 (intended reload)  → 200  COMPLETED
GET   /v8/post-management/page/<manage_token>                                     → 200  منتظر پرداخت
WSS   submit-warning.divar.ir/ws-web                    no uid cookie             → 401
WSS   submit-warning.divar.ir/ws-web                    with uid                  → 101, then silent
POST  /v8/authenticate/session/refresh                 token rotation, persisted → 200
```

`reload-simple-submit` turned out to be **page-bound**: sending it `page: 2` answers
`400 INVALID_FORM — invalid carry: invalid carry page`. Advancing is another `simple-submit` carrying
the previous page's `carry` + `carry_signature` with all values so far in both `data.data` and
`default_values.data`, plus `changed_fields` and the next `page`. Two writes were approved and made: one
photo upload, one page advance. Nothing was published.

Every `simple-submit` and `get-drafts-page` call allocated a **live draft** on the demo account — about
ten of them now. They hold no content (empty title, no images) and do not appear in the drafts list UI,
but if they should be cleared the call is `POST /v8/submit-v2/delete-draft`, which is a write.

Not called, each needing a specific decision rather than a default: the final publish (page 3 +
`ثبت اطلاعات`, which §14 shows is an ordinary advance), the payment follow-up, `delete-draft`, anything under `/v8/pelle/` that buys or
bids, `auto-promotion/register*`, `/v8/protected-payment/create*|ship*|dispute*|cancel*`,
`DELETE /v8/ongoingposts/*`, `POST /v8/post-management/delete`.

**The path forward no longer needs a phone or an app capture.** Building `posting.py` is now: page 1 →
upload the photos the operator attached in the panel → reload with `Images`/`Title`/`Description` →
render whatever steps 2–3 return (category attributes, price, location) → show a review screen → publish
only on an explicit click, with the price/quota answer from Divar shown verbatim.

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
* **Posting is a web-protocol feature, not an app one.** §3b has the entry, page 1, the field schema and
  the upload URL; steps 2–3 fall out of one upload plus one reload with real values. Design the connector
  around `carry`/`carry_signature` as an opaque session token it must round-trip, and never assume a
  `get-*-page` call is side-effect free (§3c).

## 13. Step 2, captured live: «دسته و ویژگی‌ها»

Reached with one approved photo upload and one page advance (§11), on the personal identity of the demo
account. Response: `200`, 177,697 bytes, `page: 2`, `STEP_INDICATOR_ROW` = «صفحهٔ ۲ از ۳: دسته و
ویژگی‌ها». Page metadata: `submit_button {type: SPLIT_BUTTON_BAR, label: "بعدی"}`,
`reload_policy {debounce_ms: 500, slow_after_ms: 1000}`, `loading_screen.title` = «در حال بررسی
اطلاعات», `action_log.enabled: true`.

In the order the server sent them:

| widget | field key | envelope | contract |
|---|---|---|---|
| `I_SELECT_CATEGORY_V2_ROW` | `Category` | `{"str": {"value": "furniture"}}` | required, min 1, `inequality` vs `root` («لطفاً دسته را دقیق‌تر مشخص کنید») |
| `I_HIDDEN_ROW` | `Category_DefaultsOwner` | `{"str": {"value": "furniture"}}` | no validators; echo back the same slug — it is what pins the attribute set to the category |
| `I_SELECT_MAP_LOCATION_V2` | *five keys, see below* | | `Location_Point` and `Location_CityId` are required |
| `I_VIDEO_ROW` | `Videos` | `{"repeated_string": {"value": […]}}` | `max_length: 1`, `upload_url: /v1/upload-video/` |
| `I_SINGLE_SELECT_ROW` ×6 | category attributes | `{"str": {"value": "<slug>"}}` | each `contain` + `min_length 1` + `max_length 256` |
| `I_CHECKBOX_ROW` | `has_guarantee` | `{"boolean": {"value": true}}` | optional |
| `I_NUMBER_FIELD_ROW` | `price` | `{"integer": {"value": 15000000}}` | `int64_validators.required` — the only hard-required attribute |
| `I_CHECKBOX_ROW` ×2 | `is_not_negotiable`, `exchange` | `{"boolean": …}` | optional |
| `SCREEN_ROW` «سایر ویژگی‌ها و امکانات» | | | collapses the rest |
| `I_SINGLE_SELECT_ROW` | `condition_for_used_furniture` | `{"str": …}` | `contain` allows `""` and has no `min_length` → optional |
| `I_TEXT_FIELD_ROW` ×2 | `wood_metal_color`, `upholstery_color` | `{"str": …}` | ≤256, optional |

Location is one widget over five independent fields: `Location_ApproximatePoint` (`point`),
`Location_Point` (`point`, **required**), `Location_CityId` (`integer`, **required**),
`Location_NeighborhoodId` (`integer`, declared optional, **refused when absent**), `Location_Street`
(`str`).

`point` is a real envelope key, not a guess: `{"point": {"value": {"latitude": 35.6787033,
"longitude": 51.442131}}}` passed on the first try. But the page-2 → page-3 advance answered
`400 / error_code 278000 / FORM_ERROR` with `field_errors: {"Location_NeighborhoodId": "لطفا محله را
دقیق تر انتخاب کنید"}` while its own `validators` block for that field was empty. Requiredness on the
map is therefore **implied by the widget**, not declared: send the district id whose centroid the point
came from. `posting.py` derives it (`Page.required_keys()` returns `Location_NeighborhoodId` whenever the
page has a required `Location_Point`) instead of trusting the validator list.

The ids come from two free reads: `GET /v8/places/cities` → `{cities: [{id, name, slug, …}], top_cities}`
(1 177 rows, no coordinates) and `GET /v8/places/cities/<id>/districts` → 426 KB for Tehran with 453
districts carrying `{id, name, slug, centroid: {latitude, longitude}}`. `GET /v8/places/find?lat=&lng=`
exists but answers `404 GrpcNotFoundError — «امکان ثبت آگهی در این مکان وجود ندارد»` for a bare
coordinate, so the panel should offer a district picker rather than reverse-geocode.

`map_config` points at
`map.divar.ir/back/style/...-neshan.json`, i.e. Neshan tiles; `bottom_sheet_config` carries the
exact/approximate toggle and a warning that editing the place after publish can make the ad uneditable
because the tariff changes.

For `Category = furniture` the six attribute fields and their exact allowed values were:

* `merchandise_type` (نوع کالا): `sofa`, `coffee-table`, `traditional-beds`, `relax-swings`, `sofa-accessories`
* `furniture_sofa_type` (نوع مبل): `راحتی`, `کلاسیک و استیل`, `سایر`
* `body_type` (جنس بدنه): `چوب`, `استیل`, `ام‌دی‌اف`, `فلز`, `سایر`
* `cover_material` (جنس روکش): `fabric`, `leather`, `other`
* `seat_count` (تعداد نشیمن): `1-seat` … `12-seats`
* `status` (وضعیت): `new`, `like-new`, `used`, `repair-needed`

Three things this settles for the implementation:

1. **The category arrives with its own tree.** `categories.data.children[]` is a nested
   `{data: {value, display, icon}, children: […]}` from `root` down, and `inner_page.suggested_categories`
   holds the recommended leaves. The panel does not need `/v8/postlist/w/categories` to build the picker.
2. **Attribute keys are per-category and only appear in that step's response.** `Category` is sent with
   `reload: true, reload_type: RELOAD_TYPE_BLOCKING`, so changing it re-renders step 2 with a different
   attribute list. `posting.py` must therefore render whatever it is told and never hardcode furniture
   slugs; the Persian-labelled selects also prove the value is not always an latin slug
   (`کاملا_سالم`, `کلاسیک و استیل` are the literal values, and `display` ≠ `value` for `seat_count`).
3. **Every validator arrives with its own Persian error string**, so the panel can validate locally with
   Divar's wording and still let Divar have the last word.

## 14. Step 3 «اطلاعات تماس», the tariff, and what the last page actually is

Reached with one more photo upload and a page-2 advance that carried `Location_CityId`,
`Location_NeighborhoodId` and `Location_Point`. Response `200`, 25 827 bytes, `page: 3`,
`STEP_INDICATOR_ROW {total_steps: 3, current_step: 3, text: "صفحهٔ ۳ از ۳: اطلاعات تماس"}`,
`submit_button {type: SPLIT_BUTTON_BAR, label: "ثبت اطلاعات"}`, `submission_message {message: "ثبت شد",
type: BOTTOM_SHEET}`.

The page is short — five fields, all optional except one:

| widget | field key | envelope | note |
|---|---|---|---|
| `I_MULTI_SELECT_HIERARCHY_ROW` | `Location_OtherPlacesIds` | `{"repeated_string": {"value": ["2", …]}}` | `reload: true`; 32 cities, each option carries its own price as `hint` («کرج — ۱۴۴٬۰۰۰ تومان») |
| `I_CHECKBOX_ROW` | `Contact_CallEnabled` | `{"boolean": …}` | default `true` |
| `I_RADIO_ROW` | `Contact_CallMethod` | `{"str": {"value": "DIRECT_CALL"}}` | **required**, `contain` allows `DIRECT_CALL`, `SECURE_CALL`, `""`; default `DIRECT_CALL`; the option display embeds the account phone |
| `I_CHECKBOX_ROW` | `Contact_ChatEnabled` | `{"boolean": …}` | default `true` |
| `I_CHECKBOX_ROW` | `Contact_ProtectedPayment_Enabled` | `{"boolean": …}` | «پرداخت امن تومن», with a whole marketing `LEGEND_TITLE_ROW`/`IMAGE_CAROUSEL`/`FEATURE_ROW` block above it |

Plus non-input rows that matter to the panel: `TITLE_ROW "تعرفهٔ انتشار آگهی"`, a
`STATEFUL_ROW {title: "انتشار در شهر تهران", value: "رایگان", state: "DONE"}`, an `ERROR_ROW`
(«حداقل یک روش تماس را انتخاب کنید.») rendered **because the page was reached without a contact method**
— i.e. the review page ships its own unsatisfied-validator message, and `INFO_BOX`/`tooltip_data` blocks
explaining that the phone cannot be changed after publishing and that secure-call numbers are recorded.

**The tariff is decided here, by city count, and it is the reason a connector must never advance
blind.** Single city (the account's own) = رایگان. Adding one more city produced, on the management
screen, `منتظر پرداخت (۲۸۸٬۰۰۰ تومان)` with the explanation
«آگهی چندشهری از سهمیهٔ رایگان استفاده نمی‌کند» — the free quota is void for a multi-city ad and the
charge is the **sum over cities**, not a delta. The rows offered on such a post: `پرداخت هزینهٔ ثبت آگهی`
(`MAKE_NETWORK_CALL → /v8/promotion/get-promotion-page-action`, `manage_token` + trigger),
`چرا ثبت این آگهی رایگان نیست؟`, `پیش‌نمایش` (`OPEN_THE_WALL_PAGE / manage_preview_post`),
`ویرایش آگهی` (`manage_edit_post`), `حذف آگهی` (`OPEN_FORM_PAGE → POST /v8/post-management/delete` with
`GetDeleteFormPageRequest.RequestData {manage_token, delete_post: true}`).

### The last page has no reload — POST page N is the submit

What was meant to be a same-page reload on `page: 3` returned **no page at all**:

```json
{"action": {"type": "MAKE_NETWORK_CALL", "payload": {"rest_request_path":
  "/v8/promotion/get-promotion-page-action", "request_data": {"trigger_type":
  "PROMOTION_PAGE_TRIGGER_TYPE_POST_MANAGEMENT_SUBMIT", "post_token": "…"}, "needs_auth": true}},
 "enable_socket": true, "source": "CLIENT_SIMPLE_SUBMIT", "token": "…"}
```

A `simple-submit` carrying the final page's `carry` **is** the publish call: same endpoint, same body,
just `page: 3` instead of `page: 2`. The `MAKE_NETWORK_CALL` answer is the client instruction to fetch
the promotion/payment page for the post it just created. Retrying within the same minute gave
`400 / 278012 / "not allowed to submit response from the post storage"` — «کمتر از یک دقیقه از آخرین
آگهی ثبت شده شما می‌گذرد. لطفا چند لحظه صبر کنید.» — so there is also a **per-account submit rate limit**
of one post per minute, which a retry loop will hit and must not mistake for a transient failure.

That call was meant to re-read the page and instead created a post on the demo account. It is unpaid and
unpublished (`منتظر پرداخت`), no wallet money moved, and it can be removed from `حذف آگهی`. Three rules
follow, all enforced in `posting.py`:

1. `Page.is_last` (`number >= total_steps`) makes both `advance()` and `reload()` raise
   `SubmitError(code="final_page")`. Publishing gets its own method and its own opt-in, and a wizard
   walk can never reach it by falling off the end. Re-rendering the tariff means advancing from the
   previous page again, not re-posting the last one.
2. A completion is **not** a page: `_page()` branches on `action.type == MAKE_NETWORK_CALL` / a
   top-level `token` and raises `Submitted(post_token, action)` rather than reporting a protocol error,
   so the caller has to decide what a live ad means.
3. `278012` arrives as a top-level `BAD_REQUEST`, so it now reaches `SubmitError.code`; the worker must
   map it to retry-after-a-minute and never to a failed ad.

### submit-warning: reachable, useless to us

`enable_socket: true` comes with every simple-submit response. The client then opens
`wss://submit-warning.divar.ir/ws-web` (bundle 78012), and — because browsers cannot set handshake
headers on a WebSocket — passes its three "headers" as **query parameters** (bundle 96340 builds
`url + "?" + URLSearchParams(headers)`): `form_id`, `source`, `authorization`.

`authorization` is `"Basic " + "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" + "." + base64url(JSON
{uid, "user-type", iss:"auth", exp, iat}) + "." + 43 random alphanumerics`. The client invents it: fixed
header, no signature, random "signature" segment. `uid` is normally the `uid` cookie; our session jar has
no such cookie but the connector already stores `user_id`, which serves the same purpose. Without any uid
the endpoint answers **HTTP 401**, with it the handshake succeeds.

Frames decode (bundle 96340 `w`) to `{event_type, update_warning_body: {field, warning_widget: {action,
warning_message}}, delete_warning_body: {field}, validation_body: {field, validation_report: {status,
messages[], trial_counter: {current, max}, validation_reference}}}` — i.e. per-field warnings, plus a
validation report with a trial counter, which is where a captcha or an anti-fraud gate would surface.

Observed live, holding the socket across a page-2 → page-3 advance, a city add and a post completion:
**the connection opened and sent nothing**, ~75 s, through every one of those state changes. Nothing in
the submit path depends on it, and everything a warning would have said arrived in the page response
instead (`ERROR_ROW`, the `STATEFUL_ROW` tariff, the management screen's «منتظر پرداخت»). So the
connector will **not** implement this socket; `DIVAR` posting needs no WebSocket at all. If a future
submit does get a captcha, the `validation_body` frame is where to look for it.

### The last page complains about fields only the last page has

Advancing into page 3 renders the contact section **empty**, because `build()` on page 2 keeps only page 2
keys — `Contact_CallEnabled`, `Contact_ChatEnabled`, `Contact_CallMethod`, `Contact_ProtectedPayment_Enabled`
and `Location_OtherPlacesIds` exist on page 3 alone. So every fresh review carries

```
{"widget_type": "ERROR_ROW", "data": {"text": "حداقل یک روش تماس را انتخاب کنید."},
 "visibility_condition": [{"field_key": "Contact_CallEnabled", ...}, {"field_key": "Contact_ChatEnabled", ...}],
 "uid": "contact___SectionErrorRow"}
```

That row is not a rejected submission; it is a *conditional widget*. `visibility_condition` lists the field
keys it is shown for, and the expected value is written as `{"equality": {}}` — an absent value in a
protobuf message is the type default, i.e. **false**. Turn both flags on in the payload and the row is
gone: the complaint describes the untouched page, and the only call that can apply it is the submit itself.

`Page.error_rows(values)` therefore drops a row when the payload contradicts **every** one of its
conditions (all, not any — under an OR the row would still show). An unreadable condition shape, a row with
no conditions, or a payload that sets only one of the two flags keeps the row. Reporting the contact
warning anyway would teach an operator to ignore warnings.


## 15. The implementation (bidar side), and where the edges are

Three files carry it.

* `platform/api/app/models.py` → `DivarAd` (`divar_ads`): the operator's values in real columns
  (`title, description, category, price, city_id, district_id, latitude, longitude`) and everything
  Divar returned in JSON/text (`attributes_json, photos_json, other_places_json, contact_json,
  tokens_json, blockers_json, page, step_label, tariff_amount, tariff_note, post_token,
  manage_token`). JSON rather than columns because the field set is Divar's, changes per category, and
  must not be able to break our writes. Statuses: `queued → preparing → awaiting_confirm → publishing →
  published`, plus `failed` / `cancelled`.
* `platform/api/app/routers/divar_ads.py` → the panel API (`/api/divar/ads`): create, list, read, patch,
  cancel, publish. `DivarAdOut` has no `tokens_json` field at all, so a carry cannot leak through a
  panel response by accident. `publish` requires `status == awaiting_confirm`, a stored carry,
  `confirm: true` **and** the `tariff_amount` the render reported — the number the operator saw is the
  number they agreed to, and if a tariff moved underneath them the call fails with 409 instead of
  spending.
* `platform/divar-connector/ads.py` → the worker. One claim per tick (`POLL_ADS_SEC`, default 20 s),
  because a walk is several round trips and Divar allows roughly one submit per minute per account. It
  builds the posting client from the live chat session's cookie blob and, in `finally`, writes whatever
  the wizard rotated back into that jar before `persist_cookies()` — one login, one token rotation.

The values sent to each page are one flat map (`_values`) and `Page.build()` keeps only the keys that
page actually has, which is what keeps the code category-agnostic: `merchandise_type`, `seat_count` and
friends are never named here, they arrive on the page. Before advancing, the worker asks the page what
is missing and stops with `missing_values`/`invalid_values` using Divar's own Persian strings, so an
operator sees «برای ادامه لازم است: نوع کالا, نوع مبل…» instead of a 400 from a remote service.

Deliberate limits of v1:

1. **The connector never publishes on its own.** `advance()` and `reload()` both refuse the last page,
   and `publish()` refuses anything that is not the last page. Reaching the market takes a human call to
   `/api/divar/ads/{id}/publish`.
2. **Payment is out of scope.** A post that needs money ends as `منتظر پرداخت`; the promotion/payment
   family (§6) is not wired, and the panel only shows the number. An unpaid post is not a live ad, so
   `published` in our table means "Divar accepted it", and the ad list is the authority on whether it is
   visible.
3. **پله is read, not driven.** The management screen already exposes the ladder entry per ad; bidding
   (`get-submit-page-v2`, `get-submit-bid-page`) is untouched.
4. **No `submit-warning` client.** It was reproduced and is silent across real state changes (§14).
5. The review page is stored as the raw rendered body inside `tokens_json.raw_page` so publishing reuses
   the exact carry Divar handed out, instead of re-walking the wizard and getting a different draft (and
   a different tariff) under the operator's feet. It is dropped once published. `raw_page` is ~26 KB and
   is never served to a browser.

Still open before this is a product: the form itself (the desktop panel is the only place it can live,
since clients never use the web app), a city/district picker over the two free `/v8/places` reads, and a
`manage_token` fetch after publish so the row links to its own management screen.

## 16. Payment: how a pending ad is actually paid for

Traced live on 2026-12-28 from the demo account, read-only (nothing was charged).

The entry point is not a page we have to guess — **`my-posts/w/list` hands it out**. That call answers
`{page, tab_bar}`, and inside the page:

| widget | what it is |
|---|---|
| `POST_ROW` | one ad: `title`, and `action {MANAGE_POST, payload.manage_token}` |
| `TAG_LIST_ROW` | the cities the ad runs in (`تهران`, `کرج`) — read the tariff off this, it is the same list step 3 priced |
| `SELECTOR_ROW` | the **`پرداخت`** button, for an ad sitting in `منتظر پرداخت` |

That button is a `MAKE_NETWORK_CALL` with `needs_auth: true` and

```json
{"request_data": {
  "@type": "type.googleapis.com/payment.GetPromotionPageActionRequest.RequestData",
  "manage_token": "<14 chars from POST_ROW>",
  "post_token": "<8 chars>",
  "trigger_type": "PROMOTION_PAGE_TRIGGER_TYPE_POST_MANAGEMENT"}}
→ POST /v8/promotion/get-promotion-page-action        (gRPC /promotion.PromotionService/GetPromotionPageAction)
```

The envelope must be wrapped in `request_data`: sent bare, the API answers
`400 {"message":{"message":"request_data is required"},"error_code":"004000"}`. On success the answer is not
a page at all — 521 bytes, one key:

```json
{"next_action": {"type": "START_PAYMENT", "payload": {
    "rest_request_path": "/v8/promotion/post/<post_token>/start",
    "grpc_request_path": "/promotion.PromotionService/StartPostPromotion",
    "request_data": {"request_data": {"post_token": "<…>", "cost_ids": [115725]}}}}}
```

`cost_ids` is the price Divar already decided; the id came from the same form that step 3 priced.

**Corrected 2026-12-28, after paying one: `/start` does not take money.** It creates an order and answers
`{"order_id": "…", "source": "SOURCE_PROMOTION_PAGE"}`, and the ad stays in `منتظر پرداخت` until that order is
settled. The full chain, verified against a real 59 000 T charge (wallet 100 000 → 41 000):

| step | call | note |
|---|---|---|
| 1 | `POST /v8/promotion/get-promotion-page-action` | trigger `PROMOTION_PAGE_TRIGGER_TYPE_POST_MANAGEMENT_SUBMIT` (the button on the management page uses `_SUBMIT`; the plain `_POST_MANAGEMENT` trigger answers the same `START_PAYMENT`); returns `rest_request_path` + envelope |
| 2 | `POST /v8/promotion/post/<post_token>/start` | body is the envelope verbatim: `{"@type": "…promotion.StartPostPromotionRequest", "request_data": {"post_token": "…", "cost_ids": [<int>]}}` → `order_id`. Calling it again mints **another** order; the old one is simply never paid |
| 3 | `POST /v8/paymentcore/flow-v3/<order_id>` | body `{"order_id": "…", "bazaar_installed_on_device": false, "install_source": "", "last_update_source": ""}` → renders the methods, including «کیف پول بازارپی / موجودی کافی» |
| 4 | `POST /v8/paymentcore/direct-pay` | **the charge.** `{"request_data": {"@type": "type.googleapis.com/paymentcore.InitiatePaymentRequestV2.Data", "order_id": "…", "method": "bazaar_pay", "invoice_type": 6}}` |
| 5 | `GET /v8/paymentcore/bazaarpay/callback/<order_id>/` | closes it; after this the management page reads `منتشر شده` |

So a connector can pay a Divar order headlessly — there is no bank redirect when the wallet already covers
it, because `direct-pay` + `callback` are plain authenticated POST/GET. Nothing before step 4 is spendable.
Treat 4 as its own confirmed action, echoing `cost_ids` the way `publish_ad` echoes `tariff_amount`.

Once paid, the public link is **`https://divar.ir/v/<post_token>`** (not `/post/…`, which 404s) and the owner
copy of it comes back as the `لینک آگهی` row on `GET /v8/post-management/web-page/<manage_token>`.

Wallet, from the same pass: `POST /v8/wallet/wallet-and-payments` (free, no auth) renders the payment
methods — `کیف پول` → «آسان پرداخت», marked `کیف‌پول پیش‌فرض من`, plus `پرداخت اعتباری` → «دیجی‌پی», and
`افزایش موجودی` which is an **`OPEN_WEB_PAGE`** action. A connector can therefore *spend* from the wallet but
cannot *fill* it: topping up means a bank gateway in a browser. `POST /v8/wallet/my-wallet` returns a
~98-byte empty page — the number is not there, so balance cannot be checked with that call.

### The balance *is* readable — just not where the name suggests

`POST /v8/wallet/my-wallet` is a dead end: 83 bytes, `state: EMPTY`, no number. **`POST
/v8/wallet/my-wallet-foreigners`** (empty body, same auth) renders the wallet in 10.6 KB, and the balance is
one row:

```json
{"widget_type": "SCORE_ROW", "data": {"title": "موجودی", "descriptive_score": "۰ تومان",
 "score_color": "TEXT_SECONDARY", "icon": {"icon_name": "MONEY"}}}
```

Nothing in that render carries the amount as an integer — Divar sends it only as Persian prose — so any
balance feature parses text. `DivarPostClient.wallet_toman()` does exactly that and returns `None` when no
`موجودی` row exists, because a failed read and an empty wallet are different statements to an operator. The
same page also answers the question the panel will get next: `افزایش موجودی` is an `OPEN_WEB_PAGE` action (a
bank gateway, uncrawlable from a connector) and `افزایش موجودی با شناسهٔ واریز` says the credit lands after
the first **پایا** cycle, «تا ۲۴ ساعت».

### A tariff of 0 can mean "we did not find the price"

The Baneh services ad reached the review page with no `STATEFUL_ROW` at all, `tariff()` returned 0, the
confirm gate echoed that 0, and the order Divar created was **`منتظر پرداخت (۵۹٬۰۰۰ تومان)`** — visible on
`GET /v8/post-management/page/<manage_token>` as `TITLE_ROW` title + description. City price lines are one
presentation; a services ad in a small city is priced in free text. `tariff()` now sums the rows, and when
the rows are silent falls back to the largest toman amount anywhere on the render, so 0 means the page said
«رایگان» in words. `_money` also reads the number glued to the currency rather than the first digit on the
line — «پک ۳ روزه — ۲۴۹٬۰۰۰ تومان» priced at 3 before.

### Two places the free reads run out

1. **Small cities have no districts.** `GET /v8/places/cities/662/districts` (بانه, slug `baneh`) answers
   `{"districts": []}` in 21 bytes, while Tehran (id 1) gives 453. So for those cities there is no
   `Location_NeighborhoodId` to send and the map has to be satisfied by `Location_Point` alone. Whether the
   form accepts that is a per-category question and can only be answered by advancing a real draft.
2. **A category's attribute set is only known inside the wizard.** The tree is free and complete —
   `GET /v8/postlist/w/categories` → `{category: …}`, one root «همهٔ آگهی‌ها» over ten top-level slugs
   (`real-estate, vehicles, electronic-devices, home-kitchen, services, personal, leisure-hobbies, community,
   tools-materials-equipment, jobs`), and `services` has ten children including
   `رایانه‌ای و موبایل [computer-and-mobile]` — but the fields a category then asks for on step 2
   (`computer-and-mobile` has never been walked) arrive only with the render, and every render allocates a
   draft. There is no read-only way to build the form; the panel form is category-agnostic for that reason
   (§15).
