package com.urlshortener.shortener;

import io.lettuce.core.ClientOptions;

import org.springframework.boot.autoconfigure.data.redis.LettuceClientOptionsBuilderCustomizer;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
@EnableConfigurationProperties({ShortenerProperties.class, CacheProperties.class})
class ShortenerConfig {

    /**
     * Redis fails fast (ADR 0005): while the connection is down, Lettuce rejects commands at once
     * instead of queuing them until the command timeout, so a refused Redis costs a redirect almost
     * nothing before it falls back to Postgres. A hung Redis (connection open, no answer) is bounded
     * by the short command timeout ({@code spring.data.redis.timeout}) instead.
     */
    @Bean
    LettuceClientOptionsBuilderCustomizer redisFailFast() {
        return builder -> builder.disconnectedBehavior(ClientOptions.DisconnectedBehavior.REJECT_COMMANDS);
    }
}
