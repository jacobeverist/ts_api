#!/usr/bin/env python3
"""
Caching System for Time Series API
Implements Redis and in-memory caching with performance optimization strategies
"""

import asyncio
import hashlib
import json
import pickle
import time
import zlib
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Any, Dict, List, Optional, Union, Tuple, Callable
from functools import wraps
import logging
from contextlib import asynccontextmanager

import pandas as pd
import numpy as np

try:
    import redis.asyncio as redis
    REDIS_AVAILABLE = True
except ImportError:
    REDIS_AVAILABLE = False
    # Create a mock redis module to prevent attribute errors
    class MockRedis:
        class Redis:
            @staticmethod
            def from_url(*args, **kwargs):
                raise ImportError("Redis not available")
        
        @staticmethod
        def from_url(*args, **kwargs):
            raise ImportError("Redis not available")
    
    redis = MockRedis()

logger = logging.getLogger("ts_api.cache")


class CacheBackend(Enum):
    """Available cache backends."""
    MEMORY = "memory"
    REDIS = "redis"
    HYBRID = "hybrid"  # Redis + Memory


class CacheStrategy(Enum):
    """Cache replacement strategies."""
    LRU = "lru"  # Least Recently Used
    LFU = "lfu"  # Least Frequently Used
    TTL = "ttl"  # Time To Live


@dataclass
class CacheConfig:
    """Cache configuration settings."""
    # Backend configuration
    backend: CacheBackend = CacheBackend.MEMORY
    redis_url: str = "redis://localhost:6379/0"
    redis_password: Optional[str] = None
    redis_pool_size: int = 10
    
    # Memory cache configuration
    memory_max_size: int = 100  # Maximum number of items
    memory_max_memory_mb: int = 200  # Maximum memory usage in MB
    
    # TTL configuration
    default_ttl: int = 300  # 5 minutes
    short_ttl: int = 60    # 1 minute
    long_ttl: int = 3600   # 1 hour
    
    # Compression
    enable_compression: bool = True
    compression_threshold: int = 1024  # Compress items larger than 1KB
    compression_level: int = 6
    
    # Performance
    enable_serialization_cache: bool = True
    max_key_length: int = 250
    key_prefix: str = "ts_api:"
    
    # Statistics
    enable_stats: bool = True
    stats_interval: int = 60  # seconds


@dataclass
class CacheEntry:
    """Cache entry with metadata."""
    key: str
    value: Any
    created_at: float
    expires_at: Optional[float] = None
    access_count: int = 0
    last_accessed: float = field(default_factory=time.time)
    size_bytes: int = 0
    is_compressed: bool = False
    
    def __post_init__(self):
        """Initialize computed fields."""
        if self.expires_at is None and hasattr(self.value, '__sizeof__'):
            self.size_bytes = self.value.__sizeof__()
    
    @property
    def is_expired(self) -> bool:
        """Check if entry is expired."""
        return self.expires_at is not None and time.time() > self.expires_at
    
    def touch(self) -> None:
        """Update access statistics."""
        self.access_count += 1
        self.last_accessed = time.time()


@dataclass
class CacheStats:
    """Cache statistics."""
    hits: int = 0
    misses: int = 0
    sets: int = 0
    deletes: int = 0
    evictions: int = 0
    errors: int = 0
    total_size_bytes: int = 0
    entry_count: int = 0
    
    @property
    def hit_rate(self) -> float:
        """Calculate cache hit rate."""
        total = self.hits + self.misses
        return self.hits / total if total > 0 else 0.0
    
    @property
    def size_mb(self) -> float:
        """Get total size in MB."""
        return self.total_size_bytes / (1024 * 1024)


