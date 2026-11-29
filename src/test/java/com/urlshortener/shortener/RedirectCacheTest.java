package com.urlshortener.shortener;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import io.micrometer.core.instrument.MeterRegistry;

import jakarta.persistence.EntityManagerFactory;

import org.hibernate.SessionFactory;
import org.hibernate.stat.Statistics;
import org.junit.jupiter.api.Test;
import org.springframework.test.context.TestPropertySource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.data.redis.core.StringRedisTemplate;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

/**
 * INVARIANTS (ADR 0004): a cached link is served without touching Postgres; a cold hot key is
 * loaded from Postgres once, not once per concurrent request; expired links are never cached.
 */
@TestPropertySource(properties = "app.cache.lock-enabled=true") // the lock is off by default (ADR 0004)
class RedirectCacheTest extends AbstractIntegrationTest {

    @Autowired LinkService linkService;
    @Autowired LinkRepository linkRepository;
    @Autowired MeterRegistry meterRegistry;
    @Autowired StringRedisTemplate redis;
    @Autowired EntityManagerFactory entityManagerFactory;
    @Autowired CacheProperties cacheProperties;

    private Statistics stats() {
        return entityManagerFactory.unwrap(SessionFactory.class).getStatistics();
    }

    private String createLink(String url, OffsetDateTime expiresAt) {
        return linkService.create(new CreateLinkRequest(url, expiresAt)).shortCode();
    }

    @Test
    void secondResolveIsServedFromRedisWithoutQueryingPostgres() {
        String code = createLink("https://example.com/cached", null);

        assertThat(linkService.resolve(code)).isEqualTo("https://example.com/cached");
        long queriesAfterFirst = stats().getPrepareStatementCount();

        assertThat(linkService.resolve(code)).isEqualTo("https://example.com/cached");

        assertThat(stats().getPrepareStatementCount())
                .as("second resolve must not prepare any SQL statement")
                .isEqualTo(queriesAfterFirst);
        assertThat(redis.getExpire("link:" + code)).isBetween(1L, 60L);
    }

    @Test
    void expiredLinkIsRejectedAndNotCached() {
        OffsetDateTime past = OffsetDateTime.now(ZoneOffset.UTC).minusMinutes(1);
        long id = linkRepository.nextId();
        String code = Base62.encode(id);
        linkRepository.save(new Link(id, code, "https://example.com/old", past.minusDays(1), past));

        assertThatThrownBy(() -> linkService.resolve(code)).isInstanceOf(LinkExpiredException.class);

        assertThat(redis.hasKey("link:" + code)).isFalse();
    }

    @Test
    void unknownCodeIsNotFoundAndNotCached() {
        assertThatThrownBy(() -> linkService.resolve("zzzzzzzz")).isInstanceOf(LinkNotFoundException.class);

        assertThat(redis.hasKey("link:zzzzzzzz")).isFalse();
    }

    @Test
    void cachedTtlIsCappedAtLinkExpiry() {
        String code = createLink("https://example.com/soon", OffsetDateTime.now(ZoneOffset.UTC).plusSeconds(20));

        linkService.resolve(code);

        assertThat(redis.getExpire("link:" + code)).isBetween(1L, 20L);
    }

    @Test
    void concurrentColdRequestsForOneKeyLoadPostgresOnce() throws Exception {
        String code = createLink("https://example.com/hot", null);
        redis.delete("link:" + code);
        int threads = 32;
        long before = stats().getQueryExecutionCount();
        double winnersBefore = meterRegistry.counter("links.cache.lock", "outcome", "won").count();
        double waitedHitsBefore = meterRegistry.counter("links.cache.lock", "outcome", "waited_hit").count();

        ExecutorService pool = Executors.newFixedThreadPool(threads);
        CountDownLatch go = new CountDownLatch(1);
        List<Future<String>> results = new ArrayList<>();
        for (int i = 0; i < threads; i++) {
            results.add(pool.submit(() -> {
                go.await();
                return linkService.resolve(code);
            }));
        }
        go.countDown();
        for (Future<String> f : results) {
            assertThat(f.get()).isEqualTo("https://example.com/hot");
        }
        pool.shutdown();

        assertThat(stats().getQueryExecutionCount() - before)
                .as("Postgres queries for 32 concurrent cold requests of one key")
                .isEqualTo(1);
        assertThat(meterRegistry.counter("links.cache.lock", "outcome", "won").count() - winnersBefore)
                .isEqualTo(1);
        // Without this, the test also passes if the threads happened to run one after another
        // (the first loads, the rest get plain hits) and the lock-wait path never ran.
        assertThat(meterRegistry.counter("links.cache.lock", "outcome", "waited_hit").count() - waitedHitsBefore)
                .as("requests that lost the lock and were served by the winner's load")
                .isGreaterThanOrEqualTo(1);
    }

    @Test
    void waiterFallsBackToPostgresWhenLockHolderNeverFillsTheCache() {
        String code = createLink("https://example.com/stuck", null);
        String lockKey = "lock:link:" + code;
        // Simulate a winner that took the lock and then hung: the lock stays, the value never appears.
        redis.opsForValue().set(lockKey, "someone-else", Duration.ofSeconds(30));
        long queriesBefore = stats().getQueryExecutionCount();
        double timeoutsBefore = meterRegistry.counter("links.cache.lock", "outcome", "wait_timeout").count();

        try {
            long start = System.nanoTime();
            String url = linkService.resolve(code);
            Duration elapsed = Duration.ofNanos(System.nanoTime() - start);

            assertThat(url).isEqualTo("https://example.com/stuck");
            assertThat(elapsed)
                    .as("waits about lock-wait, not until the 30 s lock expires")
                    .isGreaterThanOrEqualTo(cacheProperties.lockWait())
                    .isLessThan(cacheProperties.lockTtl());
            assertThat(meterRegistry.counter("links.cache.lock", "outcome", "wait_timeout").count() - timeoutsBefore)
                    .isEqualTo(1);
            assertThat(stats().getQueryExecutionCount() - queriesBefore).isEqualTo(1);
            assertThat(redis.hasKey("link:" + code))
                    .as("the fallback load still fills the cache")
                    .isTrue();
            assertThat(redis.opsForValue().get(lockKey))
                    .as("a waiter must not delete a lock it does not own")
                    .isEqualTo("someone-else");
        } finally {
            redis.delete(lockKey);
        }
    }
}
