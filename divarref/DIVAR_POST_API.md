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
field schema (§13), the draft allocation behaviour, the ad lists, `manage_token`, the management screen,
the category tree.

Open, in the order it blocks us:

1. **Step 3, the review screen.** Reaching it means satisfying every step-2 validator — a category,
   a location point and city, the required attributes and a price — on a real draft. Nothing about it is
   guessed yet, and it is where the captcha and the price/quota answer are expected to appear.
2. **The publish call itself.** The same endpoint with the final page index, per the bundle; untested.
   This is the one call that makes an ad live and can spend wallet money.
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

Not called, each needing a specific decision rather than a default: the step 3 reload with real
values, the final publish, `delete-draft`, anything under `/v8/pelle/` that buys or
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

Location is one widget over five independent fields: `Location_ApproximatePoint` (`point`), `Location_Point`
(`point`, **required**), `Location_CityId` (`integer`, **required**, «پس از ثبت، شهر آگهی قابل ویرایش
نیست»), `Location_NeighborhoodId` (`integer`), `Location_Street` (`str`). `map_config` points at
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
