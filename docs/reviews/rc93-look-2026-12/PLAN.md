# rc93, step F: the plan, and what each page holds

Written before the code. Base: `claude/rc93-review` @ `01e6b465`. The drawings are the operator's of 24 December.

## Who else reads these pages

| Page | Codes | Typed | Drawn or read by |
|---|---|---|---|
| Home | `cdash`, `close`, `cpause`, `cresume` | `/start` `/dashboard` `/pause` `/resume` `/clear` | the start, the idle return, the re-post, the picture count, the run's end; the renderer compares it every few seconds |
| Pinned card | `n:` `np:` `nall:` `nundo:` | - | every sender (`message_table`), the conditions, the ring line, What happened |
| Queue | `qrefresh` `qpage`; `qbump` `qdrop` `pickbump` `pickdrop` `qdoc` `qrender` `requeue` | `/queue` (all, bump, drop, requeue, undo, next) `/render` | a refused start, a finished count, "Try again" |
| Status | `cstat` | `/status` | the ring of a service, an account, a backup |
| Posting | `cposts` `cpost` `cslots` | `/posts` | every answer of a post (retry, move, cancel), receipts |
| Progress | `cprog` `pstop` `pkeep` `pstopok` | `/progress` | the process that makes the run, the reaper, the re-post |

## Inventory: what stands there today, and where it goes

| Today | Then |
|---|---|
| **Home**: heading with version, "Schedule active", next run | heading; one line what is being made or that all is paused; version goes to Status |
| "Reviews (2)" beside "1 needs you" | one number (`notifications.need_you`), each waiting review counted |
| "Queue: 3 ready, 57 waiting", "Next up", "Ready to render" | ready, waiting for what, and what the night does; the button names the topic |
| "next free Reel slot ... still to post: ..." | the next post by name; the days without a Reel |
| This month's money, last 7 days, heartbeat, card checks | All figures, under Status |
| Backup line | one quiet line on Status |
| Music, Reviews buttons | Music under Status; Reviews is the first button while one waits, `/reviews` and History else |
| **Queue**: two lines for each topic, Bump and Drop for a topic the bot picked, "send `/queue requeue 5`" | a line and a number for each; the number opens the topic: make, pictures, first, take out |
| Bump, Drop, their pickers | an old one opens the topic's page and changes nothing |
| **Status**: 60 lines | what is wrong, then one line for each part; the rest is All figures; Storage is a page |
| **Posting**: every episode with its posts, newest or oldest mixed | needs you, next out, after that, lately; older ones on the next pages |
| **Progress**: "Step 1/5: Script, fact check & voiceover..." | what is made, step and time left, five short lines, your words |

## States drawn

Empty, normal, full, with an error, long titles, after a restart, while pictures are counted, paused, live and test, light and
dark.

## Order

1. One number; dismissed stays dismissed; info leaves by itself; services that matter. 2. Home. 3. Pinned card. 4. Queue and
its topic page. 5. Status, Figures, Storage. 6. Posting. 7. Progress. Each with its tests and its pictures.

## Kept

When and what is posted, every guard of a decision, the lock order of the cards, all stored forms that rc92 reads. New codes
start with `v2.`, so rc92 answers them as unknown and does nothing.
