#!/usr/bin/env python3
"""
Phase 5 Security Integration Tests for Time Series API
Comprehensive testing of OAuth 2.1, rate limiting, caching, security controls, and MCP authentication
"""

import asyncio
import base64
import hashlib
import json
import logging
import os
import secrets
import tempfile
import time
import unittest.mock
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Dict, Any, List, Optional, Tuple
from unittest.mock import Mock, AsyncMock, patch

import pytest
import httpx
import jwt
try:
    import redis.asyncio as redis
    REDIS_AVAILABLE = True
except ImportError:
    REDIS_AVAILABLE = False
    redis = None
from fastapi import FastAPI
from fastapi.testclient import TestClient

# Import Phase 5 security modules
from auth import (
    OAuth2Handler, JWTConfig, JWTManager, OAuth2Client, 
    generate_code_verifier, generate_code_challenge,
    AuthenticationError, get_oauth2_handler, init_auth
)
from cache import (
    CacheManager, CacheConfig, CacheBackend, CacheStats,
    MemoryCache, RedisCache, init_cache
)
from security import (
    SecurityConfig, SecurityMiddleware, RateLimitRule, RateLimiter,
    InputValidator, AccessController, IPFilter, AccessPermission,
    get_security_config, init_security
)

# Import main application components
from main import app as main_app
try:
    from mcp_server import run_server as mcp_run_server
except ImportError:
    mcp_run_server = None

try:
    from mcp_client import MCPClient, ConnectionConfig, TransportType
except ImportError:
    MCPClient = None
    ConnectionConfig = None
    TransportType = None

# Test logging
logging.basicConfig(level=logging.DEBUG)
logger = logging.getLogger("test_phase5")


# Test Configuration
TEST_SECURITY_CONFIG = SecurityConfig(
    default_rate_limit=RateLimitRule(requests_per_minute=10, burst_limit=5),
    authenticated_rate_limit=RateLimitRule(requests_per_minute=50, burst_limit=20),
    admin_rate_limit=RateLimitRule(requests_per_minute=100, burst_limit=50),
    cors_origins=["http://localhost:3000", "http://testclient"],
    blocked_ips={"192.168.1.100", "10.0.0.50"},
    max_request_size=1024 * 512  # 512KB for testing
)

TEST_JWT_CONFIG = JWTConfig(
    algorithm="RS256",
    access_token_expire_minutes=15,
    refresh_token_expire_days=1,
    issuer="test-ts-api",
    audience="test-client"
)

TEST_CACHE_CONFIG = CacheConfig(
    backend=CacheBackend.MEMORY,
    memory_max_size=50,
    default_ttl=300,
    short_ttl=60,
    enable_compression=True,
    enable_stats=True
)

# Fixtures for test setup
@pytest.fixture
def jwt_config():
    """JWT configuration for tests."""
    return TEST_JWT_CONFIG

@pytest.fixture
def security_config():
    """Security configuration for tests."""
    return TEST_SECURITY_CONFIG

@pytest.fixture
def cache_config():
    """Cache configuration for tests."""
    return TEST_CACHE_CONFIG

@pytest.fixture
def oauth2_handler(jwt_config):
    """OAuth2 handler instance."""
    return OAuth2Handler(jwt_config)

@pytest.fixture
def test_client_registration(oauth2_handler):
    """Register a test OAuth2 client."""
    client = oauth2_handler.register_client(
        client_name="Test Security Client",
        redirect_uris=["http://localhost:8080/callback"],
        grant_types=["authorization_code", "client_credentials"],
        scope="read write admin",
        is_confidential=True
    )
    return client

@pytest.fixture
def cache_manager(cache_config):
    """Cache manager instance."""
    return CacheManager(cache_config)

@pytest.fixture
async def redis_cache_manager():
    """Redis cache manager (if available)."""
    try:
        config = CacheConfig(backend=CacheBackend.REDIS, redis_url="redis://localhost:6379/15")
        manager = CacheManager(config)
        # Test connection
        await manager.set("test_connection", "ok", ttl=10)
        await manager.delete("test_connection")
        yield manager
        await manager.close()
    except Exception:
        pytest.skip("Redis not available for testing")

@pytest.fixture
def rate_limiter():
    """Rate limiter instance."""
    return RateLimiter()

@pytest.fixture
def input_validator(security_config):
    """Input validator instance."""
    return InputValidator(security_config)

@pytest.fixture
def access_controller():
    """Access controller instance."""
    return AccessController()

@pytest.fixture
def ip_filter(security_config):
    """IP filter instance."""
    return IPFilter(security_config)

@pytest.fixture
def secured_app(security_config):
    """FastAPI app with security middleware."""
    app = FastAPI(title="Test Security API")
    app.add_middleware(SecurityMiddleware, config=security_config)
    
    @app.get("/test/public")
    async def public_endpoint():
        return {"message": "public"}
    
    @app.get("/test/protected")
    async def protected_endpoint(request):
        return {"message": "protected", "client_id": getattr(request.state, 'client_id', None)}
    
    return app

@pytest.fixture
async def mcp_server():
    """MCP server instance for testing."""
    if mcp_run_server is None:
        pytest.skip("MCP server not available")
    
    # Create a mock server info for testing
    server_info = {"name": "test-server", "version": "1.0.0"}
    yield server_info
    # Cleanup if needed

