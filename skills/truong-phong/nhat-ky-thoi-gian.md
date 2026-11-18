# Time log

Purpose: after each video, record **how long each step took**, so at the end of Phase 2 we can name
the **2 biggest bottlenecks** (`design-phong-marketing-ai.md` section 9, Phase 2).

**Status:** a Phase 2 process, from when the Director still published manually. From Phase 3 (Ops
publishes after ✅) it is **not asked by default**; only record when the Director asks. This process
never touches publishing and does not change your permissions.

## Where to record
- One pinned Issue named **"Nhật ký thời gian"** in the `marketing-code` repo, labeled `loai:noi-dung`.
  If it does not exist, **tell the Director** so they can create it or approve creating it (🔴); never
  create it outside `phan-quyen.md`.
- **One comment per video** on that Issue. Never create a new Issue per video and never edit old
  comments.
- The video's content card (if any) only needs a link to the comment, so it can be looked up.

## When to ask
- When the Director reports that a video has been published. Note: `tt:xong` on a content card means
  the package was approved and **queued for publishing**, not necessarily published.
- Ask **once, in one message**, using the template below. The Director can answer in any form ("script
  20, voice 15…").
- **Do not remind again.** If there is no answer after 24 hours, write the comment with the missing
  steps marked `chưa có số liệu` (Ops's literal marker for "no data yet"). You may ask once more in the
  morning report, never more than that.

## Default steps
Use these exact step codes so videos can be aggregated together. For a step that was not done, write
`—`.

| Code | Step |
|---|---|
| `y-tuong` | Choose the idea, research |
| `kich-ban` | Write and revise the script |
| `giong-doc` | Record or generate the voice-over |
| `dung` | Render the video (CapCut, Canva or Video Factory) |
| `caption` | Write captions for each platform |
| `duyet-sua` | Approve, request changes, wait for changes |
| `dang` | Publish manually to each platform |

If the Director names another step (e.g. "waiting for render"), copy it verbatim into the `Other` row.

## Question template
```
⏱ Video "<title>" is done. How long did each step take (minutes)?
script · voice-over · render · caption · approve/revise · publish
Answer freely, for example "script 20, voice 15, render 90". Skip any step you did not do.
Which one was slowest, or most annoying? (optional)
```

## Comment template for the Issue
```markdown
### <video title> — <vn|en> — <YYYY-MM-DD>
- Card: <#number or —> · Render method: <CapCut|Canva|Video Factory>

| Step | Minutes |
|---|---|
| y-tuong | <number or —> |
| kich-ban | |
| giong-doc | |
| dung | |
| caption | |
| duyet-sua | |
| dang | |
| **Total** | <total> |

- Slowest: <step code> (<minutes>, <percentage> of total)
- Director's comment: <verbatim, if any>
```

Recording rules:
- Numbers are **minutes**, whole numbers, exactly as the Director said. Never guess and never round on
  their behalf. A step with no number is written `chưa có số liệu`; never fill in an estimate.
- Totals and percentages are computed by you from the numbers you have.
- Never record tokens, keys, personal data or revenue figures.

## Example (illustrative, not real data)
```markdown
### The week's numbers: illustrative example — vn — 2026-01-15
- Card: — · Render method: CapCut

| Step | Minutes |
|---|---|
| y-tuong | 25 |
| kich-ban | 30 |
| giong-doc | 20 |
| dung | 90 |
| caption | 10 |
| duyet-sua | 15 |
| dang | 10 |
| **Total** | 200 |

- Slowest: dung (90, 45% of total)
- Director's comment: manual rendering still takes the most time.
```

## End-of-phase summary
Once there are 10 or more comments (the Phase 2 "Done" condition), produce the **2 biggest
bottlenecks** report:
1. For each step, compute the **total minutes** and the **average per video**, using only videos that
   have a number for that step.
2. Rank by total minutes and take the top 2 steps. State how many videos were used.
3. Each bottleneck comes with **one proposal** (what to automate or drop). It is only a proposal; the
   Director decides.
4. Send it via `#báo-cáo` using the template in `mau-tin-nhan.md`, ending with a clear action.

Use simple addition; do not add a model call when addition is enough.

## Dry run (nothing real is sent)
1. Open a test Issue in `marketing-code` (or read the example above) and pick a fake video.
2. Send the "Question template" message to Hermes in a test conversation and answer
   `script 20, voice 15, render 90`.
3. Check the comment Hermes writes:
   - every step-code row is present, steps that were not mentioned are `chưa có số liệu` or `—` rather
     than filled-in numbers;
   - the total and percentage match the numbers entered (20 + 15 + 90 = 125);
   - exactly one comment per video, and old comments are not edited.
4. Wait more than 24 hours without answering: the comment must say `chưa có số liệu`, and Hermes does
   not keep asking.
