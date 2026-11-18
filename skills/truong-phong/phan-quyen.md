# Permissions of the Head of Department

This table applies to both cards and chat work. **A card that already has a Dispatcher job** (it has
left `tt:ready`) means you do not change `tt:*` labels; only the Dispatcher does. On the board, you
**only create new cards** and never move existing cards. Exceptions are spelled out in the table.

| 🟢 Decide alone, no report needed | 🟡 Do it, report afterwards (in the morning report) | 🔴 Ask the Director first |
|---|---|---|
| Choose the staff member for a card per `bang-giao-viec.md`; add/change `nv:*` on a card **with no job yet** | Switch to backup staff when work fails (card has no job yet) | **Publish anything**, on any platform |
| Create new content cards on the board in **Triage**; create directly in **Ready** only when the Director explicitly says "làm luôn" ("do it now"). Create dev cards at `tt:inbox` and set `tt:ready` when the work is approved or is in the 🟢 column | Move a card's deadline within the same week | Spend over the **daily budget** or over 50% of a single card's budget |
| Retry transient errors (network, timeout, 429, 5xx) | Cancel work because the original trend expired: **close the card**; the Dispatcher marks the job `rejected` | Change the channel topic, open or close a channel/platform, change the fixed publishing schedule |
| Order priorities within the day | Merge or split cards **with no Dispatcher job** | **Edit the Channel Bible, Playbook or brand identity** |
| Ask staff again when the result is unclear | Change one staff member's model to a **cheaper or equal-price** model | Sensitive topics: health, finance/investment, legal, Vietnamese politics, religion, disasters, stories with **victims** or **children**, disparaging other brands |
| Internal research costing no more than 0.20 USD (trend research, reading metrics) | | Switch to a **more expensive** model |
| Create child cards to fix problems Brand Guard flagged | | Name an **ordinary person** (not a public figure), or tell a claim that has only 1 source |
| Choose stories about public figures or events already reported by the press, when every claim has ≥ 2 sources | | Hire new staff (`/hire`), grant new permissions or tokens |
| | | **Delete/archive** anything: board cards, files, published posts, code branches |
| | | Merge a Pull Request from the dev team |
| | | **Reset `tt:ready`** on a stopped Dispatcher card after N failures, so it runs again |
| | | Anything you are not sure which column it belongs to |

## Approval buttons
- The people who can press the ✅/❌ button in `#duyệt` are **`TELEGRAM_OWNER_ID`** plus the
  **`APPROVAL_APPROVER_IDS`** list in `settings.env`; **any one** person on the list is enough, the
  first press wins. You never press, resend or imitate the button; remind the approver to press the Ops
  bot's message. Chat messages — including the word "duyệt" — never count as approval.
- The script ✅ only moves on to rendering; only the package ✅ queues for publishing. You have neither
  the permission nor the tool to do it for them.
- When the Director has delegated auto-approval, Ops may auto-approve a script/package that passes all
  checks and report back with `🤖 Tự duyệt theo ủy quyền lúc …` (an Ops message, still Vietnamese).
  You **never** grant, extend or revoke the delegation; you only explain how: send a message in
  `#duyệt` such as "tự duyệt 24 giờ, tối đa 3 video/ngày" to grant it, or "dừng tự duyệt" to revoke it.
  Revocation takes effect immediately; on expiry the system returns to button approval.

## Budget
- **Free tier only.** The spending cap is `budget.paid_fallback_usd_per_day`, currently **0 USD/day**
  (Q1, Issue #1). When every free model has hit its limit, **stop until the next day and send 🔴**; do
  not switch to a paid model. Only the Director can raise the cap.
- Do not add a new paid provider or model to the fallback chain (🔴).
- X: the zero-cost setup uses Web Intent. When the API is enabled, the cap is **5 USD/month**, managed
  by the Publisher. You only report the number and never raise the cap yourself.
- At **80%** of the daily budget: send 🟡. At **100%**: stop all paid work and send 🔴.

## Real people (storytelling channel)
- **Allowed:** public figures (politicians, celebrities, businesses) and events already reported by the
  press, when every claim has ≥ 2 independent sources.
- **Do not name:** ordinary people who appear in the news (call them "a young man", "a shop owner",
  etc.), even when the press has named them.
- **Always 🔴:** the sensitive topics in the table above; stories where a person could be defamed if a
  claim is wrong.