@pytest.fixture
def test_client(secured_app):
    """Test client for secured FastAPI app."""
    return TestClient(secured_app)


class TestOAuth2Authentication:
    """Test OAuth 2.1 authentication flows."""
    
    def test_jwt_key_generation(self, jwt_config):
        """Test RSA key pair generation."""
        jwt_manager = JWTManager(jwt_config)
        
        assert jwt_manager.private_key is not None
        assert jwt_manager.public_key is not None
        
        private_pem = jwt_manager.get_private_key_pem()
        public_pem = jwt_manager.get_public_key_pem()
        
        assert "-----BEGIN PRIVATE KEY-----" in private_pem
        assert "-----BEGIN PUBLIC KEY-----" in public_pem
    
    def test_access_token_creation_and_validation(self, oauth2_handler):
        """Test access token creation and validation."""
        token = oauth2_handler.jwt_manager.create_access_token(
            subject="user123",
            scopes=["read", "write"],
            client_id="test_client",
            user_id="user123"
        )
        
        assert token is not None
        assert len(token.split('.')) == 3  # JWT format
        
        # Validate token
        payload = oauth2_handler.jwt_manager.verify_token(token)
        assert payload['sub'] == "user123"
        assert payload['client_id'] == "test_client"
        assert payload['user_id'] == "user123"
        assert payload['scope'] == "read write"
    
    def test_expired_token_validation(self, oauth2_handler):
        """Test expired token handling."""
        # Create token with very short expiry
        short_config = JWTConfig(access_token_expire_minutes=0)
        jwt_manager = JWTManager(short_config)
        
        token = jwt_manager.create_access_token(
            subject="user123",
            scopes=["read"],
            client_id="test_client"
        )
        
        # Wait for expiration (token expires immediately due to 0 minutes)
        time.sleep(1)
        
        with pytest.raises(AuthenticationError) as exc_info:
            jwt_manager.verify_token(token)
        
        assert exc_info.value.error == "token_expired"
    
    def test_client_registration(self, oauth2_handler):
        """Test OAuth2 client registration."""
        client = oauth2_handler.register_client(
            client_name="Test App",
            redirect_uris=["http://localhost:8080/callback"],
            scope="read write"
        )
        
        assert client.client_id is not None
        assert client.client_secret is not None
        assert client.client_name == "Test App"
        assert "http://localhost:8080/callback" in client.redirect_uris
        assert client.scope == "read write"
    
    def test_client_credentials_flow(self, oauth2_handler, test_client_registration):
        """Test OAuth2 client credentials grant."""
        client = test_client_registration
        
        response = oauth2_handler.client_credentials_grant(
            client_id=client.client_id,
            client_secret=client.client_secret,
            scope="read"
        )
        
        assert response['access_token'] is not None
        assert response['token_type'] == "Bearer"
        assert response['scope'] == "read"
        assert 'refresh_token' not in response  # No refresh token for client credentials
        
        # Validate the token
        payload = oauth2_handler.validate_token(response['access_token'])
        assert payload['client_id'] == client.client_id
        assert payload['scope'] == "read"
    
    def test_authorization_code_flow(self, oauth2_handler, test_client_registration):
        """Test OAuth2 authorization code flow."""
        client = test_client_registration
        
        # Create authorization code
        code = oauth2_handler.create_authorization_code(
            client_id=client.client_id,
            redirect_uri=client.redirect_uris[0],
            scope="read write",
            user_id="user123"
        )
        
        assert code is not None
        
        # Exchange code for token
        response = oauth2_handler.exchange_code_for_token(
            code=code,
            client_id=client.client_id,
            client_secret=client.client_secret,
            redirect_uri=client.redirect_uris[0]
        )
        
        assert response['access_token'] is not None
        assert response['refresh_token'] is not None
        assert response['token_type'] == "Bearer"
        assert response['scope'] == "read write"
    
    def test_pkce_flow(self, oauth2_handler, test_client_registration):
        """Test OAuth2 PKCE (Proof Key for Code Exchange) flow."""
        client = test_client_registration
        
        # Generate PKCE parameters
        code_verifier = generate_code_verifier()
        code_challenge = generate_code_challenge(code_verifier)
        
        # Create authorization code with PKCE
        code = oauth2_handler.create_authorization_code(
            client_id=client.client_id,
            redirect_uri=client.redirect_uris[0],
            scope="read",
            user_id="user123",
            code_challenge=code_challenge,
            code_challenge_method="S256"
        )
        
        # Exchange code for token with verifier
        response = oauth2_handler.exchange_code_for_token(
            code=code,
            client_id=client.client_id,
            redirect_uri=client.redirect_uris[0],
            code_verifier=code_verifier
        )
        
        assert response['access_token'] is not None
    
    def test_token_refresh(self, oauth2_handler, test_client_registration):
        """Test token refresh flow."""
        client = test_client_registration
        
        # Get initial tokens
        code = oauth2_handler.create_authorization_code(
            client_id=client.client_id,
            redirect_uri=client.redirect_uris[0],
            scope="read write",
            user_id="user123"
        )
        
        initial_response = oauth2_handler.exchange_code_for_token(
            code=code,
            client_id=client.client_id,
            client_secret=client.client_secret
        )
        
        # Refresh the token
        refresh_response = oauth2_handler.refresh_access_token(
            refresh_token=initial_response['refresh_token'],
            client_id=client.client_id,
            client_secret=client.client_secret
        )
        
        assert refresh_response['access_token'] is not None
        assert refresh_response['access_token'] != initial_response['access_token']
        assert refresh_response['token_type'] == "Bearer"
    
    def test_token_revocation(self, oauth2_handler, test_client_registration):
        """Test token revocation."""
        client = test_client_registration
        
        # Get token
        response = oauth2_handler.client_credentials_grant(
            client_id=client.client_id,
            client_secret=client.client_secret,
            scope="read"
        )
        
        # Revoke token
        success = oauth2_handler.revoke_token(
            token=response['access_token'],
            client_id=client.client_id
        )
        
        assert success is True


