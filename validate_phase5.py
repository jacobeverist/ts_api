#!/usr/bin/env python3
"""
Phase 5 Security Components Validation Script
Quick validation that all Phase 5 security components can be imported and basic functionality works
"""

import sys
import traceback
from typing import Dict, Any, List, Tuple

def validate_component(name: str, test_func) -> Tuple[bool, str]:
    """Validate a single component."""
    try:
        test_func()
        return True, "OK"
    except Exception as e:
        return False, str(e)

def test_auth_module():
    """Test auth module basic functionality."""
    from auth import (
        OAuth2Handler, JWTConfig, JWTManager, 
        generate_code_verifier, generate_code_challenge,
        init_auth
    )
    
    # Test JWT manager
    jwt_config = JWTConfig(algorithm="RS256")
    jwt_manager = JWTManager(jwt_config)
    
    # Test key generation
    private_pem = jwt_manager.get_private_key_pem()
    public_pem = jwt_manager.get_public_key_pem()
    
    assert "-----BEGIN PRIVATE KEY-----" in private_pem
    assert "-----BEGIN PUBLIC KEY-----" in public_pem
    
    # Test token creation and validation
    token = jwt_manager.create_access_token(
        subject="test_user",
        scopes=["read"],
        client_id="test_client"
    )
    
    payload = jwt_manager.verify_token(token)
    assert payload['sub'] == "test_user"
    
    # Test OAuth2 handler
    oauth_handler = OAuth2Handler(jwt_config)
    client = oauth_handler.register_client(
        client_name="Validation Client",
        redirect_uris=["http://localhost:8080/callback"],
        scope="read"
    )
    
    assert client.client_id is not None
    
    # Test PKCE functions
    verifier = generate_code_verifier()
    challenge = generate_code_challenge(verifier)
    
    assert len(verifier) > 40
    assert len(challenge) > 40

def test_cache_module():
    """Test cache module basic functionality."""
    import asyncio
    from cache import (
        CacheManager, CacheConfig, CacheBackend, 
        MemoryCache, generate_cache_key, init_cache
    )
    
    async def test_cache():
        # Test memory cache
        config = CacheConfig(backend=CacheBackend.MEMORY, memory_max_size=10)
        manager = CacheManager(config)
        
        # Basic operations
        await manager.set("test_key", "test_value", ttl=60)
        value = await manager.get("test_key")
        assert value == "test_value"
        
        exists = await manager.exists("test_key")
        assert exists is True
        
        await manager.delete("test_key")
        value = await manager.get("test_key")
        assert value is None
        
        # Test key generation
        key = generate_cache_key("metric", "cpu_usage", limit=100)
        assert len(key) == 32  # MD5 hash length
        
        await manager.close()
    
    asyncio.run(test_cache())

def test_security_module():
    """Test security module basic functionality."""
    from security import (
        SecurityConfig, RateLimiter, InputValidator, 
        AccessController, IPFilter, RateLimitRule, AccessPermission,
        init_security
    )
    
    # Test security config
    config = SecurityConfig()
    assert config.default_rate_limit.requests_per_minute == 100
    
    # Test rate limiter
    rate_limiter = RateLimiter()
    rule = RateLimitRule(requests_per_minute=5, burst_limit=3)
    
    allowed, info = rate_limiter.is_allowed("test_client", rule)
    assert allowed is True
    assert 'requests_remaining' in info
    
    # Test input validator
    validator = InputValidator(config)
    
    valid_metric = validator.validate_metric_name("cpu_usage")
    assert valid_metric == "cpu_usage"
    
    valid_freq = validator.validate_frequency("1H")
    assert valid_freq == "1H"
    
    valid_agg = validator.validate_aggregation("mean")
    assert valid_agg == "mean"
    
    # Test access controller
    controller = AccessController()
    controller.grant_permission("user1", "resource1", AccessPermission.READ)
    
    has_permission = controller.check_permission("user1", "resource1", AccessPermission.READ)
    assert has_permission is True
    
    has_write = controller.check_permission("user1", "resource1", AccessPermission.WRITE)
    assert has_write is False
    
    # Test IP filter
    ip_filter = IPFilter(config)
    assert ip_filter.is_allowed("192.168.1.1") is True

