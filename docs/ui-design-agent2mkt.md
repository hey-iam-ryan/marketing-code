# UI design: AI Marketing Department dashboard (Agent2Mkt prototype)

| Item | Value |
|---|---|
| Version | 0.2 (draft for the Director to approve) |
| Updated | 2026-11-13 |
| Replaces | `hermes-marketing-ui-design.md` (v0.1, which assumed "one agent per Hermes profile") |
| Scope | Design and prototype only; no UI or backend code is on the current roadmap |
| Related | `docs/requirements.md` (YC-08, YC-12, YC-13), `docs/design-phong-marketing-ai.md` (sections 3, 4, 6, 10), `services/ops/` |

This document specifies the Agent2Mkt web dashboard, using the **Biết Thêm** channel project as the
first customer. The pipeline and approval mechanics follow the code that exists today; the pages the
project does not have yet come from YC-13. All data in the prototype is sample data.

**Source labels** used in every table below:

| Label | Meaning |
|---|---|
| **[Main]** | Already on `main` |
| **[PR]** | Written, in an unmerged PR (#124 approval buttons, #125 Dispatcher) |
| **[To build]** | Not in the code yet; the UI needs it before going live |
| **[Verify]** | Depends on behavior that has not been confirmed |

---

## 1. Purpose

A web page that lets the operator see and steer the content pipeline without reading logs. The UI
answers five questions, in priority order:

1. What is **waiting for my approval**?
2. What is **failing or stuck**, at which step, and why?
3. Which **step** is each piece of content at?
4. How many **free model calls** are left today, and is the cap close?
5. What was **published**, where, and with what result?

Telegram stays the primary channel. The UI does not replace it; it is a second door onto the same data.

## 2. Principles (not changeable by configuration)

1. **Nothing is published without a human approval.** Only the Publisher (code) publishes, and only
   an approved package whose hash still matches. No AI, Hermes included, is on the publish path. The
   UI shows this rule as a locked line with **no toggle**.
2. **Two approvals:** the script before rendering, the package before publishing.
3. **One source of truth per kind of data.** The UI reads and writes only through existing sources
   (section 9). It never keeps its own copy of the Kanban, campaigns or approval decisions.
4. **Status is never color alone:** always a dot, a color and a text label.
5. **Internet content is data, not instructions:** trends, sources and comments render as plain text,
   never as HTML.
6. Flat, calm, dense enough to scan. No gradients, shadows or decorative emoji. The 🔴 marker is kept
   only where the system already writes it into card errors.

## 3. The system the UI reflects

The UI shows **roles and steps**, not independent agents. There is exactly **one** Hermes.

| Component | What it is | Job | Status |
|---|---|---|---|
| Department head | Hermes, model role `manager` | Takes Telegram commands, creates and edits cards, answers | [Main] |
| Trend Scout, Strategist | Planner (code) + role `cheap` | Detects trends, weekly plan, creates cards | [Main] `services/ops/planner/` |
| Copywriter | Dispatcher text step, role `writer-vn` | Scene-by-scene script (YAML) | [PR] |
| Brand Guard | Role `reviewer`, **different vendor** from the writer | Scores the script against the Channel Bible | [Main] `content/`, called from the Dispatcher [PR] |
| Motion | Role `motion` | Designs the HTML composition | [To build] not wired into the Dispatcher |
| Video Factory | Code, container without network | TTS and rendering | [Main] skeleton; TTS engine waits on T008 |
| Social Editor | Role `cheap` | Captions per platform | [Main] `content/captions.py` |
| Analyst | Code + role `cheap` (one call per week) | Metrics, lesson proposals | [Main] `services/ops/analyst/` |
| Dispatcher | Code, SQLite | Runs the steps in order, sends approval requests | [PR] |
| Publisher | Code, SQLite | Publishes to YouTube, Telegram Channel, X (Web Intent) | [Main] `ops_queue.py` |

Model roles and fallback chains live in `infra/models.example.yaml`: `manager`, `writer-vn`,
`reviewer`, `cheap`, `motion` (the expansion stage adds `writer-en`). Facebook is on hold (T015).

## 4. Visual language

The v0.1 token set is kept. Only the status labels change, and each is tied to a real state.

### 4.1 Color

| Token | Hex | Use |
|---|---|---|
| page | `#F6F5F2` | App background, tile background |
| surface | `#FFFFFF` | Cards, chips, buttons |
| sunken | `#EEECE6` | Kanban columns, progress tracks, avatar background, neutral badge |
| border | `#E4E2DB` | Card outline; row dividers use `#EEECE6` |
| border-control | `#D9D7D0` | Secondary buttons, chips |
| ink | `#1B1B1A` | Primary text, primary buttons, selected nav, console background |
| text-secondary | `#5C5B57` | Helper text, labels, captions |
| text-nav | `#3D3C39` | Inactive nav items, neutral badge text |
| console-text | `#E8E6DF` | Text on the dark console |
| focus | `#1D4ED8` | 2px focus ring, 2px offset |
| online | `#1F7A4D` | "Running" service dot, quota bar |

### 4.2 Shared status palette

The UI ships Vietnamese (default) and English strings (YC-13.4).

| UI status | Fill | Text | Dot | Label (EN) | Label (VI) |
|---|---|---|---|---|---|
| working | `#E3EDFB` | `#12408F` | `#2563EB` | Working | Đang làm |
| needs-approval | `#FBEFD5` | `#6B4400` | `#B7791F` | Needs your approval | Chờ bạn duyệt |
| error | `#FBE4E2` | `#8A1F1B` | `#C53030` | Error | Lỗi |
| paused | `#EEECE6` | `#3D3C39` | `#8A8984` | Paused | Tạm dừng |
| waiting | `#EEECE6` | `#3D3C39` | `#8A8984` | Waiting | Đang chờ |
| done | `#DDF0E5` | `#145A36` | none | Done / Published | Xong / Đã đăng |
| rejected | `#EEECE6` | `#3D3C39` | none | Rejected | Bị từ chối |
| expired | `#EEECE6` | `#3D3C39` | none | Expired | Hết hiệu lực |

Every text and fill pair meets 4.5:1. Section 9 maps real states onto this palette.

### 4.3 Typography

Inter (400, 500), fallback `system-ui, sans-serif`; monospace `ui-monospace, Menlo, monospace`.

| Role | Size / weight |
|---|---|
| Page title (h1) | 22 / 500 |
| Detail panel title | 18 / 500 |
| Section title (h2) | 16 / 500 |
| Body | 14 / 400, line-height 1.5 |
| Secondary text, labels | 13 / 400, `text-secondary` |
| Caption, badges, tags | 12 / 400 |
| KPI number | 26 / 500 |
| Code, hashes, console | mono 12–13 |

Sentence case everywhere, no ALL CAPS. Hashes show the first 8 characters, the full value in a tooltip.

### 4.4 Spacing and size

- Page: max-width 1320, padding `24 32 56`.
- Gaps: nav to content 24, between sections 20, between grid items 12, inside cards 10–14.
- Card padding 16 (KPI card 14x16, detail panel 18, compact rows 12x16).
- Radius: cards and Kanban columns 12; buttons, badges, chips, tiles, inputs 8; avatars full circle;
  progress bars 4–5.
- Minimum touch target 44px for every button, chip, toggle and nav item.

## 5. Layout and navigation

Two wrapping columns: nav `flex: 1 1 200px; max-width: 240px`, content `flex: 999 1 600px;
min-width: 0`. The nav is not sticky and not `100vh`, so it stacks above the content on a phone.
Grids use `repeat(auto-fit, minmax(N, 1fr))`; wide tables scroll inside their own box.

**Header row** (wraps): page title and subtitle on the left; on the right three chips: Ops status
(heartbeat), Hermes status, and "Sample data" when running the prototype. A VI/EN language switch.

**Navigation** (brand block: 28px dark square with "M", then the channel name "Biết Thêm"):

| Group | Pages | Badge |
|---|---|---|
| Operate | Overview · Pipeline · **Approvals** · Publish queue · Activity log | Approvals: count of `pending` requests (amber, hidden at 0). Pipeline: count of failing cards (red, hidden at 0) |
| Content | Trends & weekly plan · Brand profile & Channel Bible · Playbook | Playbook: proposals awaiting review |
| Setup | Staff · Model quota · Connected accounts · Settings | Connected accounts: tokens close to expiry |

Nav items are 44px high, with an 18px stroke icon, a label and an optional badge. Selected item:
`ink` background, white text, `aria-current="page"`.

## 6. Components

| Component | Spec |
|---|---|
| Card | White, 1px `border`, radius 12, padding 16 |
| Tile | `page` background, radius 8, padding 10x12; 12px label above a 500-weight value |
| Status badge | Radius 8, padding 3x10, 12px; 8px dot when shown on a row |
| Primary button | `ink` fill, white text, 44px |
| Secondary button | White fill, `border-control` outline, 44px |
| Destructive button (Reject) | Secondary shape, `#8A1F1B` text; always confirms with a reason field |
| Filter chip | Secondary button shape; selected = `ink` fill, white text |
| Toggle | Button with `aria-pressed`, label "On"/"Off", min-width 72 |
| Locked line | Looks like a toggle but is not interactive; label "Always on" plus the reason (principle 1) |
| Progress bar | 8px track `#EEECE6`, `ink` fill; quota bar 10px, `online` fill |
| Console | `ink` background, `console-text`, mono 12, line-height 1.8, radius 8, padding 12 |
| Kanban column | `#EEECE6`, radius 12, padding 10; header "Title · count" |
| Kanban card | White, 1px border, radius 8, padding 10; title 13, meta 12; a 🔴 error line when present |
| Hash | Mono, first 8 characters, copy button with an `aria-label` |
| Step timeline | Vertical list of a content item's steps, each with a time and a result |

Every interactive element shows the `focus` ring on keyboard focus.

## 7. Pages

Each page states what it shows, what the user can do, and where the data comes from.

### 7.1 Overview

- **KPIs (4 cards):** Needs your approval (scripts x, packages y) · Failing · In the pipeline · Free
  model calls left today.
- **Left:** a "needs you" list ordered by wait time: approval requests, failing cards, tokens close to
  expiry.
- **Right:** a compact pipeline strip (count per column of section 7.2) and the last 5 events (console).
- **Below:** posts published in the last 7 days (platform, time, link).
- **Data:** the sources of sections 7.2–7.5 and 7.10. No source of its own.

### 7.2 Pipeline

A content Kanban where every column is a **real** Dispatcher state.

| Column (EN / VI) | Dispatcher state | `marketing-hq` card label |
|---|---|---|
| Picked up / Mới nhận | `new` | `tt:dang-lam` |
| Script written / Đã có kịch bản | `text_done` | `tt:dang-lam` |
| Script approval / Chờ duyệt kịch bản | `script_review` | `tt:cho-duyet` |
| Rendering / Đang dựng | `rendering` | `tt:dang-lam` |
| Rendered / Đã dựng | `rendered` | `tt:dang-lam` |
| Packaged / Đã đóng gói | `packaged` | `tt:dang-lam` |
| Package approval / Chờ duyệt gói | `package_review` | `tt:cho-duyet` |
| Ready to publish / Chờ đăng | `queued` | `tt:xong` |
| Rejected / Bị từ chối | `rejected` | `tt:bi-chan` |

Cards labelled `tt:ready` that the Dispatcher has not picked up yet appear in the first column as
"Ready". "Published" is not a Dispatcher state; it comes from the publish queue (section 7.4).

- **Card:** title, `content_id`, Issue number, time in the current column, and a 🔴 `last_error` line
  when present (sanitized: no internal paths or URLs).
- **Filters:** all · failing · waiting on me.
- **Click a card:** a detail panel with the step timeline, script summary, the pinned script and
  package hashes, the linked approval request, and the Issue link.
- **Actions:** view only. No drag and drop: the Dispatcher decides column moves; the user acts by
  approving or rejecting, or by changing labels on the Issue.
- **Data:** the Dispatcher job table (`DISPATCHER_STATE_DB`, fields `state`, `reason`, `script_hash`,
  `script_summary`, `script_request`, `package_hash`, `package_request`, `last_error`, `updated_at`)
  [PR]; labels and titles of `marketing-hq` Issues [Main].

### 7.3 Approvals

One approval queue, shared with the Telegram `#duyệt` topic (section 8).

**Script approval card** (`kind = script`):
- Title, `content_id`, time sent, pinned script hash.
- Preview: the script's scenes (narration, scene type, duration), the Brand Guard score, and the source
  list (each claim has at least 2 independent sources).
- Buttons: **Approve** ("Approve to render video") · **Reject** (reason required).

**Package approval card** (`kind = package`):
- Title, `content_id`, pinned package hash, and the **pinned target accounts** ("Publish to: …").
- Preview: video player, captions per platform, AI label (`containsSyntheticMedia`), automated QA
  results.
- Buttons: **Approve** ("Approve and queue for publishing") · **Reject**.

**Request states shown:** `pending` → Needs your approval · `approved` → Approved · `rejected` →
Rejected · `expired` → Expired (replaced by a newer request).
- "Decided today": result, who decided, **which door** (Web or Telegram), and when.
- Empty state: "Nothing waiting. Nothing is published until you approve it."
- Users without approval rights see the same content without buttons.
- **Data:** the `approval_requests` table (`short_id`, `kind`, `content_id`, `state`, `package_hash`
  (the pinned hash for both kinds), `targets`, `created_at`, `decided_at`, `decided_by`) [PR]; files
  in the package folder `/packages/<content_id>/` (`script.yaml`, `manifest.json`, video, captions)
  [Main]. Approving from the web: [To build] (section 8).

### 7.4 Publish queue

- **Row:** `content_id` · account · state · scheduled time · attempts · last error · post link.
- **States:** `queued` → Waiting · `sending` → Sending · `sent` → Published · `failed` → Error, will
  retry · `cancelled` → Cancelled.
- **Filters:** by platform (YouTube, Telegram Channel, X), by state.
- **Actions:** **Pause all / Resume** (same as `/pause`, `/resume`), with a confirmation. No "publish
  now" button: publishing only happens on the Publisher's schedule.
- **Note on X:** X uses Web Intent; "Published" means the link was sent and the user posts it by hand.
- **Data:** the `jobs` table of each queue (one DB per platform, per `APPROVAL_TARGET_QUEUES`):
  `content_id`, `account`, `approved_hash`, `state`, `remote_id`, `attempts`, `next_attempt_at`,
  `run_at`, `last_error` [Main]; the pause flag in the `meta` table [Main].

### 7.5 Activity log

- **Row:** time · component (Dispatcher, Publisher, Planner, Analyst, Reports, Hermes) · event ·
  result (Done, Error, Running).
- **Filters:** all · errors · by component.
- **Data:** Dispatcher and queue state transitions [PR]/[Main]; Ops service logs [Main, structured
  export: To build]; Hermes sessions [Verify].

### 7.6 Trends & weekly plan

Replaces the v0.1 "Campaigns" page.
- **Trends:** title, source, time seen, channel-fit score, time until expiry. Content is plain text;
  links open in a new tab.
- **Weekly plan:** the week's slots, each tied to a `marketing-hq` card and that card's state.
- **Actions:** view only; cards are still created through Hermes or the Planner.
- **Data:** `services/ops/planner/` (weekly plan, trends, cards) [Main].

### 7.7 Brand profile & Channel Bible

- Positioning, host persona, voice, banned words, content pillars, script frames, catchphrases.
- Marks which items are "proposed, not decided".
- **Actions:** view only; changes go through a PR the Director approves (the Bible is Brand Guard's
  input).
- **Data:** `templates/channel-bible.vn.md` [Main].

### 7.8 Playbook

Corresponds to "Playbook and version history" in YC-13.
- **Weekly lesson proposals:** the proposed change, evidence (video metrics), and state (awaiting
  review, applied, skipped).
- **Metrics:** 24 h / 72 h / 7-day / 28-day checkpoints per video, top and bottom performers.
- **Actions:** view only; proposals are applied through a PR that edits the Channel Bible/Playbook.
- **Data:** `services/ops/analyst/` (metric snapshots, proposals) [Main].
- Note: YC-13's "Student quality metrics" correspond to Brand Guard scores over time; storing that
  score history is [To build].

### 7.9 Staff

Replaces the v0.1 "Agents" page. One card per row of the table in section 3.
- **Card:** name, kind (Hermes / code step / model role), model role and current model, calls today,
  errors in the last 7 days, last job.
- **Actions:** view only. No "Add agent" or "Open in Hermes": adding a role is a code change through a
  PR, and Hermes's `/hire` command only proposes one.
- **Data:** `infra/models.example.yaml` (the real copy lives on the server) [Main]; per-role call
  counter [To build]; Hermes status [Verify].

### 7.10 Model quota

Replaces the v0.1 "Costs" page.
- **Today card:** free calls used / total (for example "31 / 50"), a quota bar, and the spending cap of
  **0 USD/day** ("when free calls run out, work stops until tomorrow").
- **By role:** `manager`, `writer-vn`, `reviewer`, `cheap`, `motion`, bars scaled to the busiest role.
- **By job:** calls spent per content item (the text step allows at most 4 `writer-vn` + 4 `reviewer`
  calls; `motion` at most 3).
- **Data:** the limits in `content/llm.py` [Main]; a daily per-role counter [To build].

### 7.11 Connected accounts

- **Row:** platform, account, connection state, token expiry date, warnings (7 days and 1 day before).
- Facebook shows "On hold" with the reason (T015).
- **Actions:** view only. Reconnecting follows `docs/credentials.md`; the UI never accepts or shows
  tokens.
- **Data:** `services/ops/token_expiry.py` [Main].

### 7.12 Settings

- **Principles (locked lines, cannot be turned off):** Approval before publishing · Only the Publisher
  (code) publishes · Brand Guard uses a different vendor from the Copywriter.
- **Adjustable (toggle or value, written to Ops configuration):** Dispatcher on/off
  (`DISPATCHER_ENABLED`), tick interval (`DISPATCHER_INTERVAL_SECONDS`), render timeout
  (`DISPATCHER_RENDER_TIMEOUT_SECONDS`), morning and weekly report times.
- **View only:** who can approve (name shown, ID hidden), the group and the `#duyệt` topic, service
  addresses.
- Configuration changes need an Ops restart, and the UI says so. A safe write path is [To build]; the
  first version can be view only.

## 8. Two-door approval contract (Web and Telegram)

Web and Telegram are two doors onto the **same** approval request. There is no second approval queue.

1. **One record:** each request is one `approval_requests` row with a short ID, a kind, a pinned hash
   and pinned target accounts. Both doors read and write that row.
2. **The same checks for both doors** (already in the Telegram door [PR]; the web door reuses them
   [To build]):
   - the person pressing is the person with approval rights;
   - the request is still `pending`;
   - for a package: the package's current hash equals the pinned hash, and the current target accounts
     equal the pinned list;
   - only a package approval creates publish jobs; a script approval only records the decision.
3. **First press wins:** writing a decision succeeds only while the row is `pending`. The later door
   gets "This request was already decided on {Web/Telegram}" and does nothing else.
4. **Sync:** after a web decision, the request's Telegram message is edited to "Approved/Rejected on
   the web at …" and its buttons are removed. After a Telegram decision, the web updates on its next
   refresh.
5. **Expiry:** when the script or package changes after the request was sent, the old request becomes
   `expired` and a new one is sent; both doors show the old one as "Expired".
6. **Reject** requires a reason on the web door; the reason is written to the `marketing-hq` card.

## 9. State mapping

| Source | Real value | UI status (section 4.2) |
|---|---|---|
| Dispatcher | `new`, `text_done`, `rendering`, `rendered`, `packaged` | Working |
| Dispatcher | `script_review`, `package_review` | Needs your approval |
| Dispatcher | `queued` | Done (approved, waiting to publish) |
| Dispatcher | `rejected` | Rejected |
| Dispatcher | any state with `last_error` | Error (stays in its column, adds a 🔴 line) |
| Approval request | `pending` / `approved` / `rejected` / `expired` | Needs your approval / Done / Rejected / Expired |
| Publish queue | `queued`, `sending` | Waiting / Working |
| Publish queue | `sent` | Done (Published) |
| Publish queue | `failed` | Error |
| Publish queue | `cancelled` | Rejected (label "Cancelled") |
| Publish queue | pause flag set | Paused (whole page) |

## 10. Data model the UI needs

```
ContentJob   { contentId, issueNumber, title, state, reason, scriptHash, packageHash,
               scriptRequest, packageRequest, lastError, updatedAt, steps[] }
StepEvent    { at, step, result, note }
Approval     { shortId, kind: script|package, contentId, state, pinnedHash, targets[],
               createdAt, decidedAt, decidedBy, decidedVia: web|telegram, preview }
PublishJob   { contentId, account, platform, state, attempts, runAt, nextAttemptAt,
               lastError, remoteUrl }
Trend        { title, source, url, seenAt, score, expiresAt }
PlanSlot     { week, slot, issueNumber, state }
Role         { id, kind: hermes|code|model-role, modelRole, model, callsToday, errors7d }
Quota        { date, used, limit, byRole{} }
Account      { platform, name, connected, tokenExpiresAt, paused }
Proposal     { week, change, evidence, state }
```

`decidedVia` and `steps[]` are not in the code yet [To build]; every other field comes from the
sources in section 7.

## 11. Security and access

- The dashboard listens on `127.0.0.1` by default (YC-12.6, NFR-07). Opening it beyond localhost
  requires login and Cloudflare Access (design doc section 10, Key risks).
- One brand, **one person with approval rights**; other members are view only.
- The UI never shows, accepts or writes tokens, keys, Telegram IDs or secret values; only variable
  names.
- All content from the Internet and from models renders as plain text (no HTML rendering).
- State-changing actions (approve, reject, pause) are logged: who, which door, when.

## 12. Out of scope and not designed yet

- **Out of scope for this version:** multiple brands (agency), Kanban drag and drop, dark theme,
  TikTok, Facebook, and YC-08's three approval modes (Manual / Semi-automatic / Automatic); only Manual
  exists today.
- **Not designed yet:**
  - "Request changes" (send the script back for a rewrite, at most 2 rounds per YC-08); the
    Dispatcher has no such flow.
  - Replacing or regenerating a single scene (YC-08.7).
  - A run detail page with each model call and its tokens.
  - First-run setup (onboarding) from YC-13.1.
  - Browser notifications.

## 13. Accessibility

- Real `<button>`, `<nav aria-label>`, `aria-current` for navigation, `aria-pressed` for toggles.
- Icon-only buttons get an `aria-label`; decorative icons use `aria-hidden`.
- Contrast at least 4.5:1; status carries a text label, not only color.
- Touch targets at least 44px; focus is always visible.
- The video player has captions; Reject confirms through a titled dialog.
- Works at phone width: the nav stacks above content, grids collapse, tables scroll in their own box.

## 14. Build order once building is approved

Start only after the real end-to-end run of 3 Shorts (T036).

1. A read-only localhost API inside Ops that reads the existing SQLite databases (Dispatcher,
   Approvals, publish queues).
2. Overview, Pipeline and Publish queue pages (view only).
3. Approvals page view only, then the web approval door per section 8 (login, the same checks,
   Telegram message edit).
4. A per-role model call counter; the Model quota and Staff pages.
5. Trends & weekly plan, Playbook, Brand profile, Connected accounts, Settings.

## 15. Unverified

| Claim | Where we looked | How to confirm |
|---|---|---|
| Hermes exposes an API for status and session history; the 8642/9119 ports from v0.1 | Not found in `infra/` or the repo docs | Read the Hermes docs, test on the server |
| A bot's Telegram message can be edited after a web decision | No `editMessageText` call in `approvals.py` yet | Add and test it when building the web door |
| Model calls can be counted per role per day | `content/llm.py` only limits calls per run | Add a SQLite counter in Ops |
