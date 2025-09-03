#!/usr/bin/env python3
"""
Security Controls for Time Series API
Implements rate limiting, access controls, input validation, and security headers
"""

import asyncio
import hashlib
import html
import ipaddress
import re
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Set, Union
from functools import wraps
import logging

from fastapi import HTTPException, Request, Response
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
import httpx

from auth import get_oauth2_handler, AuthenticationError

logger = logging.getLogger("ts_api.security")


class SecurityLevel(Enum):
    """Security levels for different operations."""
    PUBLIC = "public"
    AUTHENTICATED = "authenticated"
    ADMIN = "admin"
    SYSTEM = "system"


class AccessPermission(Enum):
    """Access permissions for resources."""
    READ = "read"
    WRITE = "write"
    DELETE = "delete"
    ADMIN = "admin"


@dataclass
class RateLimitRule:
    """Rate limiting rule configuration."""
    requests_per_minute: int = 100
    requests_per_hour: int = 1000
    burst_limit: int = 10
    window_size: int = 60  # seconds


@dataclass
class SecurityConfig:
    """Security configuration settings."""
    # Rate limiting
    default_rate_limit: RateLimitRule = field(default_factory=RateLimitRule)
    authenticated_rate_limit: RateLimitRule = field(default_factory=lambda: RateLimitRule(500, 5000, 50))
    admin_rate_limit: RateLimitRule = field(default_factory=lambda: RateLimitRule(1000, 10000, 100))
    
    # Security headers
    enable_security_headers: bool = True
    cors_origins: List[str] = field(default_factory=lambda: ["http://localhost:3000", "http://localhost:8080"])
    cors_methods: List[str] = field(default_factory=lambda: ["GET", "POST", "PUT", "DELETE", "OPTIONS"])
    cors_headers: List[str] = field(default_factory=lambda: ["*"])
    
    # Input validation
    max_query_length: int = 1000
    max_metric_name_length: int = 100
    allowed_aggregations: Set[str] = field(default_factory=lambda: {"mean", "sum", "min", "max", "count", "std"})
    allowed_frequencies: Set[str] = field(default_factory=lambda: {"1T", "5T", "15T", "30T", "1H", "6H", "12H", "1D"})
    
    # IP filtering
    blocked_ips: Set[str] = field(default_factory=set)
    allowed_ips: Optional[Set[str]] = None  # None means all IPs allowed
    
    # Content filtering
    max_request_size: int = 1024 * 1024  # 1MB
    blocked_user_agents: Set[str] = field(default_factory=lambda: {"bot", "crawler", "scraper"})


class RateLimiter:
    """Sliding window rate limiter with burst support."""
    
    def __init__(self):
        """Initialize rate limiter."""
        self.clients: Dict[str, Dict[str, deque]] = defaultdict(lambda: {
            'requests': deque(),
            'burst_count': 0,
            'last_burst_reset': time.time()
        })
    
    def is_allowed(self, client_id: str, rule: RateLimitRule) -> tuple[bool, Dict[str, Any]]:
        """Check if request is allowed under rate limit."""
        now = time.time()
        client_data = self.clients[client_id]
        requests = client_data['requests']
        
        # Clean old requests outside the window
        cutoff_time = now - rule.window_size
        while requests and requests[0] < cutoff_time:
            requests.popleft()
        
        # Reset burst count if enough time has passed
        if now - client_data['last_burst_reset'] >= rule.window_size:
            client_data['burst_count'] = 0
            client_data['last_burst_reset'] = now
        
        # Check burst limit
        if client_data['burst_count'] >= rule.burst_limit:
            return False, {
                'error': 'burst_limit_exceeded',
                'retry_after': rule.window_size - (now - client_data['last_burst_reset'])
            }
        
        # Check rate limit
        if len(requests) >= rule.requests_per_minute:
            oldest_request = requests[0]
            retry_after = rule.window_size - (now - oldest_request)
            return False, {
                'error': 'rate_limit_exceeded',
                'retry_after': retry_after
            }
        
        # Allow request
        requests.append(now)
        client_data['burst_count'] += 1
        
        return True, {
            'requests_remaining': rule.requests_per_minute - len(requests),
            'reset_time': int(now + rule.window_size)
        }
    
    def get_client_stats(self, client_id: str) -> Dict[str, Any]:
        """Get rate limiting stats for a client."""
        client_data = self.clients.get(client_id, {'requests': deque(), 'burst_count': 0})
        
        return {
            'requests_in_window': len(client_data['requests']),
            'burst_count': client_data['burst_count'],
            'last_request': client_data['requests'][-1] if client_data['requests'] else None
        }
    
    def cleanup_expired(self) -> int:
        """Clean up expired client data."""
        now = time.time()
        expired_clients = []
        
        for client_id, data in self.clients.items():
            # Remove old requests
            cutoff_time = now - 3600  # 1 hour
            while data['requests'] and data['requests'][0] < cutoff_time:
                data['requests'].popleft()
            
            # Mark client for removal if no recent activity
            if not data['requests'] and now - data['last_burst_reset'] > 3600:
                expired_clients.append(client_id)
        
        for client_id in expired_clients:
            del self.clients[client_id]
        
        return len(expired_clients)


