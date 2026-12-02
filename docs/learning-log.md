# Learning Log

Record of the quiz questions for interview-critical pieces (see `AGENTS.md` section 2.1). The owner writes the answers in their own words. The agent grades honestly and never fills in an answer on the owner's behalf.

## How to use

1. The agent adds a question under **Open questions** with a date and the piece it belongs to.
2. The owner answers in the `Answer` field, before seeing any reference answer.
3. The agent grades it: `correct`, `partial`, or `wrong`, with a short explanation of what was missing.
4. Schedule with Leitner boxes. Intervals: box 1 = 1 day, 2 = 3 days, 3 = 7 days, 4 = 14 days, 5 = 30 days. `correct` moves up one box, `partial` stays, `wrong` goes back to box 1. `Re-ask` = answer date + the new box's interval. Anything due or graded `partial`/`wrong` is re-asked at the next session start (see `AGENTS.md` section 12) or in the phone quiz.
5. A `correct` answer while in box 5 retires the entry: move it to **Retired**.

Questions come from two places: the session quizzes below (`Q<n>`, called `LL-Q<n>` in the phone quiz) and the question bank (`docs/quiz/question-bank.md`, IDs like `JPA-05`). Phone results are synced in with `/quiz-sync ingest` (see `docs/quiz/README.md`).

Entry format:

```text
### Q<n> or <BANK-ID>: <short title>
- Piece: <file or ADR>
- Asked: YYYY-MM-DD
- Question: <text, or "see question bank">
- Answer: <owner's words, or "unanswered">
- Verdict: <correct | partial | wrong | pending>
- Feedback: <what was right, what was missing>
- Box: <1-5>
- Re-ask: <YYYY-MM-DD or "after first answer">
- History: <one line per earlier attempt: "- YYYY-MM-DD: verdict"; omit if none>
```

## Open questions

### Q1: Why is the sequence safe across instances?
- Piece: `docs/adr/0002-id-generation.md`, `LinkService.create`
- Asked: 2026-11-21
- Question: Each instance calls `nextval` and base62-encodes the result. Why can two instances never produce the same code? `ConcurrentCreateTest` runs 32 threads in one JVM: what does it prove, and what would a multi-instance test prove that it does not?
- Answer: nextval gets atomic unique id from Postgres, base62 is 1-1; test proves concurrent requests on one instance don't conflict, not multiple instances.
- Verdict: partial
- Feedback: Missing what multi-instance test adds: separate JVMs/pools prove uniqueness comes from Postgres, not in-process state.
- Box: 1
- Re-ask: 2026-11-26
- History:
  - 2026-11-22: partial
  - 2026-11-23: partial

### Q2: What happens to the sequence value when the insert rolls back?
- Piece: `LinkService.create`, `LinkRepository.nextId`
- Asked: 2026-11-21
- Question: If `save` fails after `nextId`, is the consumed value reused? Why does ADR 0002 call the resulting gaps "harmless", and when would they stop being harmless?
- Answer: if fail, the id stay unused. it's trivial, as the number would keep growing (2026-11-22, written for ADR 0002)
- Verdict: partial
- Feedback: Correct: nextval is not rolled back, and codes need uniqueness, not contiguity. Missing: when gaps would stop being harmless (e.g. anything relying on contiguous ids, such as counting links by max id).
- Box: 1
- Re-ask: 2026-11-23

### Q3: Why the created counter increments in afterCommit
- Piece: `LinkService.create` (`TransactionSynchronization.afterCommit`), `LinkServiceCounterTest`
- Asked: 2026-11-21
- Question: Why does `create` increment the counter in `afterCommit` instead of inline? What failure does `LinkServiceCounterTest` force, and what does it assert? (Reworded 2026-11-23: the old version asked to find a bug the source had already fixed.)
- Answer: Counter increments but isn't decremented if commit fails; wrap whole transaction in one block, increment only after it completes. No test named.
- Verdict: partial
- Feedback: Vague fix, no test named (LinkServiceCounterTest). STALE: source now uses afterCommit.
- Box: 1
- Re-ask: 2026-11-26
- History:
  - 2026-11-22: partial
  - 2026-11-23: partial

### Q4: Expiry boundary
- Piece: `LinkService.resolve`
- Asked: 2026-11-21
- Question: A link is treated as expired at the exact expiry instant (`!isAfter(now)`). Is that the right choice? Which test pins the behavior, and what would you add if none does?
- Answer: unanswered
- Verdict: pending
- Feedback:
- Box: 1
- Re-ask: after first answer