class CacheInterface(ABC):
    """Abstract cache interface."""
    
    @abstractmethod
    async def get(self, key: str) -> Optional[Any]:
        """Get value from cache."""
        pass
    
    @abstractmethod
    async def set(self, key: str, value: Any, ttl: Optional[int] = None) -> bool:
        """Set value in cache."""
        pass
    
    @abstractmethod
    async def delete(self, key: str) -> bool:
        """Delete value from cache."""
        pass
    
    @abstractmethod
    async def clear(self) -> bool:
        """Clear all cache entries."""
        pass
    
    @abstractmethod
    async def exists(self, key: str) -> bool:
        """Check if key exists in cache."""
        pass
    
    @abstractmethod
    async def get_stats(self) -> CacheStats:
        """Get cache statistics."""
        pass


class MemoryCache(CacheInterface):
    """In-memory cache implementation with LRU/LFU support."""
    
    def __init__(self, config: CacheConfig):
        """Initialize memory cache."""
        self.config = config
        self.entries: Dict[str, CacheEntry] = {}
        self.stats = CacheStats()
        self.strategy = CacheStrategy.LRU
        self._lock = asyncio.Lock()
        self._cleanup_task: Optional[asyncio.Task] = None
        self._stats_task: Optional[asyncio.Task] = None
        
        # Start background tasks
        self._start_background_tasks()
        
        logger.info(f"Memory cache initialized with max size: {config.memory_max_size}")
    
    def _start_background_tasks(self):
        """Start background cleanup and stats tasks."""
        self._cleanup_task = asyncio.create_task(self._cleanup_expired())
        if self.config.enable_stats:
            self._stats_task = asyncio.create_task(self._log_stats())
    
    async def _cleanup_expired(self):
        """Background task to clean up expired entries."""
        while True:
            try:
                await asyncio.sleep(60)  # Check every minute
                async with self._lock:
                    expired_keys = [
                        key for key, entry in self.entries.items()
                        if entry.is_expired
                    ]
                    
                    for key in expired_keys:
                        del self.entries[key]
                        self.stats.evictions += 1
                    
                    if expired_keys:
                        logger.debug(f"Cleaned up {len(expired_keys)} expired cache entries")
                        
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in cache cleanup: {e}")
    
    async def _log_stats(self):
        """Background task to log cache statistics."""
        while True:
            try:
                await asyncio.sleep(self.config.stats_interval)
                stats = await self.get_stats()
                logger.info(f"Cache stats - Hits: {stats.hits}, Misses: {stats.misses}, "
                          f"Hit Rate: {stats.hit_rate:.2%}, Size: {stats.size_mb:.1f}MB, "
                          f"Entries: {stats.entry_count}")
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error logging cache stats: {e}")
    
    async def get(self, key: str) -> Optional[Any]:
        """Get value from memory cache."""
        async with self._lock:
            entry = self.entries.get(key)
            
            if entry is None:
                self.stats.misses += 1
                return None
            
            if entry.is_expired:
                del self.entries[key]
                self.stats.misses += 1
                self.stats.evictions += 1
                return None
            
            # Update access statistics
            entry.touch()
            self.stats.hits += 1
            
            # Decompress if needed
            if entry.is_compressed:
                return self._decompress(entry.value)
            
            return entry.value
    
    async def set(self, key: str, value: Any, ttl: Optional[int] = None) -> bool:
        """Set value in memory cache."""
        async with self._lock:
            try:
                # Calculate expiration
                expires_at = None
                if ttl is not None:
                    expires_at = time.time() + ttl
                elif self.config.default_ttl > 0:
                    expires_at = time.time() + self.config.default_ttl
                
                # Compress large values
                compressed_value = value
                is_compressed = False
                if self.config.enable_compression:
                    serialized = pickle.dumps(value)
                    if len(serialized) > self.config.compression_threshold:
                        compressed_value = self._compress(serialized)
                        is_compressed = True
                
                # Create cache entry
                entry = CacheEntry(
                    key=key,
                    value=compressed_value,
                    created_at=time.time(),
                    expires_at=expires_at,
                    is_compressed=is_compressed
                )
                
                # Estimate size
                entry.size_bytes = len(pickle.dumps(compressed_value))
                
                # Evict if necessary
                await self._evict_if_needed(entry.size_bytes)
                
                # Store entry
                self.entries[key] = entry
                self.stats.sets += 1
                
                return True
                
            except Exception as e:
                logger.error(f"Error setting cache entry: {e}")
                self.stats.errors += 1
                return False
    
    async def delete(self, key: str) -> bool:
        """Delete value from memory cache."""
        async with self._lock:
            if key in self.entries:
                del self.entries[key]
                self.stats.deletes += 1
                return True
            return False
    
    async def clear(self) -> bool:
        """Clear all entries from memory cache."""
        async with self._lock:
            count = len(self.entries)
            self.entries.clear()
            self.stats.evictions += count
            logger.info(f"Cleared {count} cache entries")
            return True
    
    async def exists(self, key: str) -> bool:
        """Check if key exists in memory cache."""
        async with self._lock:
            entry = self.entries.get(key)
            return entry is not None and not entry.is_expired
    
    async def get_stats(self) -> CacheStats:
        """Get memory cache statistics."""
        async with self._lock:
            stats = CacheStats(
                hits=self.stats.hits,
                misses=self.stats.misses,
                sets=self.stats.sets,
                deletes=self.stats.deletes,
                evictions=self.stats.evictions,
                errors=self.stats.errors,
                entry_count=len(self.entries),
                total_size_bytes=sum(entry.size_bytes for entry in self.entries.values())
            )
            return stats
    
    async def _evict_if_needed(self, new_entry_size: int):
        """Evict entries if cache is full."""
        # Check entry count limit
        if len(self.entries) >= self.config.memory_max_size:
            await self._evict_entries(1)
        
        # Check memory limit
        current_size = sum(entry.size_bytes for entry in self.entries.values())
        max_size_bytes = self.config.memory_max_memory_mb * 1024 * 1024
        
        if current_size + new_entry_size > max_size_bytes:
            # Evict until we have enough space
            target_size = max_size_bytes - new_entry_size
            while current_size > target_size and self.entries:
                await self._evict_entries(1)
                current_size = sum(entry.size_bytes for entry in self.entries.values())
    
    async def _evict_entries(self, count: int):
        """Evict entries based on strategy."""
        if not self.entries:
            return
        
        if self.strategy == CacheStrategy.LRU:
            # Sort by last accessed time
            sorted_entries = sorted(
                self.entries.items(),
                key=lambda x: x[1].last_accessed
            )
        elif self.strategy == CacheStrategy.LFU:
            # Sort by access count
            sorted_entries = sorted(
                self.entries.items(),
                key=lambda x: x[1].access_count
            )
        else:  # TTL
            # Sort by creation time
            sorted_entries = sorted(
                self.entries.items(),
                key=lambda x: x[1].created_at
            )
        
        # Remove oldest entries
        for i in range(min(count, len(sorted_entries))):
            key = sorted_entries[i][0]
            del self.entries[key]
            self.stats.evictions += 1
    
    def _compress(self, data: bytes) -> bytes:
        """Compress data using zlib."""
        return zlib.compress(data, level=self.config.compression_level)
    
    def _decompress(self, data: bytes) -> Any:
        """Decompress data and unpickle."""
        decompressed = zlib.decompress(data)
        return pickle.loads(decompressed)
    
    async def close(self):
        """Close cache and cleanup resources."""
        if self._cleanup_task and not self._cleanup_task.done():
            self._cleanup_task.cancel()
        if self._stats_task and not self._stats_task.done():
            self._stats_task.cancel()
        
        await self.clear()
        logger.info("Memory cache closed")


