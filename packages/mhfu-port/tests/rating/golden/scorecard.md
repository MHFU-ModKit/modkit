REGRESSED moves_rate: 16 -> 8 (mann-whitney p=0.012; p < 0.05 and median down 25 %)

# synthetic

Build: synthetic@01234567

Overall: PASS 89.43 (static 87.5 pass, render 82.03 fail, live 96.43 pass)

## static

PASS, score 87.5, weight 0.3

| Metric | Value | Unit | Verdict | Rule |
| --- | --- | --- | --- | --- |
| crash_rules | - | count | pass |  |
| verify | - | count | pass |  |
| fork_tear | 94 | units | warn | pass <= 40, warn <= 120, else fail |
| skin | - | count | n/a |  |
| pose | - | units | pass |  |
| tip | yes | bool | pass | pass when true, else fail (gate) |
| clip_coverage | - | % | pass |  |
| behaviour | - | count | pass |  |
| brain_splice | - | count | pass |  |
| own_moves | - | count | pass |  |
| own_motion | 50.4 | % | warn | pass >= 80, warn >= 40, else fail |
| hitbox_sync | 1 | count | warn | pass: no warning or error finding; warn: a warning; fail: an error |
| clip_health | - | count | pass |  |

## render

FAIL, score 82.03, weight 0.3

| Metric | Value | Unit | Verdict | Rule |
| --- | --- | --- | --- | --- |
| deformation | 4 | 1-5 | pass | pass: no clip at 2 or less; warn: any; fail: a clip at 1 or over 10% of clips at 2 or less |
| ground | 3.667 | 1-5 | fail | pass: no clip at 2 or less; warn: any; fail: a clip at 1 or over 10% of clips at 2 or less |
| tail | 4.5 | 1-5 | pass | pass: no clip at 2 or less; warn: any; fail: a clip at 1 or over 10% of clips at 2 or less |
| silhouette | 4.5 | 1-5 | n/a | pass: no clip at 2 or less; warn: any; fail: a clip at 1 or over 10% of clips at 2 or less |
| surface | 4.333 | 1-5 | pass | pass: no clip at 2 or less; warn: any; fail: a clip at 1 or over 10% of clips at 2 or less |
| silhouette_iou | 0.91 | IoU | warn | pass: every clip at 0.95 or more; warn: a clip below |

### Worst 4 clips

| Clip | Score | Lowest | IoU | Sheet |
| --- | --- | --- | --- | --- |
| stamp_right_claw | 3.125 | ground 2 | 0.91 | [sheets/stamp_right_claw.png](sheets/stamp_right_claw.png) |
| roar | 4 | deformation 4 | 0.97 | [sheets/roar.png](sheets/roar.png) |
| idle | 5 | deformation 5 | 0.99 | [sheets/idle.png](sheets/idle.png) |
| severed | 5 | tail 5 | - | [sheets/severed.png](sheets/severed.png) |

## live

PASS, score 96.43, weight 0.4

| Metric | Value | Unit | Verdict | Rule |
| --- | --- | --- | --- | --- |
| no_crash | 0 (runs 0, 0, 0, 0, 0) | count | pass | pass <= 0, else fail (gate) |
| valid_runs | - | count | pass |  |
| drawn | - | s | pass |  |
| moves_rate | 3.2 (runs 1.6, 2.4, 3.2, 4.4, 6.8; interval 1.6 to 6.8) | /min | undecided | pass >= 0.5 x native, else fail |
| pairs_held | - | % | pass |  |
| own_played | - | % | pass |  |
| own_variety | - | % | n/a |  |
| clip_playthrough | - | % | pass |  |
| clip_provenance | - | % | pass |  |
| hits_rate | - | /min | pass |  |
| damage_rate | - | HP/min | pass |  |
| hit_share | - | % | pass |  |
| sink | - | units | pass |  |
| stand | - | units | pass |  |
| sever | yes (runs yes, yes, yes) | bool | pass |  |