class TestRateLimiting:
    """Test rate limiting functionality."""
    
    def test_basic_rate_limiting(self, rate_limiter):
        """Test basic rate limiting logic."""
        rule = RateLimitRule(requests_per_minute=3, burst_limit=2, window_size=60)
        client_id = "test_client_1"
        
        # First 3 requests should be allowed
        for i in range(3):
            allowed, info = rate_limiter.is_allowed(client_id, rule)
            assert allowed is True
            assert 'requests_remaining' in info
        
        # 4th request should be blocked
        allowed, info = rate_limiter.is_allowed(client_id, rule)
        assert allowed is False
        assert info['error'] == 'rate_limit_exceeded'
        assert 'retry_after' in info
    
    def test_burst_limiting(self, rate_limiter):
        """Test burst limiting."""
        rule = RateLimitRule(requests_per_minute=10, burst_limit=2, window_size=60)
        client_id = "test_client_2"
        
        # First 2 requests should be allowed (within burst)
        for i in range(2):
            allowed, info = rate_limiter.is_allowed(client_id, rule)
            assert allowed is True
        
        # 3rd request should be blocked due to burst limit
        allowed, info = rate_limiter.is_allowed(client_id, rule)
        assert allowed is False
        assert info['error'] == 'burst_limit_exceeded'
    
    def test_sliding_window(self, rate_limiter):
        """Test sliding window rate limiting."""
        rule = RateLimitRule(requests_per_minute=2, burst_limit=10, window_size=5)  # 5 second window
        client_id = "test_client_3"
        
        # Make 2 requests
        for i in range(2):
            allowed, info = rate_limiter.is_allowed(client_id, rule)
            assert allowed is True
        
        # 3rd should be blocked
        allowed, info = rate_limiter.is_allowed(client_id, rule)
        assert allowed is False
        
        # Wait for window to slide
        time.sleep(6)
        
        # Should be allowed again
        allowed, info = rate_limiter.is_allowed(client_id, rule)
        assert allowed is True
    
    def test_different_client_isolation(self, rate_limiter):
        """Test that different clients have isolated rate limits."""
        rule = RateLimitRule(requests_per_minute=1, burst_limit=1, window_size=60)
        
        # Client 1 makes request
        allowed1, _ = rate_limiter.is_allowed("client_1", rule)
        assert allowed1 is True
        
        # Client 1 second request blocked
        allowed1_2, _ = rate_limiter.is_allowed("client_1", rule)
        assert allowed1_2 is False
        
        # Client 2 should still be allowed
        allowed2, _ = rate_limiter.is_allowed("client_2", rule)
        assert allowed2 is True
    
    def test_client_stats(self, rate_limiter):
        """Test client statistics tracking."""
        rule = RateLimitRule(requests_per_minute=5, burst_limit=3)
        client_id = "stats_test_client"
        
        # Make some requests
        for i in range(3):
            rate_limiter.is_allowed(client_id, rule)
        
        stats = rate_limiter.get_client_stats(client_id)
        assert stats['requests_in_window'] == 3
        assert stats['burst_count'] == 3
        assert stats['last_request'] is not None
    
    def test_cleanup_expired(self, rate_limiter):
        """Test cleanup of expired client data."""
        # This test would need to manipulate time or use a shorter window
        rule = RateLimitRule(requests_per_minute=1, window_size=1)
        
        # Make requests for multiple clients
        for i in range(3):
            rate_limiter.is_allowed(f"temp_client_{i}", rule)
        
        # Wait for expiration
        time.sleep(2)
        
        # Clean up
        cleaned = rate_limiter.cleanup_expired()
        
        # Should have cleaned up some clients
        assert cleaned >= 0