class RedisCache(CacheInterface):
    """Redis-based cache implementation."""
    
    def __init__(self, config: CacheConfig):
        """Initialize Redis cache."""
        if not REDIS_AVAILABLE:
            raise ImportError("Redis is not available. Install with: pip install redis")
        
        self.config = config
        self.redis: Optional[redis.Redis] = None
        self.stats = CacheStats()
        self._stats_task: Optional[asyncio.Task] = None
        
        logger.info(f"Redis cache initialized with URL: {config.redis_url}")
    
    async def _connect(self) -> redis.Redis:
        """Get or create Redis connection."""
        if self.redis is None:
            try:
                self.redis = redis.from_url(
                    self.config.redis_url,
                    password=self.config.redis_password,
                    max_connections=self.config.redis_pool_size,
                    decode_responses=False  # We handle binary data
                )
                
                # Test connection
                await self.redis.ping()
                logger.info("Connected to Redis")
                
                # Start stats task
                if self.config.enable_stats and not self._stats_task:
                    self._stats_task = asyncio.create_task(self._log_stats())
                
            except Exception as e:
                logger.error(f"Failed to connect to Redis: {e}")
                self.redis = None
                raise
        
        return self.redis
    
    async def _log_stats(self):
        """Background task to log cache statistics."""
        while True:
            try:
                await asyncio.sleep(self.config.stats_interval)
                stats = await self.get_stats()
                logger.info(f"Redis cache stats - Hits: {stats.hits}, Misses: {stats.misses}, "
                          f"Hit Rate: {stats.hit_rate:.2%}")
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error logging Redis cache stats: {e}")
    
    def _make_key(self, key: str) -> str:
        """Create Redis key with prefix."""
        return f"{self.config.key_prefix}{key}"
    
    def _serialize(self, value: Any) -> bytes:
        """Serialize and optionally compress value."""
        data = pickle.dumps(value)
        
        if self.config.enable_compression and len(data) > self.config.compression_threshold:
            compressed = zlib.compress(data, level=self.config.compression_level)
            # Prepend a flag to indicate compression
            return b'\x01' + compressed
        
        # No compression
        return b'\x00' + data
    
    def _deserialize(self, data: bytes) -> Any:
        """Deserialize and optionally decompress value."""
        if data[0:1] == b'\x01':  # Compressed
            decompressed = zlib.decompress(data[1:])
            return pickle.loads(decompressed)
        else:  # Not compressed
            return pickle.loads(data[1:])
    
    async def get(self, key: str) -> Optional[Any]:
        """Get value from Redis cache."""
        try:
            redis_client = await self._connect()
            redis_key = self._make_key(key)
            
            data = await redis_client.get(redis_key)
            
            if data is None:
                self.stats.misses += 1
                return None
            
            value = self._deserialize(data)
            self.stats.hits += 1
            return value
            
        except Exception as e:
            logger.error(f"Error getting from Redis cache: {e}")
            self.stats.errors += 1
            return None
    
    async def set(self, key: str, value: Any, ttl: Optional[int] = None) -> bool:
        """Set value in Redis cache."""
        try:
            redis_client = await self._connect()
            redis_key = self._make_key(key)
            
            serialized = self._serialize(value)
            
            # Use default TTL if not specified
            if ttl is None:
                ttl = self.config.default_ttl
            
            if ttl > 0:
                await redis_client.setex(redis_key, ttl, serialized)
            else:
                await redis_client.set(redis_key, serialized)
            
            self.stats.sets += 1
            return True
            
        except Exception as e:
            logger.error(f"Error setting Redis cache: {e}")
            self.stats.errors += 1
            return False
    
    async def delete(self, key: str) -> bool:
        """Delete value from Redis cache."""
        try:
            redis_client = await self._connect()
            redis_key = self._make_key(key)
            
            deleted = await redis_client.delete(redis_key)
            if deleted > 0:
                self.stats.deletes += 1
                return True
            return False
            
        except Exception as e:
            logger.error(f"Error deleting from Redis cache: {e}")
            self.stats.errors += 1
            return False
    
    async def clear(self) -> bool:
        """Clear all entries with our prefix from Redis."""
        try:
            redis_client = await self._connect()
            pattern = f"{self.config.key_prefix}*"
            
            # Use scan to avoid blocking Redis
            count = 0
            async for key in redis_client.scan_iter(match=pattern):
                await redis_client.delete(key)
                count += 1
            
            self.stats.evictions += count
            logger.info(f"Cleared {count} Redis cache entries")
            return True
            
        except Exception as e:
            logger.error(f"Error clearing Redis cache: {e}")
            self.stats.errors += 1
            return False
    
    async def exists(self, key: str) -> bool:
        """Check if key exists in Redis cache."""
        try:
            redis_client = await self._connect()
            redis_key = self._make_key(key)
            
            exists = await redis_client.exists(redis_key)
            return exists > 0
            
        except Exception as e:
            logger.error(f"Error checking Redis key existence: {e}")
            self.stats.errors += 1
            return False
    
    async def get_stats(self) -> CacheStats:
        """Get Redis cache statistics."""
        return CacheStats(
            hits=self.stats.hits,
            misses=self.stats.misses,
            sets=self.stats.sets,
            deletes=self.stats.deletes,
            evictions=self.stats.evictions,
            errors=self.stats.errors
        )
    
    async def close(self):
        """Close Redis connection."""
        if self._stats_task and not self._stats_task.done():
            self._stats_task.cancel()
        
        if self.redis:
            await self.redis.close()
            self.redis = None
        
        logger.info("Redis cache connection closed")