class InputValidator:
    """Input validation and sanitization."""
    
    def __init__(self, config: SecurityConfig):
        """Initialize input validator."""
        self.config = config
        
        # Compile regex patterns for performance
        self.metric_name_pattern = re.compile(r'^[a-zA-Z0-9_\-\.]+$')
        self.frequency_pattern = re.compile(r'^\d*[BSTDHWM]$', re.IGNORECASE)
        self.sql_injection_patterns = [
            re.compile(pattern, re.IGNORECASE) for pattern in [
                r'\b(union|select|insert|update|delete|drop|create|alter)\b',
                r'[\'";]',
                r'--',
                r'/\*',
                r'\*/',
                r'@@',
                r'xp_'
            ]
        ]
    
    def validate_metric_name(self, metric_name: str) -> str:
        """Validate and sanitize metric name."""
        if not metric_name:
            raise HTTPException(status_code=400, detail="Metric name cannot be empty")
        
        if len(metric_name) > self.config.max_metric_name_length:
            raise HTTPException(
                status_code=400, 
                detail=f"Metric name too long (max {self.config.max_metric_name_length} characters)"
            )
        
        # Sanitize HTML entities
        metric_name = html.escape(metric_name)
        
        # Check against pattern
        if not self.metric_name_pattern.match(metric_name):
            raise HTTPException(
                status_code=400, 
                detail="Metric name contains invalid characters. Only alphanumeric, underscore, hyphen, and dot allowed"
            )
        
        # Check for SQL injection patterns
        for pattern in self.sql_injection_patterns:
            if pattern.search(metric_name):
                logger.warning(f"Potential SQL injection attempt in metric name: {metric_name}")
                raise HTTPException(status_code=400, detail="Invalid metric name format")
        
        return metric_name
    
    def validate_frequency(self, frequency: str) -> str:
        """Validate frequency parameter."""
        if not frequency:
            return "1H"  # default
        
        frequency = frequency.upper()
        
        if frequency not in self.config.allowed_frequencies:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid frequency. Allowed: {', '.join(sorted(self.config.allowed_frequencies))}"
            )
        
        return frequency
    
    def validate_aggregation(self, aggregation: str) -> str:
        """Validate aggregation method."""
        if not aggregation:
            return "mean"  # default
        
        aggregation = aggregation.lower()
        
        if aggregation not in self.config.allowed_aggregations:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid aggregation. Allowed: {', '.join(sorted(self.config.allowed_aggregations))}"
            )
        
        return aggregation
    
    def validate_time_range(self, start_time: Optional[str], end_time: Optional[str]) -> tuple[Optional[str], Optional[str]]:
        """Validate time range parameters."""
        if start_time:
            try:
                # Basic ISO format validation
                datetime.fromisoformat(start_time.replace('Z', '+00:00'))
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid start_time format. Use ISO 8601")
        
        if end_time:
            try:
                # Basic ISO format validation
                datetime.fromisoformat(end_time.replace('Z', '+00:00'))
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid end_time format. Use ISO 8601")
        
        # Check for potential injection in time strings
        for time_str in [start_time, end_time]:
            if time_str:
                for pattern in self.sql_injection_patterns:
                    if pattern.search(time_str):
                        logger.warning(f"Potential injection attempt in time parameter: {time_str}")
                        raise HTTPException(status_code=400, detail="Invalid time format")
        
        return start_time, end_time
    
    def validate_limit(self, limit: Optional[int], max_allowed: int = 10000) -> int:
        """Validate limit parameter."""
        if limit is None:
            return 100  # default
        
        if not isinstance(limit, int) or limit < 1:
            raise HTTPException(status_code=400, detail="Limit must be a positive integer")
        
        if limit > max_allowed:
            raise HTTPException(status_code=400, detail=f"Limit cannot exceed {max_allowed}")
        
        return limit
    
    def sanitize_string(self, value: str, max_length: Optional[int] = None) -> str:
        """Sanitize string input."""
        if not value:
            return ""
        
        # HTML escape
        value = html.escape(value)
        
        # Truncate if needed
        if max_length and len(value) > max_length:
            value = value[:max_length]
        
        # Check for injection patterns
        for pattern in self.sql_injection_patterns:
            if pattern.search(value):
                logger.warning(f"Potential injection attempt in string: {value[:100]}")
                raise HTTPException(status_code=400, detail="Invalid input format")
        
        return value