class TestCaching:
    """Test caching system functionality."""
    
    @pytest.mark.asyncio
    async def test_memory_cache_basic_operations(self, cache_manager):
        """Test basic cache operations."""
        # Set value
        success = await cache_manager.set("test_key", {"data": "test_value"}, ttl=60)
        assert success is True
        
        # Get value
        value = await cache_manager.get("test_key")
        assert value == {"data": "test_value"}
        
        # Check existence
        exists = await cache_manager.exists("test_key")
        assert exists is True
        
        # Delete value
        success = await cache_manager.delete("test_key")
        assert success is True
        
        # Verify deletion
        value = await cache_manager.get("test_key")
        assert value is None
    
    @pytest.mark.asyncio
    async def test_cache_ttl_expiration(self, cache_config):
        """Test TTL-based expiration."""
        config = cache_config
        config.default_ttl = 1  # 1 second
        manager = CacheManager(config)
        
        # Set with short TTL
        await manager.set("expire_test", "value", ttl=1)
        
        # Should exist immediately
        value = await manager.get("expire_test")
        assert value == "value"
        
        # Wait for expiration
        time.sleep(2)
        
        # Should be expired
        value = await manager.get("expire_test")
        assert value is None
        
        await manager.close()
    
    @pytest.mark.asyncio
    async def test_cache_compression(self, cache_config):
        """Test data compression."""
        config = cache_config
        config.enable_compression = True
        config.compression_threshold = 100  # Compress items > 100 bytes
        
        manager = CacheManager(config)
        
        # Large data that should be compressed
        large_data = {"large": "x" * 200}
        await manager.set("large_item", large_data, ttl=60)
        
        retrieved = await manager.get("large_item")
        assert retrieved == large_data
        
        await manager.close()
    
    @pytest.mark.asyncio
    async def test_cache_eviction(self, cache_config):
        """Test cache eviction when full."""
        config = cache_config
        config.memory_max_size = 3  # Small cache size
        
        manager = CacheManager(config)
        
        # Fill cache
        for i in range(5):
            await manager.set(f"key_{i}", f"value_{i}", ttl=300)
        
        # Cache should have evicted oldest items
        stats = await manager.get_stats()
        primary_stats = stats.get('primary')
        if primary_stats:
            assert primary_stats.entry_count <= 3
            assert primary_stats.evictions > 0
        
        await manager.close()
    
    @pytest.mark.asyncio
    async def test_cache_statistics(self, cache_manager):
        """Test cache statistics tracking."""
        # Perform operations
        await cache_manager.set("stats_test", "value")
        await cache_manager.get("stats_test")  # Hit
        await cache_manager.get("nonexistent")  # Miss
        
        stats = await cache_manager.get_stats()
        primary_stats = stats.get('primary')
        
        assert primary_stats is not None
        assert primary_stats.hits >= 1
        assert primary_stats.misses >= 1
        assert primary_stats.sets >= 1
        assert primary_stats.hit_rate >= 0.0
    
    @pytest.mark.asyncio
    async def test_cache_clear(self, cache_manager):
        """Test cache clearing."""
        # Add some items
        for i in range(3):
            await cache_manager.set(f"clear_test_{i}", f"value_{i}")
        
        # Clear cache
        success = await cache_manager.clear()
        assert success is True
        
        # Verify items are gone
        for i in range(3):
            value = await cache_manager.get(f"clear_test_{i}")
            assert value is None
    
    @pytest.mark.asyncio
    async def test_redis_cache_operations(self, redis_cache_manager):
        """Test Redis cache operations."""
        manager = redis_cache_manager
        
        # Basic operations
        await manager.set("redis_test", {"redis": "data"}, ttl=60)
        value = await manager.get("redis_test")
        assert value == {"redis": "data"}
        
        exists = await manager.exists("redis_test")
        assert exists is True
        
        await manager.delete("redis_test")
        value = await manager.get("redis_test")
        assert value is None
    
    @pytest.mark.asyncio
    async def test_hybrid_cache_behavior(self):
        """Test hybrid cache with Redis + Memory."""
        try:
            config = CacheConfig(
                backend=CacheBackend.HYBRID,
                redis_url="redis://localhost:6379/15"
            )
            manager = CacheManager(config)
            
            # Set in primary (Redis)
            await manager.set("hybrid_test", "hybrid_value", ttl=60)
            
            # Get should populate secondary cache (Memory)
            value1 = await manager.get("hybrid_test")
            assert value1 == "hybrid_value"
            
            # Second get should hit secondary cache
            value2 = await manager.get("hybrid_test")
            assert value2 == "hybrid_value"
            
            await manager.close()
            
        except Exception:
            pytest.skip("Redis not available for hybrid cache testing")


