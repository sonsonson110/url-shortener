package com.urlshortener.shortener;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import eu.rekawek.toxiproxy.Proxy;
import eu.rekawek.toxiproxy.ToxiproxyClient;
import eu.rekawek.toxiproxy.model.ToxicDirection;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.search.Search;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.time.Duration;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.testcontainers.containers.GenericContainer;
import org.testcontainers.containers.Network;
import org.testcontainers.containers.ToxiproxyContainer;

/**
 * INVARIANT (fail-open, RedirectCache): when Redis is unreachable, a redirect still answers 302 with the
 * right Location, served from Postgres; once Redis is back, the cache is used again without a restart.
 *
 * <p>The app reaches Redis only through Toxiproxy, so the test can make Redis "refused" (proxy disabled:
 * connections closed and refused) or "hung" (timeout toxic: the connection stays open, no reply arrives).
 * Uses the real Redis client timeout from application.yml (2 s). Own Redis container and Spring context;
 * Postgres is the shared one from {@link AbstractIntegrationTest}.
 */
@SpringBootTest(properties = "spring.jpa.hibernate.ddl-auto=none")
@AutoConfigureMockMvc
@ActiveProfiles("test")
class RedisFailureTest {

    static final Network NETWORK = Network.newNetwork();

    static final GenericContainer<?> REDIS = new GenericContainer<>("redis:7-alpine")
            .withNetwork(NETWORK).withNetworkAliases("redis");

    // ghcr.io/shopify/toxiproxy is not pullable on the dev host; 2.1.4 is the last Docker Hub release.
    static final ToxiproxyContainer TOXIPROXY = new ToxiproxyContainer("shopify/toxiproxy:2.1.4")
            .withNetwork(NETWORK);

    static final Proxy REDIS_PROXY;

    static {
        REDIS.start();
        TOXIPROXY.start();
        try {
            REDIS_PROXY = new ToxiproxyClient(TOXIPROXY.getHost(), TOXIPROXY.getControlPort())
                    .createProxy("redis", "0.0.0.0:8666", "redis:6379");
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        registry.add("spring.datasource.url", AbstractIntegrationTest.POSTGRES::getJdbcUrl);
        registry.add("spring.datasource.username", AbstractIntegrationTest.POSTGRES::getUsername);
        registry.add("spring.datasource.password", AbstractIntegrationTest.POSTGRES::getPassword);
        registry.add("spring.data.redis.host", TOXIPROXY::getHost);
        registry.add("spring.data.redis.port", () -> TOXIPROXY.getMappedPort(8666));
    }

    @Autowired MockMvc mvc;
    @Autowired LinkService linkService;
    @Autowired MeterRegistry meterRegistry;

    @AfterEach
    void healRedis() throws IOException {
        REDIS_PROXY.enable();
        for (var toxic : REDIS_PROXY.toxics().getAll()) {
            toxic.remove();
        }
    }

    private String createLink(String url) {
        return linkService.create(new CreateLinkRequest(url, null)).shortCode();
    }

    private void expectRedirect(String code, String url) throws Exception {
        mvc.perform(get("/" + code)).andExpect(status().isFound()).andExpect(header().string("Location", url));
    }

    private double cacheCount(String result) {
        return Search.in(meterRegistry).name("links.cache").tag("result", result).counters().stream()
                .mapToDouble(c -> c.count()).sum();
    }

    /** Resolves until a request is served from Redis again; returns how long that took. */
    private Duration awaitCacheHit(String code, String url, Duration limit) throws Exception {
        long start = System.nanoTime();
        while (System.nanoTime() - start < limit.toNanos()) {
            double hits = cacheCount("hit");
            expectRedirect(code, url);
            if (cacheCount("hit") > hits) {
                return Duration.ofNanos(System.nanoTime() - start);
            }
            Thread.sleep(100);
        }
        throw new AssertionError("no cache hit within " + limit + " after Redis came back");
    }

    @Test
    void redisRefusedRedirectsStillWorkFromPostgresAndTheCacheComesBack() throws Exception {
        String url = "https://example.com/redis-refused";
        String code = createLink(url);
        expectRedirect(code, url); // miss: loads and caches
        expectRedirect(code, url); // hit

        double errorsBefore = cacheCount("error");
        REDIS_PROXY.disable();

        expectRedirect(code, url);
        String coldCode = createLink("https://example.com/redis-refused-cold");
        expectRedirect(coldCode, "https://example.com/redis-refused-cold");
        assertThat(cacheCount("error") - errorsBefore)
                .as("each Redis failure is counted, and the request fails open to Postgres")
                .isGreaterThanOrEqualTo(2);

        REDIS_PROXY.enable();
        awaitCacheHit(code, url, Duration.ofSeconds(30));
    }

    @Test
    void redisHungRedirectsStillWorkFromPostgresAfterTheClientTimeout() throws Exception {
        String url = "https://example.com/redis-hung";
        String code = createLink(url);
        expectRedirect(code, url);
        expectRedirect(code, url);

        double errorsBefore = cacheCount("error");
        REDIS_PROXY.toxics().timeout("hang", ToxicDirection.DOWNSTREAM, 0);

        long start = System.nanoTime();
        expectRedirect(code, url);
        Duration took = Duration.ofNanos(System.nanoTime() - start);
        assertThat(took)
                .as("a hung Redis costs about the client timeout (2 s), then the request goes to Postgres")
                .isBetween(Duration.ofMillis(1500), Duration.ofSeconds(10));
        assertThat(cacheCount("error") - errorsBefore).isGreaterThanOrEqualTo(1);

        REDIS_PROXY.toxics().get("hang").remove();
        awaitCacheHit(code, url, Duration.ofSeconds(30));
    }
}