### Q5: Guessable codes
- Piece: `docs/adr/0002-id-generation.md`
- Asked: 2026-11-21
- Question: Sequential ids make codes enumerable. Who can exploit that, and what would you change (and what would it cost) when it stops being acceptable?
- Answer: very easy for others to guess people's code, as shortcode is generated from an incremental number. this would matter if someone want to mess with the server, or take ppl data (i think) (2026-11-22, written for ADR 0002)
- Verdict: partial
- Feedback: Correct that codes are enumerable; the real risk is harvesting private long URLs (shared docs, URLs with tokens), not server load, which is a rate-limit concern. Missing: what you would change and what it would cost.
- Box: 1
- Re-ask: 2026-11-23

### HLD-05: 302 vs 301 for redirects
- Piece: `docs/phase1-mvp-architecture.md` §5, `RedirectController.java`
- Asked: 2026-11-22
- Question: see question bank
- Answer: 302 isn't cached by the browser, so every click hits the server for expiry checks and analytics
- Verdict: correct
- Feedback: Correct; also say 301 is cached, so expired or edited links keep redirecting.
- Box: 2
- Re-ask: 2026-11-25

### HLD-07: What breaks first at 100:1 reads without a cache
- Piece: `docs/phase1-mvp-architecture.md` §7, `roadmap.md` §6
- Asked: 2026-11-22
- Question: see question bank
- Answer: App breaks first (100% CPU, DB ~40%); every request hits DB path; plan: Redis cache-aside with TTL plus stampede protection.
- Verdict: partial
- Feedback: Source: DB connections/Hikari pool saturate first; missing k6 benchmarks, hot keys. CPU numbers unbacked by saved run.
- Box: 1
- Re-ask: 2026-11-26
- History:
  - 2026-11-22: partial
  - 2026-11-23: partial

### CODE-04: Why a regex on the redirect mapping
- Piece: `RedirectController.java`
- Asked: 2026-11-22
- Question: see question bank
- Answer: Regex enforces code pattern of 1-12 chars matching DB column; avoids conflict with root paths like /actuator and files like /index.html.
- Verdict: correct
- Feedback: Complete. Bank's /actuator claim looks imprecise (letters match regex); verify against RedirectController.
- Box: 2
- Re-ask: 2026-11-28
- History:
  - 2026-11-22: partial
  - 2026-11-23: partial

### OBS-04: Scraped metric names
- Piece: `LinkService.java`
- Asked: 2026-11-22
- Question: see question bank
- Answer: links.created -> links_total, links.redirects -> links_redirects_total
- Verdict: correct
- Feedback: Correct; also mention outcome label and that _created suffix is stripped.
- Box: 2
- Re-ask: 2026-11-28
- History:
  - 2026-11-22: wrong
  - 2026-11-23: partial

### Q6: Why the winner stores before releasing the lock
- Piece: `RedirectCache.loadAsWinner`, `RedirectCache.waitForWinner`, `docs/adr/0004-cache-stampede-protection.md`
- Asked: 2026-11-28
- Question: Why must the winner store the value before releasing the lock? Which part of the waiter logic depends on that order?
- Answer: If the winner released first, there is a case where the store fails, then all waiters query the DB anyway; the lock-gone branch breaks the loop and queries the DB. Storing first does not break the polling.
- Verdict: partial
- Feedback: Right that the lock-gone branch (`lock_gone_empty`) falls through to Postgres. But a failed store hits Postgres in either order, so it does not explain the ordering. The point is the normal, successful case: the waiter checks EXISTS lock and then GET value, and reasons "lock gone, so the store already happened". That holds only because `store` runs in the `try` and `release` in the `finally`. Release first and a waiter can see the lock gone before the value lands, which brings back the race fixed in 0844ce4.
- Box: 1
- Re-ask: 2026-11-29

### Q7: Winner slower than the lock TTL
- Piece: `RedirectCache` (`lock-ttl` 2 s, `lock-wait` 200 ms, `RELEASE_LOCK` script)
- Asked: 2026-11-28
- Question: The winner's Postgres query takes 3 s (longer than `lock-ttl`). Walk through what happens to the lock, the waiters, and the release script.
- Answer: Waiters for A query the DB anyway. With no cache write yet, a new winner B takes the lock. The slow query returns and sets the cache, but cannot clear B's lock because the script checks the holder. B's waiters get the cache; B stores and releases its own lock.
- Verdict: partial
- Feedback: Correct: lock expires at 2 s, B can win, and the token check stops A from deleting B's lock. Missed the 200 ms to 2 s window: waiters give up after `lock-wait`, not when the lock expires, so every request in that window misses, fails SET NX, waits 200 ms, times out (`wait_timeout`) and queries Postgres anyway. With a slow DB the lock adds latency without reducing load. That trade-off belongs in ADR 0004's Consequences.
- Box: 1
- Re-ask: 2026-11-29