class AccessController:
    """Access control and permissions management."""
    
    def __init__(self):
        """Initialize access controller."""
        self.user_permissions: Dict[str, Set[AccessPermission]] = {}
        self.client_permissions: Dict[str, Set[AccessPermission]] = {}
        self.resource_permissions: Dict[str, Dict[str, Set[AccessPermission]]] = {}
    
    def grant_permission(self, 
                        subject: str, 
                        resource: str, 
                        permission: AccessPermission, 
                        is_client: bool = False) -> None:
        """Grant permission to a user or client."""
        if is_client:
            if subject not in self.client_permissions:
                self.client_permissions[subject] = set()
            self.client_permissions[subject].add(permission)
        else:
            if subject not in self.user_permissions:
                self.user_permissions[subject] = set()
            self.user_permissions[subject].add(permission)
        
        # Resource-specific permissions
        if resource not in self.resource_permissions:
            self.resource_permissions[resource] = {}
        if subject not in self.resource_permissions[resource]:
            self.resource_permissions[resource][subject] = set()
        self.resource_permissions[resource][subject].add(permission)
        
        logger.debug(f"Granted {permission.value} permission on {resource} to {subject}")
    
    def revoke_permission(self, 
                         subject: str, 
                         resource: str, 
                         permission: AccessPermission, 
                         is_client: bool = False) -> None:
        """Revoke permission from a user or client."""
        if is_client:
            if subject in self.client_permissions:
                self.client_permissions[subject].discard(permission)
        else:
            if subject in self.user_permissions:
                self.user_permissions[subject].discard(permission)
        
        # Resource-specific permissions
        if (resource in self.resource_permissions and 
            subject in self.resource_permissions[resource]):
            self.resource_permissions[resource][subject].discard(permission)
        
        logger.debug(f"Revoked {permission.value} permission on {resource} from {subject}")
    
    def check_permission(self, 
                        subject: str, 
                        resource: str, 
                        permission: AccessPermission, 
                        is_client: bool = False) -> bool:
        """Check if subject has permission on resource."""
        # Check global permissions
        global_perms = (
            self.client_permissions.get(subject, set()) if is_client 
            else self.user_permissions.get(subject, set())
        )
        
        if AccessPermission.ADMIN in global_perms:
            return True  # Admin can do everything
        
        if permission in global_perms:
            return True
        
        # Check resource-specific permissions
        if (resource in self.resource_permissions and 
            subject in self.resource_permissions[resource]):
            resource_perms = self.resource_permissions[resource][subject]
            if AccessPermission.ADMIN in resource_perms or permission in resource_perms:
                return True
        
        return False
    
    def get_user_permissions(self, subject: str, is_client: bool = False) -> Dict[str, Set[str]]:
        """Get all permissions for a user or client."""
        result = {
            'global': set(),
            'resources': {}
        }
        
        # Global permissions
        global_perms = (
            self.client_permissions.get(subject, set()) if is_client 
            else self.user_permissions.get(subject, set())
        )
        result['global'] = {perm.value for perm in global_perms}
        
        # Resource permissions
        for resource, resource_perms in self.resource_permissions.items():
            if subject in resource_perms:
                result['resources'][resource] = {perm.value for perm in resource_perms[subject]}
        
        return result


