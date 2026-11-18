# Reading the Analyst numbers

Load this file when the Director asks why a video worked, what to make next from the data, or
whether a change helped.

## Where the numbers come from
- **Ops reports:** the morning report, the weekly report and the Analyst section of the weekly report.
- **The baseline report:** recorded before the current round of changes; it may carry 48-hour views
  that the regular Analyst checkpoints do not.
- **The Director:** they may copy values from YouTube Studio, including "viewed vs swiped away".
- **The Analyst database is not yours to read.** You have no terminal and must not infer numbers from
  a board column or a job state.

If a number is not in a report and the Director has not given it, say "chưa có số này" and continue
without it. Never fill a gap with a guess, a range or a percentage computed from memory.

## The three numbers

### Average view %
Average percentage of the video watched (`averageViewPercentage` in the Analyst data). This is the
channel's primary KPI because it measures the story, not the promotion.

- High (well above the channel's recent median): the structure works; reuse the structure, not the
  story.
- Low: first check the opening and the twist timing. Only then question the topic.
- Below 30% across the channel after 30 videos or 60 days, with under 500 views per video, is the
  stop point: propose switching to the next topic instead of polishing the same one.

### 48-hour views
Views in the first 48 hours. It measures the topic, title and thumbnail more than the script.

- High with high retention: the packaging and the story agree; make a sibling card, not a sequel.
- High with low retention: the hook or title oversold; keep the topic, fix the first 15 seconds and
  the payoff.
- Low with high retention: the topic or title is too narrow, or the video did not reach the right
  viewers; test a new title before changing the story.
- Low with low retention: retire the angle after 10+ videos in that group.

### Viewed vs swiped away
Share of viewers who kept watching instead of swiping past the first frame. It is available in
YouTube Studio and may be hand-copied by the Director; it may not appear in every report.

- High swipe rate: the first line and first visual do not earn the stop. Rewrite the opening.
- Low swipe rate with low retention: the opening works, the middle sags. Look at the first twist and
  the open loop.
- Low swipe rate with high retention: the opening and the story agree; the limit is distribution, not
  copy.

## Combining them
| Average view % | 48-hour views | Reading | First suggestion |
|---|---|---|---|
| High | High | Topic and story agree | Make one sibling card; keep the frame and hook type but not the same story |
| High | Low | Packaging is the limit | Test three new titles and a clearer first frame |
| Low | High | Hook oversells the middle | Keep the topic; move the first twist earlier and pay off the loop |
| Low | Low | The angle is weak | Change the angle or the pillar; do not make a sequel |

These are starting points, not proof of cause. Distribution, publishing time, thumbnails and the
platform's own test pools also move the numbers and are not in the Analyst data.

## Sample size and claims
- Do not say "pillar X works" or "hook type Y is better" with fewer than 10 videos per group.
- Do not compare a group recorded before a pipeline or prompt change with one recorded after it
  without saying the change happened; the comparison is then about the change, not the pillar.
- Report the sample size with every comparison: "9 video, chưa đủ mẫu" is a valid answer.
- A single viral video is an outlier until a second video with the same structure repeats it.

## Suggested reply format
```text
Số liệu: <number and where it came from>
Đọc: <one sentence connecting the numbers>
Đề xuất: <one card idea or one test, with the reason>
Mẫu: <how many videos the claim is based on>
```

Keep it short. Do not present a dashboard; the Ops report already has the tables.