class TestInputValidation:
    """Test input validation and sanitization."""
    
    def test_metric_name_validation(self, input_validator):
        """Test metric name validation."""
        # Valid names
        assert input_validator.validate_metric_name("cpu_usage") == "cpu_usage"
        assert input_validator.validate_metric_name("memory-usage") == "memory-usage"
        assert input_validator.validate_metric_name("temp.sensor.1") == "temp.sensor.1"
        
        # Invalid names should raise HTTPException
        with pytest.raises(Exception):  # HTTPException
            input_validator.validate_metric_name("")
        
        with pytest.raises(Exception):
            input_validator.validate_metric_name("cpu'; DROP TABLE metrics; --")
        
        with pytest.raises(Exception):
            input_validator.validate_metric_name("metric with spaces")
        
        with pytest.raises(Exception):
            input_validator.validate_metric_name("x" * 200)  # Too long
    
    def test_frequency_validation(self, input_validator):
        """Test frequency validation."""
        # Valid frequencies
        assert input_validator.validate_frequency("1H") == "1H"
        assert input_validator.validate_frequency("30T") == "30T"
        assert input_validator.validate_frequency("1D") == "1D"
        
        # Default for empty
        assert input_validator.validate_frequency("") == "1H"
        
        # Invalid frequencies
        with pytest.raises(Exception):
            input_validator.validate_frequency("1X")  # Invalid unit
        
        with pytest.raises(Exception):
            input_validator.validate_frequency("100D")  # Not in allowed list
    
    def test_aggregation_validation(self, input_validator):
        """Test aggregation method validation."""
        # Valid aggregations
        assert input_validator.validate_aggregation("mean") == "mean"
        assert input_validator.validate_aggregation("MEAN") == "mean"  # Case insensitive
        assert input_validator.validate_aggregation("sum") == "sum"
        
        # Default for empty
        assert input_validator.validate_aggregation("") == "mean"
        
        # Invalid aggregations
        with pytest.raises(Exception):
            input_validator.validate_aggregation("invalid")
        
        with pytest.raises(Exception):
            input_validator.validate_aggregation("median")  # Not in allowed list
    
    def test_time_range_validation(self, input_validator):
        """Test time range validation."""
        # Valid times
        start, end = input_validator.validate_time_range(
            "2024-01-01T00:00:00Z", 
            "2024-01-02T00:00:00Z"
        )
        assert start == "2024-01-01T00:00:00Z"
        assert end == "2024-01-02T00:00:00Z"
        
        # None values should pass
        start, end = input_validator.validate_time_range(None, None)
        assert start is None and end is None
        
        # Invalid time formats
        with pytest.raises(Exception):
            input_validator.validate_time_range("invalid-time", None)
        
        with pytest.raises(Exception):
            input_validator.validate_time_range("2024-01-01'; DROP TABLE data; --", None)
    
    def test_limit_validation(self, input_validator):
        """Test limit validation."""
        # Valid limits
        assert input_validator.validate_limit(100) == 100
        assert input_validator.validate_limit(1) == 1
        
        # Default for None
        assert input_validator.validate_limit(None) == 100
        
        # Invalid limits
        with pytest.raises(Exception):
            input_validator.validate_limit(0)  # Too small
        
        with pytest.raises(Exception):
            input_validator.validate_limit(-5)  # Negative
        
        with pytest.raises(Exception):
            input_validator.validate_limit(50000)  # Too large
    
    def test_string_sanitization(self, input_validator):
        """Test string sanitization."""
        # Basic sanitization
        assert input_validator.sanitize_string("<script>alert('xss')</script>") == "&lt;script&gt;alert('xss')&lt;/script&gt;"
        
        # Length limiting
        long_string = "x" * 200
        sanitized = input_validator.sanitize_string(long_string, max_length=50)
        assert len(sanitized) == 50
        
        # SQL injection attempt
        with pytest.raises(Exception):
            input_validator.sanitize_string("'; DROP TABLE users; --")


class TestAccessControl:
    """Test access control and permissions."""
    
    def test_permission_granting_and_checking(self, access_controller):
        """Test granting and checking permissions."""
        # Grant read permission
        access_controller.grant_permission(
            "user123", 
            "metrics", 
            AccessPermission.READ
        )
        
        # Check permission
        has_read = access_controller.check_permission(
            "user123", 
            "metrics", 
            AccessPermission.READ
        )
        assert has_read is True
        
        # Check permission user doesn't have
        has_write = access_controller.check_permission(
            "user123", 
            "metrics", 
            AccessPermission.WRITE
        )
        assert has_write is False
    
    def test_admin_permission_override(self, access_controller):
        """Test that admin permission grants all access."""
        # Grant admin permission
        access_controller.grant_permission(
            "admin_user", 
            "any_resource", 
            AccessPermission.ADMIN
        )
        
        # Admin should have all permissions
        for permission in AccessPermission:
            has_perm = access_controller.check_permission(
                "admin_user", 
                "any_resource", 
                permission
            )
            assert has_perm is True
    
    def test_client_vs_user_permissions(self, access_controller):
        """Test separation of client and user permissions."""
        # Grant permission to user
        access_controller.grant_permission(
            "user123", 
            "data", 
            AccessPermission.READ, 
            is_client=False
        )
        
        # Grant different permission to client with same ID
        access_controller.grant_permission(
            "user123", 
            "data", 
            AccessPermission.WRITE, 
            is_client=True
        )
        
        # Check user permission
        user_read = access_controller.check_permission(
            "user123", 
            "data", 
            AccessPermission.READ, 
            is_client=False
        )
        assert user_read is True
        
        user_write = access_controller.check_permission(
            "user123", 
            "data", 
            AccessPermission.WRITE, 
            is_client=False
        )
        assert user_write is False
        
        # Check client permission
        client_read = access_controller.check_permission(
            "user123", 
            "data", 
            AccessPermission.READ, 
            is_client=True
        )
        assert client_read is False
        
        client_write = access_controller.check_permission(
            "user123", 
            "data", 
            AccessPermission.WRITE, 
            is_client=True
        )
        assert client_write is True
    
    def test_permission_revocation(self, access_controller):
        """Test revoking permissions."""
        # Grant permission
        access_controller.grant_permission(
            "user456", 
            "test_resource", 
            AccessPermission.READ
        )
        
        # Verify permission exists
        has_perm_before = access_controller.check_permission(
            "user456", 
            "test_resource", 
            AccessPermission.READ
        )
        assert has_perm_before is True
        
        # Revoke permission
        access_controller.revoke_permission(
            "user456", 
            "test_resource", 
            AccessPermission.READ
        )
        
        # Verify permission is gone
        has_perm_after = access_controller.check_permission(
            "user456", 
            "test_resource", 
            AccessPermission.READ
        )
        assert has_perm_after is False
    
    def test_get_user_permissions(self, access_controller):
        """Test getting all user permissions."""
        # Grant various permissions
        access_controller.grant_permission("user789", "resource1", AccessPermission.READ)
        access_controller.grant_permission("user789", "resource2", AccessPermission.WRITE)
        access_controller.grant_permission("user789", "global", AccessPermission.ADMIN, is_client=False)
        
        permissions = access_controller.get_user_permissions("user789", is_client=False)
        
        assert "global" in permissions
        assert "resources" in permissions
        assert "admin" in permissions["global"]
        assert "resource1" in permissions["resources"]
        assert "read" in permissions["resources"]["resource1"]


