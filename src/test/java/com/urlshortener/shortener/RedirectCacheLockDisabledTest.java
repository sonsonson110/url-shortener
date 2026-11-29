package com.urlshortener.shortener;

import static org.assertj.core.api.Assertions.assertThat;

import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.search.Search;

import jakarta.persistence.EntityManagerFactory;

import org.hibernate.SessionFactory;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.test.context.TestPropertySource;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

/**
 * {@code app.cache.lock-enabled=false} is plain cache-aside (the v2-redis-cache benchmark): the
 * cache still works, but a cold burst is not collapsed into one Postgres query. This is the
 * counterpart of {@link RedirectCacheTest#concurrentColdRequestsForOneKeyLoadPostgresOnce()} and
 * shows the switch really removes the stampede protection.
 */
@TestPropertySource(properties = "app.cache.lock-enabled=false")
class RedirectCacheLockDisabledTest extends AbstractIntegrationTest {

    @Autowired LinkService linkService;
    @Autowired MeterRegistry meterRegistry;
    @Autowired StringRedisTemplate redis;
    @Autowired EntityManagerFactory entityManagerFactory;

    private long queryCount() {
        return entityManagerFactory.unwrap(SessionFactory.class).getStatistics().getQueryExecutionCount();
    }

    private double lockOutcomes() {
        return Search.in(meterRegistry).name("links.cache.lock").counters().stream()
                .mapToDouble(c -> c.count())
                .sum();
    }

    @Test
    void concurrentColdRequestsForOneKeyEachQueryPostgres() throws Exception {
        String code = linkService.create(new CreateLinkRequest("https://example.com/no-lock", null)).shortCode();
        redis.delete("link:" + code);
        int threads = 32;
        long before = queryCount();
        double lockOutcomesBefore = lockOutcomes();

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
            assertThat(f.get()).isEqualTo("https://example.com/no-lock");
        }
        pool.shutdown();

        assertThat(queryCount() - before)
                .as("without the lock, concurrent misses for one key each query Postgres")
                .isGreaterThan(1);
        assertThat(lockOutcomes() - lockOutcomesBefore)
                .as("the lock path never runs")
                .isZero();
        assertThat(redis.hasKey("lock:link:" + code)).isFalse();
        assertThat(redis.hasKey("link:" + code))
                .as("the cache is still filled")
                .isTrue();
    }
}