def test_redis_availability():
    """Test Redis availability (optional)."""
    try:
        import redis
        r = redis.Redis(host='localhost', port=6379, db=15, decode_responses=True)
        r.ping()
        return True, "Redis available"
    except Exception as e:
        return False, f"Redis not available: {e}"

def test_integration_imports():
    """Test that all integration test components can be imported."""
    try:
        from test_phase5_integration import (
            TestOAuth2Authentication,
            TestRateLimiting, 
            TestCaching,
            TestInputValidation,
            TestAccessControl,
            TestIPFiltering,
            TEST_SECURITY_CONFIG,
            TEST_JWT_CONFIG,
            TEST_CACHE_CONFIG
        )
        
        # Test config objects
        assert TEST_SECURITY_CONFIG.default_rate_limit.requests_per_minute == 10
        assert TEST_JWT_CONFIG.algorithm == "RS256"
        assert TEST_CACHE_CONFIG.backend.value == "memory"
        
    except ImportError as e:
        # Allow some imports to fail if dependencies aren't available
        if "redis" in str(e).lower() or "mcp" in str(e).lower():
            pass  # These are optional
        else:
            raise

def main():
    """Main validation function."""
    print("=" * 60)
    print("Phase 5 Security Components Validation")
    print("=" * 60)
    
    # List of components to validate
    validations = [
        ("Auth Module (OAuth 2.1)", test_auth_module),
        ("Cache Module", test_cache_module), 
        ("Security Module", test_security_module),
        ("Integration Test Imports", test_integration_imports),
    ]
    
    results = []
    
    for name, test_func in validations:
        print(f"\nTesting {name}...")
        success, message = validate_component(name, test_func)
        results.append((name, success, message))
        
        if success:
            print(f"  ✓ {message}")
        else:
            print(f"  ✗ {message}")
    
    # Test Redis separately (optional)
    print(f"\nTesting Redis Availability (optional)...")
    redis_success, redis_message = test_redis_availability()
    results.append(("Redis", redis_success, redis_message))
    
    if redis_success:
        print(f"  ✓ {redis_message}")
    else:
        print(f"  ⚠ {redis_message}")
    
    # Summary
    print("\n" + "=" * 60)
    print("VALIDATION SUMMARY")
    print("=" * 60)
    
    required_passed = 0
    required_total = len(validations)
    
    for name, success, message in results:
        if name == "Redis":
            continue  # Redis is optional
        
        status = "✓ PASS" if success else "✗ FAIL"
        print(f"{status:8} {name}")
        
        if success:
            required_passed += 1
        else:
            print(f"         Error: {message}")
    
    # Redis status
    redis_result = next((r for r in results if r[0] == "Redis"), None)
    if redis_result:
        status = "✓ AVAILABLE" if redis_result[1] else "⚠ NOT AVAILABLE"
        print(f"{status:8} Redis (optional)")
    
    print(f"\nRequired Components: {required_passed}/{required_total} passed")
    
    if required_passed == required_total:
        print("\n🎉 All Phase 5 security components are working correctly!")
        print("\nNext steps:")
        print("1. Run basic tests: python run_phase5_tests.py oauth -v")
        print("2. Run all tests: python run_phase5_tests.py all -v")
        print("3. Check coverage: python run_phase5_tests.py all --coverage")
        
        if not redis_result[1]:
            print("4. Install Redis for full cache testing (optional)")
        
        return 0
    else:
        print(f"\n❌ {required_total - required_passed} component(s) failed validation!")
        print("\nPlease fix the above errors before running the full test suite.")
        return 1

if __name__ == "__main__":
    sys.exit(main())