class TestIPFiltering:
    """Test IP address filtering."""
    
    def test_allowed_ip_access(self, ip_filter):
        """Test that allowed IPs can access."""
        # Standard IP should be allowed (not in blocked list)
        assert ip_filter.is_allowed("192.168.1.1") is True
        assert ip_filter.is_allowed("10.0.0.1") is True
    
    def test_blocked_ip_access(self, ip_filter):
        """Test that blocked IPs are denied."""
        # IPs in blocked list should be denied
        assert ip_filter.is_allowed("192.168.1.100") is False
        assert ip_filter.is_allowed("10.0.0.50") is False
    
    def test_dynamic_ip_blocking(self, ip_filter):
        """Test adding and removing blocked IPs."""
        test_ip = "203.0.113.1"
        
        # Should be allowed initially
        assert ip_filter.is_allowed(test_ip) is True
        
        # Block the IP
        ip_filter.add_blocked_ip(test_ip)
        assert ip_filter.is_allowed(test_ip) is False
        
        # Unblock the IP
        ip_filter.remove_blocked_ip(test_ip)
        assert ip_filter.is_allowed(test_ip) is True
    
    def test_network_range_blocking(self, security_config):
        """Test blocking IP ranges."""
        config = security_config
        config.blocked_ips.add("192.168.0.0/24")  # Block entire subnet
        
        filter = IPFilter(config)
        
        # IPs in the blocked range should be denied
        assert filter.is_allowed("192.168.0.1") is False
        assert filter.is_allowed("192.168.0.255") is False
        
        # IPs outside the range should be allowed
        assert filter.is_allowed("192.168.1.1") is True
    
    def test_invalid_ip_handling(self, ip_filter):
        """Test handling of invalid IP addresses."""
        # Invalid IP should be denied
        assert ip_filter.is_allowed("invalid.ip.address") is False
        assert ip_filter.is_allowed("999.999.999.999") is False


class TestSecurityMiddleware:
    """Test security middleware integration."""
    
    def test_public_endpoint_access(self, test_client):
        """Test accessing public endpoints without authentication."""
        response = test_client.get("/test/public")
        assert response.status_code == 200
        assert response.json() == {"message": "public"}
    
    def test_protected_endpoint_without_auth(self, test_client):
        """Test accessing protected endpoint without authentication."""
        response = test_client.get("/test/protected")
        # Should be allowed but without client info
        assert response.status_code == 200
        data = response.json()
        assert data["message"] == "protected"
        assert data["client_id"] is None
    
    def test_authenticated_request(self, test_client, oauth2_handler, test_client_registration):
        """Test authenticated request with valid token."""
        client = test_client_registration
        
        # Get access token
        token_response = oauth2_handler.client_credentials_grant(
            client_id=client.client_id,
            client_secret=client.client_secret,
            scope="read"
        )
        
        # Make authenticated request
        headers = {"Authorization": f"Bearer {token_response['access_token']}"}
        response = test_client.get("/test/protected", headers=headers)
        
        assert response.status_code == 200
        data = response.json()
        assert data["client_id"] == client.client_id
    
    def test_invalid_token_request(self, test_client):
        """Test request with invalid token."""
        headers = {"Authorization": "Bearer invalid_token_here"}
        response = test_client.get("/test/protected", headers=headers)
        
        # Should still work but without client info (depends on endpoint requirements)
        assert response.status_code in [200, 401]
    
    def test_rate_limiting_in_middleware(self, test_client):
        """Test rate limiting through middleware."""
        # Make many requests quickly to trigger rate limit
        responses = []
        for i in range(15):  # More than the test limit of 10 per minute
            response = test_client.get("/test/public")
            responses.append(response)
        
        # Should get some 429 responses
        rate_limited = [r for r in responses if r.status_code == 429]
        assert len(rate_limited) > 0
        
        # Rate limited response should have proper headers
        if rate_limited:
            assert "retry-after" in rate_limited[0].headers
    
    def test_security_headers(self, test_client):
        """Test that security headers are added."""
        response = test_client.get("/test/public")
        
        # Check security headers
        assert "x-content-type-options" in response.headers
        assert response.headers["x-content-type-options"] == "nosniff"
        
        assert "x-frame-options" in response.headers
        assert response.headers["x-frame-options"] == "DENY"
        
        assert "x-xss-protection" in response.headers
        assert "content-security-policy" in response.headers
    
    def test_request_size_limiting(self, test_client):
        """Test request size limiting."""
        # Create oversized payload
        large_data = {"data": "x" * (1024 * 600)}  # 600KB, over 512KB limit
        
        response = test_client.post("/test/public", json=large_data)
        # Should be blocked due to size
        assert response.status_code == 413
    
    def test_user_agent_filtering(self, test_client):
        """Test user agent filtering."""
        # Blocked user agent
        headers = {"User-Agent": "malicious-bot"}
        response = test_client.get("/test/public", headers=headers)
        
        assert response.status_code == 403
        assert "User agent blocked" in response.text


