# 0002. Short Code Generation Strategy

**Status:** Accepted  
**Date:** 2026-11-21

## Context

Every link needs a short, unique `short_code`. The service will run as several instances (week 10), so generation must stay collision-free across them. The `links.short_code` column is `NOT NULL` with a `UNIQUE` constraint.

## Options Considered

### A. Base62 of a Postgres sequence value (chosen for the MVP)
Fetch `nextval('links_id_seq')`, base62-encode it, insert the row once.  
**Pros:** Simplest; Postgres owns the counter, so collision-free by construction across instances; one write per create.  
**Cons:** Sequential, therefore guessable; one extra DB round trip per create.

### B. Counter ranges per instance
Each instance leases a block of ids (for example 1000) and hands them out from memory.  
**Pros:** Fewer DB round trips.  
**Cons:** Needs a lease mechanism; a crash wastes the unused part of a block; more moving parts. Planned as the week-10 upgrade.

### C. Random code with retry
Generate a random 7-character base62 code, retry on a UNIQUE violation.  
**Pros:** Not guessable.  
**Cons:** Collision probability grows with table size; needs a retry loop; harder to prove "zero collisions".

## Decision

Option A for the MVP.

A uses Postgres and its id generator (the `links_id_seq` sequence). Multiple instances all ask Postgres for the next unique id. Every time Postgres returns an id, it also increases the id counter, atomically.

B can save a DB round trip to fetch the record id for every link creation, but when an instance crashes, its assigned block is unusable for the entire system. C has the advantage of being random and unguessable, but as the links grow, the chance that a random id collides gets higher, which means more retries and DB hits.

## Consequences

- `LinkService` first calls the DB to get the next id, then base62-encodes it into the short code, then makes a second DB round trip to save the record. To do this, the `Link` entity implements `Persistable` with an `isNew` flag that defaults to true on creation, so Spring Data skips the check for id existence when we provide the id on save. After saving, `isNew` is set to false.
- It is very easy for others to guess people's codes, because the short code is generated from an incremental number. This would matter if someone wants to mess with the server or take people's data.
- If an insert fails, the id stays unused. This is trivial, as the number keeps growing.

## Evidence

- `ConcurrentCreateTest` (32 threads x 50 creates = 1600 links, single JVM, real Postgres 16): all 1600 codes distinct and each resolves to its own URL. Passed in 4 consecutive runs (1 in the full suite, 3 standalone), 2026-11-21. Single-JVM only; says nothing yet about multiple instances.
- 3-instance collision test (`make test-multi-instance`, run `benchmarks/results/multi-instance-collision/20261129T175609`, commit `562b928`, clean tree, 2026-11-29): three app containers (0.67 CPU each) sharing one Postgres 16 and one Redis, k6 sending creates round robin, ramping to 100 creates/s and holding for 120 s. 13,514 creates (4,505 / 4,504 / 4,505 per instance), all answered 201; 13,514 rows inserted, 13,514 distinct short codes, 0 duplicates; each instance's `links.created` counter matches the rows it made; every code, resolved on the *next* instance, returned 302 to its own URL (13,514 of 13,514). One run.
- Earlier attempts at 300 creates/s (runs `173748`, `174506`, `174748`, `175037`) failed the test for reasons other than ids: the first lost two instances to a Compose bug in the test script (fixed with `run --no-deps`); the rest saturated the instances' CPU, so one instance answered HTTP 500 (Hikari connection timeouts). In all of them, every create that succeeded had a distinct code (4,021 / 7,910 / 7,685 / 12,338).