class CacheManager:
    """High-level cache manager with multiple backends."""
    
    def __init__(self, config: CacheConfig):
        """Initialize cache manager."""
        self.config = config
        self.primary_cache: Optional[CacheInterface] = None
        self.secondary_cache: Optional[CacheInterface] = None
        
        self._initialize_caches()
        logger.info(f"Cache manager initialized with backend: {config.backend.value}")
    
    def _initialize_caches(self):
        """Initialize cache backends based on configuration."""
        if self.config.backend == CacheBackend.MEMORY:
            self.primary_cache = MemoryCache(self.config)
        
        elif self.config.backend == CacheBackend.REDIS:
            self.primary_cache = RedisCache(self.config)
        
        elif self.config.backend == CacheBackend.HYBRID:
            # Redis as primary, Memory as secondary (L2 cache)
            self.primary_cache = RedisCache(self.config)
            self.secondary_cache = MemoryCache(self.config)
    
    async def get(self, key: str) -> Optional[Any]:
        """Get value from cache (trying all available backends)."""
        # Try secondary cache first (if available)
        if self.secondary_cache:
            value = await self.secondary_cache.get(key)
            if value is not None:
                return value
        
        # Try primary cache
        if self.primary_cache:
            value = await self.primary_cache.get(key)
            if value is not None:
                # Store in secondary cache if available
                if self.secondary_cache:
                    await self.secondary_cache.set(key, value, self.config.short_ttl)
                return value
        
        return None
    
    async def set(self, key: str, value: Any, ttl: Optional[int] = None) -> bool:
        """Set value in cache (all backends)."""
        success = True
        
        # Set in primary cache
        if self.primary_cache:
            success &= await self.primary_cache.set(key, value, ttl)
        
        # Set in secondary cache with shorter TTL
        if self.secondary_cache:
            secondary_ttl = min(ttl or self.config.default_ttl, self.config.short_ttl)
            success &= await self.secondary_cache.set(key, value, secondary_ttl)
        
        return success
    
    async def delete(self, key: str) -> bool:
        """Delete value from all caches."""
        success = True
        
        if self.primary_cache:
            success &= await self.primary_cache.delete(key)
        
        if self.secondary_cache:
            success &= await self.secondary_cache.delete(key)
        
        return success
    
    async def clear(self) -> bool:
        """Clear all caches."""
        success = True
        
        if self.primary_cache:
            success &= await self.primary_cache.clear()
        
        if self.secondary_cache:
            success &= await self.secondary_cache.clear()
        
        return success
    
    async def exists(self, key: str) -> bool:
        """Check if key exists in any cache."""
        if self.secondary_cache:
            if await self.secondary_cache.exists(key):
                return True
        
        if self.primary_cache:
            return await self.primary_cache.exists(key)
        
        return False
    
    async def get_stats(self) -> Dict[str, CacheStats]:
        """Get statistics from all cache backends."""
        stats = {}
        
        if self.primary_cache:
            stats['primary'] = await self.primary_cache.get_stats()
        
        if self.secondary_cache:
            stats['secondary'] = await self.secondary_cache.get_stats()
        
        return stats
    
    async def close(self):
        """Close all cache connections."""
        if self.primary_cache:
            await self.primary_cache.close()
        
        if self.secondary_cache:
            await self.secondary_cache.close()
        
        logger.info("Cache manager closed")