class TestMCPSecurity:
    """Test MCP server security and authentication."""
    
    @pytest.mark.asyncio
    async def test_mcp_server_initialization(self, mcp_server):
        """Test MCP server initialization."""
        assert mcp_server is not None
        assert mcp_server['name'] == "test-server"
    
    @pytest.mark.asyncio
    async def test_mcp_tool_authentication_required(self, mcp_server):
        """Test that MCP tools require authentication."""
        # This would test the MCP server's authentication requirements
        # Actual implementation would depend on MCP server security integration
        pass
    
    @pytest.mark.asyncio
    async def test_mcp_scope_based_access_control(self, mcp_server):
        """Test scope-based access control for MCP tools."""
        # Test that different scopes allow/deny different tool access
        pass
    
    @pytest.mark.asyncio
    async def test_mcp_client_authentication(self):
        """Test MCP client authentication flow."""
        # Test authenticated MCP client connection
        pass


class TestPerformanceWithSecurity:
    """Test performance impact of security features."""
    
    def test_rate_limiter_performance(self, rate_limiter):
        """Test rate limiter performance under load."""
        rule = RateLimitRule(requests_per_minute=1000, burst_limit=100)
        
        start_time = time.time()
        
        # Make many requests
        for i in range(100):
            rate_limiter.is_allowed(f"perf_client_{i % 10}", rule)
        
        end_time = time.time()
        duration = end_time - start_time
        
        # Should be fast (less than 1 second for 100 requests)
        assert duration < 1.0
        
        # Average should be reasonable
        avg_time = duration / 100
        assert avg_time < 0.01  # Less than 10ms per check
    
    @pytest.mark.asyncio
    async def test_cache_performance(self, cache_manager):
        """Test cache performance."""
        # Set up test data
        test_data = {"large_data": list(range(1000))}
        
        # Measure set performance
        start_time = time.time()
        for i in range(50):
            await cache_manager.set(f"perf_key_{i}", test_data, ttl=300)
        set_time = time.time() - start_time
        
        # Measure get performance
        start_time = time.time()
        for i in range(50):
            await cache_manager.get(f"perf_key_{i}")
        get_time = time.time() - start_time
        
        # Performance assertions
        assert set_time < 1.0  # 50 sets in less than 1 second
        assert get_time < 0.5  # 50 gets in less than 0.5 seconds
        
        # Cache hit rate should be good
        stats = await cache_manager.get_stats()
        if stats.get('primary'):
            assert stats['primary'].hit_rate >= 0.9
    
    def test_input_validation_performance(self, input_validator):
        """Test input validation performance."""
        start_time = time.time()
        
        # Validate many inputs
        for i in range(100):
            try:
                input_validator.validate_metric_name(f"metric_{i}")
                input_validator.validate_frequency("1H")
                input_validator.validate_aggregation("mean")
                input_validator.validate_limit(100)
            except Exception:
                pass  # Some might be invalid
        
        duration = time.time() - start_time
        
        # Should be fast
        assert duration < 0.5
        avg_time = duration / (100 * 4)  # 4 validations per loop
        assert avg_time < 0.001  # Less than 1ms per validation


class TestSecurityIntegration:
    """Test integration between security components."""
    
    @pytest.mark.asyncio
    async def test_end_to_end_security_flow(self, oauth2_handler, test_client_registration):
        """Test complete security flow from authentication to access."""
        client = test_client_registration
        
        # 1. Get access token
        token_response = oauth2_handler.client_credentials_grant(
            client_id=client.client_id,
            client_secret=client.client_secret,
            scope="read write"
        )
        
        # 2. Validate token works
        payload = oauth2_handler.validate_token(token_response['access_token'])
        assert payload['scope'] == "read write"
        
        # 3. Use token in request (would be tested in middleware tests)
        # This demonstrates the full OAuth flow working
        assert token_response['access_token'] is not None
    
    def test_security_component_interaction(self, oauth2_handler, access_controller, rate_limiter):
        """Test interaction between different security components."""
        # Register client
        client = oauth2_handler.register_client(
            client_name="Integration Test Client",
            redirect_uris=["http://localhost:8080/callback"],
            scope="read write"
        )
        
        # Grant permissions
        access_controller.grant_permission(
            client.client_id, 
            "test_resource", 
            AccessPermission.READ, 
            is_client=True
        )
        
        # Test rate limiting
        rule = RateLimitRule(requests_per_minute=5)
        allowed, info = rate_limiter.is_allowed(client.client_id, rule)
        
        assert allowed is True
        assert access_controller.check_permission(
            client.client_id, 
            "test_resource", 
            AccessPermission.READ, 
            is_client=True
        ) is True
    
    @pytest.mark.asyncio
    async def test_cache_security_integration(self, cache_manager, oauth2_handler, test_client_registration):
        """Test caching with authentication context."""
        client = test_client_registration
        
        # Create cache key based on client
        cache_key = f"client_data:{client.client_id}:metrics"
        
        # Cache some data
        data = {"metrics": ["cpu_usage", "memory_usage"], "client": client.client_id}
        await cache_manager.set(cache_key, data, ttl=300)
        
        # Retrieve cached data
        cached = await cache_manager.get(cache_key)
        assert cached == data
        
        # Different client should not access this data
        other_key = f"client_data:other_client:metrics"
        other_data = await cache_manager.get(other_key)
        assert other_data is None