### Q8: Stampede protection across two instances
- Piece: `RedirectCache.getOrLoad` (`SET NX PX`), `docs/adr/0004-cache-stampede-protection.md`
- Asked: 2026-11-28
- Question: Two app instances get a burst of cold requests for the same code at the same moment. How many Postgres queries happen, and why?
- Answer: 1 query. Redis is the central place for the lock and cache polling; every app instance looks at the same Redis keys.
- Verdict: correct
- Feedback: Correct. To strengthen it, add why: `SET key token NX PX` is one atomic command and Redis runs commands one at a time, so only one SET NX can succeed across all instances. Also name when it stops being 1: Redis down (fail-open, every request queries) and a winner slower than `lock-wait` (see Q7).
- Box: 2
- Re-ask: 2026-12-01

### Q9: Why the old warm-up collapsed
- Piece: `benchmarks/scripts/run-bench.sh`, `benchmarks/k6/scenarios/redirect-read-heavy.js` (warm-up), `benchmarks/REPORT.md` method change
- Asked: 2026-11-29
- Question: The old warm-up sent 2500 req/s to a just-started app and stayed overloaded for its whole 2 minutes, even though the warm app handles 2500 req/s at about 70% CPU. Why does a cold JVM collapse at a rate a warm one handles easily, and why does it not recover on its own under k6's open model? Why does starting at 1% and ramping over 120 s fix it?
- Answer: unanswered
- Verdict: pending
- Feedback:
- Box: 1
- Re-ask: after first answer

### Q10: What the cold-cache burst showed about the lock
- Piece: `benchmarks/scripts/coldburst.py`, `docs/adr/0004-cache-stampede-protection.md` Evidence
- Asked: 2026-11-29
- Question: After a Redis flush at 2500 req/s, how many duplicate Postgres loads did the lock prevent, and what did it cost in peak p99 and recovery time? From the load time and the request rate, explain why the number of duplicates is what it is, and under what conditions the lock would start to pay off.
- Answer: unanswered
- Verdict: pending
- Feedback:
- Box: 1
- Re-ask: after first answer

### Q11: What the multi-instance collision test proves
- Piece: `benchmarks/scripts/multi-instance-collision.sh`, `ConcurrentCreateTest`, `docs/adr/0002-id-generation.md`
- Asked: 2026-11-29
- Question: `ConcurrentCreateTest` runs 32 threads in one JVM. What does the 3-instance test prove that it cannot? If ADR 0002's option B (counter ranges leased per instance) replaced the sequence, what would break when two instances run at once, and which check in the test would catch it?
- Answer: unanswered
- Verdict: pending
- Feedback:
- Box: 1
- Re-ask: after first answer

### Q12: Why a refused Redis cost as much as a hung one
- Piece: `RedirectCache` fail-open, `RedisFailureTest`, REPORT.md "Redis down under load"
- Asked: 2026-12-01
- Question: You predicted that a refused Redis connection would cost only a little (about 15 ms p99) and a hung one more than 2 s. Both measured the same: about 100 req/s served of 2500 and p99 around 10 s. Why did refused cost as much as hang? What client setting would make a refused connection fail fast?
- Answer: unanswered
- Verdict: pending
- Feedback:
- Box: 1
- Re-ask: after first answer

### Q13: From a 2 s timeout to 100 req/s
- Piece: REPORT.md "Redis down under load"
- Asked: 2026-12-01
- Question: Every request waited 2 s for Redis, yet the measured p99 was about 10 s, not 2 s, and 96% of requests were dropped. Derive the 100 req/s served from the app's settings, and explain where the 10 s comes from (hint: k6's VU limit and Little's law). If the timeout were 100 ms instead of 2 s, could the app serve 2500 req/s during a hang?
- Answer: unanswered
- Verdict: pending
- Feedback:
- Box: 1
- Re-ask: after first answer

### Q14: Redis down with three instances
- Piece: ADR 0005 (proposed), v4 setup
- Asked: 2026-12-01
- Question: Three app instances share one Redis and each has its own circuit breaker (ADR 0005 option C). Redis goes down. What load does Postgres see compared with a single instance, and what happens when Redis comes back while the three breakers probe it at different moments? What would change if Postgres had a 10-connection pool per instance?
- Answer: unanswered
- Verdict: pending
- Feedback:
- Box: 1
- Re-ask: after first answer

## Retired

None yet.

## Pending owner work

- [x] Write the Decision and Consequences sections of ADR 0002 in your own words, with the current draft hidden, then change its status from `Proposed` to `Accepted`. Done 2026-11-22.
