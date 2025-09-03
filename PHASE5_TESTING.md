# Phase 5 Security Integration Testing

This document describes the comprehensive testing suite for Phase 5 security features including OAuth 2.1 authentication, rate limiting, caching, security controls, and MCP authentication.

## Test Overview

The Phase 5 integration tests validate:

- **OAuth 2.1 Authentication**: JWT tokens, PKCE flow, client credentials, token refresh
- **Rate Limiting**: Request throttling, burst control, sliding windows
- **Caching System**: Redis/memory backends, TTL, compression, eviction
- **Security Headers**: CORS, CSP, XSS protection middleware
- **Input Validation**: Parameter sanitization, injection prevention
- **Access Control**: Permission management, scope-based authorization
- **IP Filtering**: Allow/block lists, network ranges
- **MCP Security**: Tool authentication, scope-based access control
- **Performance Impact**: Security overhead measurement
- **Error Handling**: Graceful failure scenarios

## Quick Start

### 1. Install Dependencies

```bash
# Install all Phase 5 dependencies
pip install -r requirements.txt

# Verify installation
python run_phase5_tests.py --check-deps
```

### 2. Start Redis (Optional)

```bash
# Start Redis for cache testing
redis-server --port 6379

# Or use Docker
docker run -d -p 6379:6379 redis:7-alpine
```

### 3. Run Tests

```bash
# Run all Phase 5 tests
python run_phase5_tests.py all -v

# Run specific test categories
python run_phase5_tests.py oauth -v
python run_phase5_tests.py cache -v
python run_phase5_tests.py security -v

# Skip Redis tests if unavailable
python run_phase5_tests.py all --skip-redis
```

## Test Categories

### OAuth 2.1 Authentication (`oauth`)

Tests the complete OAuth 2.1 implementation:

```bash
python run_phase5_tests.py oauth -v
```

**Covers:**
- RSA key pair generation and JWT signing
- Access token creation and validation
- Authorization code flow
- Client credentials grant
- PKCE (Proof Key for Code Exchange) flow
- Token refresh and revocation
- Expired token handling
- Client registration and authentication

**Key Tests:**
- `test_jwt_key_generation()` - RSA key generation
- `test_access_token_creation_and_validation()` - JWT lifecycle
- `test_authorization_code_flow()` - Standard OAuth flow
- `test_pkce_flow()` - PKCE security extension
- `test_client_credentials_flow()` - Service-to-service auth
- `test_token_refresh()` - Token renewal
- `test_token_revocation()` - Token invalidation

### Caching System (`cache`)

Tests memory and Redis caching implementations:

```bash
python run_phase5_tests.py cache -v
```

**Covers:**
- Memory cache with LRU eviction
- Redis cache with compression
- Hybrid cache (Redis + Memory L2)
- TTL-based expiration
- Cache statistics and monitoring
- Data compression for large objects
- Cache clearing and cleanup

**Key Tests:**
- `test_memory_cache_basic_operations()` - CRUD operations
- `test_cache_ttl_expiration()` - Time-based expiration
- `test_cache_compression()` - Data compression
- `test_cache_eviction()` - Memory management
- `test_redis_cache_operations()` - Redis backend
- `test_hybrid_cache_behavior()` - Multi-tier caching

### Rate Limiting (`rate-limit`)

Tests request throttling and burst control:

```bash
python run_phase5_tests.py rate-limit -v
```

**Covers:**
- Sliding window rate limiting
- Burst request handling
- Per-client isolation
- Rate limit statistics
- Cleanup of expired data
- Different rate rules per user type

**Key Tests:**
- `test_basic_rate_limiting()` - Request throttling
- `test_burst_limiting()` - Burst protection
- `test_sliding_window()` - Time window behavior
- `test_different_client_isolation()` - Client separation
- `test_client_stats()` - Usage statistics

### Security Controls (`security`)

Tests input validation, access control, and IP filtering:

```bash
python run_phase5_tests.py security -v
```

**Covers:**
- Input sanitization and validation
- SQL injection prevention
- Access control and permissions
- IP address filtering and blocking
- Security middleware integration
- Request size limiting
- User agent filtering

**Key Tests:**
- `test_metric_name_validation()` - Parameter validation
- `test_string_sanitization()` - XSS prevention
- `test_permission_granting_and_checking()` - Access control
- `test_ip_filtering()` - Network security
- `test_security_headers()` - HTTP security headers
- `test_request_size_limiting()` - DoS protection

### MCP Security (`mcp`)

Tests MCP server authentication and authorization:

```bash
python run_phase5_tests.py mcp -v
```

**Covers:**
- MCP tool authentication requirements
- Scope-based access control for tools
- Client authentication flows
- Resource access permissions

**Key Tests:**
- `test_mcp_server_initialization()` - Server setup
- `test_mcp_tool_authentication_required()` - Auth enforcement
- `test_mcp_scope_based_access_control()` - Permission scoping

### Performance Testing (`performance`)

Tests security feature performance impact:

```bash
python run_phase5_tests.py performance -v
```

**Covers:**
- Rate limiter performance under load
- Cache operation speed
- Input validation overhead
- Security middleware latency
- Benchmark comparisons

**Key Tests:**
- `test_rate_limiter_performance()` - Throughput testing
- `test_cache_performance()` - Response time measurement
- `test_input_validation_performance()` - Validation overhead

### Integration Testing (`integration`)

Tests end-to-end security workflows:

```bash
python run_phase5_tests.py integration -v
```

**Covers:**
- Complete authentication flows
- Security component interaction
- Cache-authentication integration
- Multi-layer security validation