# Utility functions for cache key generation
def generate_cache_key(*args, **kwargs) -> str:
    """Generate consistent cache key from arguments."""
    # Create string representation
    key_parts = []
    
    # Add positional arguments
    for arg in args:
        if isinstance(arg, (str, int, float, bool)):
            key_parts.append(str(arg))
        else:
            # Use hash for complex objects
            key_parts.append(str(hash(str(arg))))
    
    # Add keyword arguments (sorted for consistency)
    for k, v in sorted(kwargs.items()):
        if isinstance(v, (str, int, float, bool, type(None))):
            key_parts.append(f"{k}={v}")
        else:
            key_parts.append(f"{k}={hash(str(v))}")
    
    # Join and hash
    key_string = "|".join(key_parts)
    return hashlib.md5(key_string.encode()).hexdigest()


def cache_result(ttl: int = 300, key_prefix: str = "result"):
    """Decorator to cache function results."""
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        async def wrapper(*args, **kwargs):
            # Get cache manager (assume it's available globally or in context)
            cache_manager = get_cache_manager()
            if not cache_manager:
                return await func(*args, **kwargs)
            
            # Generate cache key
            cache_key = f"{key_prefix}:{func.__name__}:{generate_cache_key(*args, **kwargs)}"
            
            # Try to get from cache
            cached_result = await cache_manager.get(cache_key)
            if cached_result is not None:
                return cached_result
            
            # Execute function and cache result
            result = await func(*args, **kwargs)
            await cache_manager.set(cache_key, result, ttl)
            
            return result
        return wrapper
    return decorator