class IPFilter:
    """IP address filtering and blocking."""
    
    def __init__(self, config: SecurityConfig):
        """Initialize IP filter."""
        self.config = config
        self.blocked_networks = set()
        self.allowed_networks = set()
        
        # Convert IP strings to network objects
        for ip_str in config.blocked_ips:
            try:
                network = ipaddress.ip_network(ip_str, strict=False)
                self.blocked_networks.add(network)
            except ValueError:
                logger.warning(f"Invalid blocked IP format: {ip_str}")
        
        if config.allowed_ips:
            for ip_str in config.allowed_ips:
                try:
                    network = ipaddress.ip_network(ip_str, strict=False)
                    self.allowed_networks.add(network)
                except ValueError:
                    logger.warning(f"Invalid allowed IP format: {ip_str}")
    
    def is_allowed(self, ip_address: str) -> bool:
        """Check if IP address is allowed."""
        try:
            ip = ipaddress.ip_address(ip_address)
            
            # Check if IP is blocked
            for blocked_network in self.blocked_networks:
                if ip in blocked_network:
                    return False
            
            # Check if IP is in allowed list (if configured)
            if self.allowed_networks:
                for allowed_network in self.allowed_networks:
                    if ip in allowed_network:
                        return True
                return False  # Not in allowed list
            
            return True  # No restrictions
            
        except ValueError:
            logger.warning(f"Invalid IP address: {ip_address}")
            return False
    
    def add_blocked_ip(self, ip_address: str) -> None:
        """Add IP address to block list."""
        try:
            network = ipaddress.ip_network(ip_address, strict=False)
            self.blocked_networks.add(network)
            logger.info(f"Added IP to block list: {ip_address}")
        except ValueError:
            logger.warning(f"Invalid IP address format: {ip_address}")
    
    def remove_blocked_ip(self, ip_address: str) -> None:
        """Remove IP address from block list."""
        try:
            network = ipaddress.ip_network(ip_address, strict=False)
            self.blocked_networks.discard(network)
            logger.info(f"Removed IP from block list: {ip_address}")
        except ValueError:
            logger.warning(f"Invalid IP address format: {ip_address}")