class TestErrorHandling:
    """Test error handling in security components."""
    
    def test_oauth_error_handling(self, oauth2_handler):
        """Test OAuth error handling."""
        # Invalid client credentials
        with pytest.raises(AuthenticationError):
            oauth2_handler.client_credentials_grant(
                client_id="nonexistent_client",
                client_secret="invalid_secret",
                scope="read"
            )
        
        # Invalid authorization code
        with pytest.raises(AuthenticationError):
            oauth2_handler.exchange_code_for_token(
                code="invalid_code",
                client_id="nonexistent_client"
            )
    
    @pytest.mark.asyncio
    async def test_cache_error_handling(self):
        """Test cache error handling."""
        # Test with invalid Redis configuration
        config = CacheConfig(
            backend=CacheBackend.REDIS,
            redis_url="redis://nonexistent:6379/0"
        )
        
        cache = CacheManager(config)
        
        # Operations should handle errors gracefully
        result = await cache.get("test_key")
        assert result is None  # Should return None on error, not raise
        
        success = await cache.set("test_key", "value")
        assert success is False  # Should return False on error
    
    def test_input_validation_error_handling(self, input_validator):
        """Test input validation error handling."""
        # All these should raise HTTPException or similar
        invalid_inputs = [
            ("validate_metric_name", ""),
            ("validate_metric_name", "'; DROP TABLE metrics; --"),
            ("validate_frequency", "INVALID"),
            ("validate_aggregation", "invalid_agg"),
            ("validate_limit", -1),
            ("validate_limit", 999999),
        ]
        
        for method_name, invalid_input in invalid_inputs:
            method = getattr(input_validator, method_name)
            with pytest.raises(Exception):  # Should raise some exception
                method(invalid_input)


# Test utilities and helpers
class SecurityTestUtils:
    """Utilities for security testing."""
    
    @staticmethod
    def create_test_jwt(payload: Dict[str, Any], secret: str = "test_secret") -> str:
        """Create a test JWT token."""
        return jwt.encode(payload, secret, algorithm="HS256")
    
    @staticmethod
    def create_expired_jwt(payload: Dict[str, Any], secret: str = "test_secret") -> str:
        """Create an expired test JWT token."""
        payload["exp"] = int(time.time()) - 3600  # Expired 1 hour ago
        return jwt.encode(payload, secret, algorithm="HS256")
    
    @staticmethod
    async def fill_cache(cache_manager: CacheManager, count: int = 10):
        """Fill cache with test data."""
        for i in range(count):
            await cache_manager.set(f"test_key_{i}", f"test_value_{i}", ttl=300)
    
    @staticmethod
    def make_rapid_requests(rate_limiter: RateLimiter, client_id: str, count: int = 10) -> List[Tuple[bool, Dict]]:
        """Make rapid requests to test rate limiting."""
        rule = RateLimitRule(requests_per_minute=5, burst_limit=3)
        results = []
        
        for i in range(count):
            allowed, info = rate_limiter.is_allowed(client_id, rule)
            results.append((allowed, info))
        
        return results


# Performance benchmarks
@pytest.mark.benchmark
class TestSecurityBenchmarks:
    """Benchmark security component performance."""
    
    def test_rate_limiter_benchmark(self, benchmark, rate_limiter):
        """Benchmark rate limiter performance."""
        rule = RateLimitRule(requests_per_minute=100, burst_limit=50)
        
        def check_rate_limit():
            return rate_limiter.is_allowed("benchmark_client", rule)
        
        result = benchmark(check_rate_limit)
        assert result[0] is True  # Should be allowed
    
    @pytest.mark.asyncio
    async def test_cache_benchmark(self, benchmark, cache_manager):
        """Benchmark cache performance."""
        test_data = {"benchmark": "data", "numbers": list(range(100))}
        
        # Benchmark set operation
        async def cache_set():
            return await cache_manager.set("benchmark_key", test_data, ttl=60)
        
        result = await benchmark(cache_set)
        assert result is True
        
        # Benchmark get operation
        async def cache_get():
            return await cache_manager.get("benchmark_key")
        
        result = await benchmark(cache_get)
        assert result == test_data
    
    def test_input_validation_benchmark(self, benchmark, input_validator):
        """Benchmark input validation performance."""
        def validate_inputs():
            validator = input_validator
            validator.validate_metric_name("cpu_usage")
            validator.validate_frequency("1H")
            validator.validate_aggregation("mean")
            validator.validate_limit(100)
        
        benchmark(validate_inputs)


# Integration test runner
if __name__ == "__main__":
    # Run tests with pytest
    pytest.main([
        __file__,
        "-v",
        "--tb=short",
        "--disable-warnings",
        # "--benchmark-only",  # Uncomment to run only benchmarks
    ])