**Key Tests:**
- `test_end_to_end_security_flow()` - Complete OAuth flow
- `test_security_component_interaction()` - Component integration
- `test_cache_security_integration()` - Authenticated caching

### Error Handling (`errors`)

Tests graceful failure scenarios:

```bash
python run_phase5_tests.py errors -v
```

**Covers:**
- Authentication error handling
- Cache failure recovery
- Input validation errors
- Network failure scenarios

**Key Tests:**
- `test_oauth_error_handling()` - Auth failures
- `test_cache_error_handling()` - Cache failures
- `test_input_validation_error_handling()` - Invalid inputs

## Advanced Usage

### Coverage Reports

Generate detailed coverage reports:

```bash
# Run tests with coverage
python run_phase5_tests.py all --coverage

# View HTML report
open htmlcov/index.html
```

### Performance Benchmarks

Run performance benchmarks:

```bash
# Run benchmarks only
python run_phase5_tests.py --benchmarks

# Compare performance
python run_phase5_tests.py performance -v
```

### Continuous Integration

Example CI configuration:

```yaml
# .github/workflows/phase5-security.yml
name: Phase 5 Security Tests

on: [push, pull_request]

jobs:
  security-tests:
    runs-on: ubuntu-latest
    
    services:
      redis:
        image: redis:7-alpine
        ports:
          - 6379:6379
    
    steps:
    - uses: actions/checkout@v4
    - uses: actions/setup-python@v4
      with:
        python-version: '3.10'
    
    - name: Install dependencies
      run: pip install -r requirements.txt
    
    - name: Run Phase 5 tests
      run: python run_phase5_tests.py all --coverage -v
    
    - name: Upload coverage
      uses: codecov/codecov-action@v3
```

### Docker Testing

Run tests in Docker:

```dockerfile
FROM python:3.10-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Run tests
CMD ["python", "run_phase5_tests.py", "all", "--skip-redis"]
```

## Test Configuration

### Environment Variables

Configure tests with environment variables:

```bash
# Redis configuration
export REDIS_URL="redis://localhost:6379/15"
export REDIS_PASSWORD="test-password"

# Test configuration
export TEST_VERBOSE=1
export TEST_SKIP_REDIS=0
export TEST_PARALLEL=1
```

### Custom Test Selection

Use pytest markers to run specific tests:

```bash
# Run only OAuth tests
pytest test_phase5_integration.py -m oauth

# Run fast tests only
pytest test_phase5_integration.py -m "not slow"

# Run Redis tests only
pytest test_phase5_integration.py -m redis
```

### Debugging Tests

Debug failing tests:

```bash
# Run with debugging output
python run_phase5_tests.py oauth -v -s

# Run single test
pytest test_phase5_integration.py::TestOAuth2Authentication::test_jwt_key_generation -v -s

# Drop into debugger on failure
pytest --pdb test_phase5_integration.py
```

## Test Data and Fixtures

The test suite uses several fixtures for setup:

- `jwt_config` - JWT configuration for tests
- `security_config` - Security settings
- `cache_config` - Cache configuration
- `oauth2_handler` - OAuth2 handler instance
- `test_client_registration` - Pre-registered OAuth client
- `cache_manager` - Cache manager instance
- `redis_cache_manager` - Redis cache (if available)
- `rate_limiter` - Rate limiting instance
- `secured_app` - FastAPI app with security middleware

## Troubleshooting

### Common Issues

**Redis Connection Errors:**
```bash
# Check Redis status
redis-cli ping

# Use memory cache only
python run_phase5_tests.py cache --skip-redis
```

**JWT Key Errors:**
- Ensure cryptography package is installed
- Check RSA key generation in logs

**Rate Limiting Flakiness:**
- Tests use time-based windows
- Run tests sequentially if needed

**Permission Errors:**
- Check file permissions on test files
- Ensure test database isolation

### Performance Issues

**Slow Tests:**
```bash
# Run performance tests to identify bottlenecks
python run_phase5_tests.py performance -v

# Profile specific tests
pytest --profile test_phase5_integration.py
```

**Memory Usage:**
- Monitor cache memory usage
- Check for memory leaks in long-running tests

## Test Metrics

The test suite tracks several metrics:

- **Test Count**: 50+ comprehensive tests
- **Coverage**: >90% code coverage target
- **Performance**: <100ms average per test
- **Success Rate**: >99% pass rate expected

### Expected Performance

| Test Category | Expected Duration | Notes |
|---------------|------------------|-------|
| OAuth | <10 seconds | RSA key generation |
| Cache | <15 seconds | Redis operations |
| Rate Limiting | <5 seconds | Time-based tests |
| Security | <10 seconds | Validation overhead |
| MCP | <5 seconds | Server setup |
| Performance | <30 seconds | Load testing |
| Integration | <20 seconds | End-to-end flows |

## Contributing

When adding new security tests:

1. Follow the existing test patterns
2. Use appropriate pytest fixtures
3. Add proper test markers
4. Include both positive and negative test cases
5. Document any external dependencies
6. Update this documentation

### Test Naming Convention

- `test_<feature>_<scenario>()` - Basic functionality
- `test_<feature>_error_handling()` - Error scenarios  
- `test_<feature>_performance()` - Performance tests
- `test_<feature>_integration()` - Integration tests

### Adding New Test Categories

1. Create new test class in `test_phase5_integration.py`
2. Add test runner method in `run_phase5_tests.py`
3. Add CLI option and documentation
4. Update pytest markers and configuration

This comprehensive test suite ensures the security features of Phase 5 work correctly individually and in integration, providing confidence in the system's security posture.