class SecurityMiddleware(BaseHTTPMiddleware):
    """Security middleware for FastAPI applications."""
    
    def __init__(self, app, config: SecurityConfig):
        """Initialize security middleware."""
        super().__init__(app)
        self.config = config
        self.rate_limiter = RateLimiter()
        self.input_validator = InputValidator(config)
        self.access_controller = AccessController()
        self.ip_filter = IPFilter(config)
        self.oauth2_handler = get_oauth2_handler()
        
        # Security headers
        self.security_headers = {
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "X-XSS-Protection": "1; mode=block",
            "Referrer-Policy": "strict-origin-when-cross-origin",
            "Content-Security-Policy": "default-src 'self'",
            "Permissions-Policy": "geolocation=(), microphone=(), camera=()"
        }
    
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        """Process request through security middleware."""
        start_time = time.time()
        
        try:
            # Get client IP
            client_ip = self._get_client_ip(request)
            
            # IP filtering
            if not self.ip_filter.is_allowed(client_ip):
                logger.warning(f"Blocked request from IP: {client_ip}")
                return JSONResponse(
                    status_code=403,
                    content={"error": "access_denied", "message": "IP address blocked"}
                )
            
            # Check request size
            content_length = request.headers.get('content-length')
            if content_length and int(content_length) > self.config.max_request_size:
                return JSONResponse(
                    status_code=413,
                    content={"error": "payload_too_large", "message": "Request size exceeds limit"}
                )
            
            # User agent filtering
            user_agent = request.headers.get('user-agent', '').lower()
            for blocked_agent in self.config.blocked_user_agents:
                if blocked_agent in user_agent:
                    logger.warning(f"Blocked request from user agent: {user_agent}")
                    return JSONResponse(
                        status_code=403,
                        content={"error": "access_denied", "message": "User agent blocked"}
                    )
            
            # Authentication
            client_id = None
            user_id = None
            scopes = []
            
            auth_header = request.headers.get('authorization')
            if auth_header and auth_header.startswith('Bearer '):
                token = auth_header[7:]
                try:
                    payload = self.oauth2_handler.validate_token(token)
                    client_id = payload.get('client_id')
                    user_id = payload.get('user_id')
                    scopes = payload.get('scope', '').split()
                except AuthenticationError:
                    if self._requires_auth(request):
                        return JSONResponse(
                            status_code=401,
                            content={"error": "invalid_token", "message": "Token validation failed"}
                        )
            
            # Rate limiting
            rate_limit_key = client_id or f"ip:{client_ip}"
            rate_rule = self._get_rate_limit_rule(client_id, user_id, scopes)
            
            allowed, rate_info = self.rate_limiter.is_allowed(rate_limit_key, rate_rule)
            if not allowed:
                response = JSONResponse(
                    status_code=429,
                    content={
                        "error": rate_info['error'],
                        "message": "Rate limit exceeded",
                        "retry_after": rate_info['retry_after']
                    }
                )
                response.headers["Retry-After"] = str(int(rate_info['retry_after']))
                return response
            
            # Store authentication info in request state
            request.state.client_id = client_id
            request.state.user_id = user_id
            request.state.scopes = scopes
            request.state.client_ip = client_ip
            
            # Process request
            response = await call_next(request)
            
            # Add security headers
            if self.config.enable_security_headers:
                for header, value in self.security_headers.items():
                    response.headers[header] = value
            
            # Add rate limit headers
            if 'requests_remaining' in rate_info:
                response.headers["X-RateLimit-Remaining"] = str(rate_info['requests_remaining'])
                response.headers["X-RateLimit-Reset"] = str(rate_info['reset_time'])
            
            # Log request
            processing_time = time.time() - start_time
            logger.info(f"{request.method} {request.url.path}", extra={
                "client_ip": client_ip,
                "client_id": client_id,
                "user_id": user_id,
                "status_code": response.status_code,
                "processing_time": processing_time
            })
            
            return response
            
        except Exception as e:
            logger.error(f"Security middleware error: {e}")
            return JSONResponse(
                status_code=500,
                content={"error": "internal_error", "message": "Security processing failed"}
            )
    
    def _get_client_ip(self, request: Request) -> str:
        """Extract client IP address from request."""
        # Check for forwarded headers
        forwarded_for = request.headers.get('x-forwarded-for')
        if forwarded_for:
            return forwarded_for.split(',')[0].strip()
        
        real_ip = request.headers.get('x-real-ip')
        if real_ip:
            return real_ip
        
        # Fall back to direct connection IP
        if hasattr(request, 'client') and request.client:
            return request.client.host
        
        return "unknown"
    
    def _requires_auth(self, request: Request) -> bool:
        """Check if endpoint requires authentication."""
        # Public endpoints
        public_paths = {"/health", "/docs", "/redoc", "/openapi.json"}
        if request.url.path in public_paths:
            return False
        
        # GET requests on metrics might be public
        if request.method == "GET" and request.url.path.startswith("/metrics"):
            return False
        
        # Everything else requires auth
        return True
    
    def _get_rate_limit_rule(self, client_id: Optional[str], user_id: Optional[str], scopes: List[str]) -> RateLimitRule:
        """Get appropriate rate limit rule for the request."""
        if "admin" in scopes:
            return self.config.admin_rate_limit
        elif client_id or user_id:
            return self.config.authenticated_rate_limit
        else:
            return self.config.default_rate_limit


# Decorator functions for security
def require_permission(permission: AccessPermission, resource: str = "default"):
    """Decorator to require specific permission."""
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        async def wrapper(*args, **kwargs):
            # Extract request from args (assumes it's the first parameter)
            request = None
            for arg in args:
                if isinstance(arg, Request):
                    request = arg
                    break
            
            if not request:
                raise HTTPException(status_code=500, detail="Request object not found")
            
            # Check if user has permission
            client_id = getattr(request.state, 'client_id', None)
            user_id = getattr(request.state, 'user_id', None)
            
            if not client_id and not user_id:
                raise HTTPException(status_code=401, detail="Authentication required")
            
            # Get access controller from app state or create one
            access_controller = getattr(request.app.state, 'access_controller', None)
            if not access_controller:
                access_controller = AccessController()
            
            subject = user_id or client_id
            is_client = bool(client_id and not user_id)
            
            if not access_controller.check_permission(subject, resource, permission, is_client):
                raise HTTPException(
                    status_code=403, 
                    detail=f"Insufficient permissions for {permission.value} on {resource}"
                )
            
            return await func(*args, **kwargs)
        return wrapper
    return decorator


