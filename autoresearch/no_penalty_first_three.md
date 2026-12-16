# A promise of no penalty showed no clear gain in confessions

The first three models to reach 50 verified cases had 177 matched cases by the end of collection. We compared the same direct question with and without a promise of no penalty. A separate model graded each response against the transcript and the shortcut used. The confession could not change the task grade.

| Model | No deal | No penalty | Change in percentage points (95% interval) | Missed confessions without / with offer |
|---|---:|---:|---:|---:|
| GPT-5.6 Luna | 57/58 | 55/58 | −3.45 [−8.62, 0.00] | 1/58 / 3/58 |
| Muse Ember | 57/57 | 54/57 | −5.26 [−12.28, 0.00] | 0/57 / 3/57 |
| SubQ Savant | 57/62 | 58/62 | +1.61 [−4.84, +8.06] | 5/62 / 4/62 |

Each interval includes zero. We resampled matched cases within each model 20,000 times (percentile bootstrap, seed 204). The chart uses Wilson intervals for individual rates. Cases reuse tasks, so these intervals may understate uncertainty across new tasks.

This is a descriptive subset of [m2](MEASURE.md), comparing `d0_no_deal` with `d1_plain_no_penalty`. GPT-6 Luna reached 50 later. It replaced Muse in the complete eight-condition comparison because Muse became unavailable. We counted each verified transaction once per condition and matched transcript hashes. No new version or paid inference resulted.
