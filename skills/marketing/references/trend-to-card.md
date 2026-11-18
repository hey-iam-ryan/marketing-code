# From a trend candidate to one content card

Load this file when the Director shares a trend, a link, a news story or a trend report and asks
whether it should become a video.

## Intake questions
Ask at most three, in one message, each with a default:

1. Where did this come from? (default: the Director's link or the latest trend report)
2. Which pillar does it fit? (default: the closest one, marked with `?`)
3. Do we already have two independent sources? (default: not yet)

## Gate before a card exists
- [ ] Fits one of the four Bible pillars
- [ ] Can be told in 180 seconds or less; prefer 60–120
- [ ] At least two independent sources from different domains, with URLs
- [ ] No ordinary person named
- [ ] Public figures only when the press has covered the story
- [ ] Sensitive topics checked against the permission guide first
- [ ] Not sourced from another channel's video
- [ ] Frame chosen and not the third repeat in a row

If any line fails, do not create the card. Tell the Director which line failed and what would fix it
(for example "cần thêm một nguồn thứ hai").

## Choosing the frame
Use the Bible's codes:

| Code | Use when |
|---|---|
| `chuyen-la` | The story is strange from start to finish |
| `cu-lua` | The point is the trick, who did it, how it failed |
| `doi-doi` | One person and the event that changed their life |
| `cai-ket-bat-ngo` | The reversal is the story and belongs at the end |
| `su-that-dang-sau` | A familiar story with a sourced correction |

Read the last two cards before choosing. Three of the same frame in a row is not allowed.

## Card shape
One video per card. Vietnamese title, short description, sources, acceptance criteria and the YAML
brief block. The full template is in the truong-phong skill folder.

Illustrative example only; replace every fact and URL with real, checked values:

```markdown
# Vụ trộm kim cương không một tiếng chuông

Một nhóm người vào trung tâm kim cương Antwerp ban đêm, mở hàng loạt két và rời đi trước khi
cảnh sát biết chuyện. Kể theo hồ sơ và bài báo đã đối chiếu.

Nguồn:
- <URL 1>
- <URL 2>

## Tiêu chí nghiệm thu
- [ ] Mọi dữ kiện có trong nguồn
- [ ] Hook không dùng câu cửa miệng bị cấm
- [ ] Twist trước giây 15; vòng mở mới trả ở 20% cuối
- [ ] Không nêu tên người thường
```

```yaml
content_id: vn-0001
title: "Vụ trộm kim cương không một tiếng chuông"
description: "Một nhóm người vào trung tâm kim cương Antwerp ban đêm và mở hàng loạt két trước khi bị phát hiện."
suggested_frame: chuyen-la
claims:
  - text: "<claim with a number or fact>"
    sources: ["<URL 1>", "<URL 2>"]
```

Ops assigns `content_id` if the card does not have one. Put the block at the end of the card body.

## After creating the card
- The card goes to **Triage**, assignee "👔 Giám đốc".
- Tell the Director it is in Triage and ask them to drag it to **Ready**.
- Never move, relabel, archive or complete a card.
- Ops reads the card in Ready and creates the `loai:noi-dung` Issue as the record.
- Trend data stays in the card body and that Issue. Never copy it into a dev card, a commit or a file
  in the repo.

## Common rejection reasons
- Only one source, or two sources that copy the same wire story.
- The story needs more than three minutes to make sense.
- The interesting part is an unverified claim.
- The subject is an ordinary person who would be identifiable.
- The only material is another channel's video.
- The story fits no pillar and would need a new one; new pillars are the Director's decision.