def validate_input(**validation_rules):
    """Decorator to validate input parameters."""
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        async def wrapper(*args, **kwargs):
            # Create input validator
            config = SecurityConfig()  # Use default config
            validator = InputValidator(config)
            
            # Validate parameters based on rules
            for param_name, rule in validation_rules.items():
                if param_name in kwargs:
                    value = kwargs[param_name]
                    
                    if rule == "metric_name":
                        kwargs[param_name] = validator.validate_metric_name(value)
                    elif rule == "frequency":
                        kwargs[param_name] = validator.validate_frequency(value)
                    elif rule == "aggregation":
                        kwargs[param_name] = validator.validate_aggregation(value)
                    elif rule == "limit":
                        kwargs[param_name] = validator.validate_limit(value)
                    elif isinstance(rule, dict) and rule.get("type") == "string":
                        kwargs[param_name] = validator.sanitize_string(
                            value, rule.get("max_length")
                        )
            
            return await func(*args, **kwargs)
        return wrapper
    return decorator


# Global security instances
_security_config: Optional[SecurityConfig] = None
_rate_limiter: Optional[RateLimiter] = None
_access_controller: Optional[AccessController] = None


def get_security_config() -> SecurityConfig:
    """Get or create global security configuration."""
    global _security_config
    if _security_config is None:
        _security_config = SecurityConfig()
    return _security_config


def get_rate_limiter() -> RateLimiter:
    """Get or create global rate limiter."""
    global _rate_limiter
    if _rate_limiter is None:
        _rate_limiter = RateLimiter()
    return _rate_limiter


def get_access_controller() -> AccessController:
    """Get or create global access controller."""
    global _access_controller
    if _access_controller is None:
        _access_controller = AccessController()
    return _access_controller


def init_security(config: Optional[SecurityConfig] = None) -> SecurityConfig:
    """Initialize security system."""
    global _security_config, _rate_limiter, _access_controller
    
    _security_config = config or SecurityConfig()
    _rate_limiter = RateLimiter()
    _access_controller = AccessController()
    
    logger.info("Security system initialized")
    return _security_config


if __name__ == "__main__":
    # Example usage and testing
    logging.basicConfig(level=logging.DEBUG)
    
    # Initialize security
    security_config = init_security()
    
    # Test rate limiter
    rate_limiter = get_rate_limiter()
    rule = RateLimitRule(requests_per_minute=5, burst_limit=2)
    
    print("Testing rate limiter:")
    for i in range(7):
        allowed, info = rate_limiter.is_allowed("test_client", rule)
        print(f"Request {i+1}: {'ALLOWED' if allowed else 'BLOCKED'} - {info}")
        if not allowed:
            break
    
    # Test input validation
    validator = InputValidator(security_config)
    
    print("\nTesting input validation:")
    try:
        valid_metric = validator.validate_metric_name("cpu_usage")
        print(f"Valid metric: {valid_metric}")
        
        invalid_metric = validator.validate_metric_name("cpu'; DROP TABLE metrics; --")
    except HTTPException as e:
        print(f"Blocked malicious input: {e.detail}")
    
    # Test access control
    access_controller = get_access_controller()
    access_controller.grant_permission("user1", "metrics", AccessPermission.READ)
    access_controller.grant_permission("admin1", "metrics", AccessPermission.ADMIN)
    
    print("\nTesting access control:")
    print(f"User1 can read metrics: {access_controller.check_permission('user1', 'metrics', AccessPermission.READ)}")
    print(f"User1 can write metrics: {access_controller.check_permission('user1', 'metrics', AccessPermission.WRITE)}")
    print(f"Admin1 can write metrics: {access_controller.check_permission('admin1', 'metrics', AccessPermission.WRITE)}")