# Global cache manager instance
_cache_manager: Optional[CacheManager] = None


def get_cache_manager() -> Optional[CacheManager]:
    """Get global cache manager instance."""
    return _cache_manager


def init_cache(config: Optional[CacheConfig] = None) -> CacheManager:
    """Initialize global cache manager."""
    global _cache_manager
    
    cache_config = config or CacheConfig()
    _cache_manager = CacheManager(cache_config)
    
    logger.info("Cache system initialized")
    return _cache_manager


if __name__ == "__main__":
    # Example usage and testing
    import asyncio
    logging.basicConfig(level=logging.DEBUG)
    
    async def test_cache():
        # Test memory cache
        config = CacheConfig(backend=CacheBackend.MEMORY, memory_max_size=10)
        cache_manager = init_cache(config)
        
        # Test basic operations
        await cache_manager.set("test_key", {"data": "test_value"}, ttl=60)
        
        value = await cache_manager.get("test_key")
        print(f"Retrieved value: {value}")
        
        exists = await cache_manager.exists("test_key")
        print(f"Key exists: {exists}")
        
        # Test cache miss
        missing = await cache_manager.get("missing_key")
        print(f"Missing key: {missing}")
        
        # Get statistics
        stats = await cache_manager.get_stats()
        print(f"Cache stats: {stats}")
        
        # Test DataFrame caching
        df = pd.DataFrame({
            'timestamp': pd.date_range('2023-01-01', periods=1000, freq='1H'),
            'value': np.random.randn(1000)
        })
        
        await cache_manager.set("dataframe", df, ttl=300)
        cached_df = await cache_manager.get("dataframe")
        print(f"DataFrame cached successfully: {cached_df is not None}")
        
        # Cleanup
        await cache_manager.close()
    
    # Run test
    asyncio.run(test_cache())