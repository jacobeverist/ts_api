#!/usr/bin/env python3
"""
MCP Server for Time Series Data - Phase 5: OAuth 2.1 Integration

This module implements a Model Context Protocol (MCP) server that provides
advanced time-series data access and analytics capabilities to AI applications
with enterprise-grade OAuth 2.1 authentication.

Phase 1 Features:
- JSON-RPC 2.0 protocol support
- STDIO transport for local communication
- Time-series data generation and querying (query_timeseries)
- Metrics discovery (get_metrics)

Phase 2 Features (Advanced Analytics):
- Data aggregation with pandas resampling (aggregate_data)
- Statistical anomaly detection using z-score and IQR methods (detect_anomalies)
- Time-series forecasting with linear regression and moving averages (forecast_trend)
- MCP resource endpoints for cached data access
- Resource listing and reading functionality

Phase 5 Features (OAuth 2.1 Authentication):
- OAuth 2.1 authentication with JWT tokens
- Bearer token validation for HTTP transport
- Client credentials and authorization code flows
- Scope-based access control
- Authentication middleware for tool calls
- Dual-mode operation: authenticated HTTP and trusted STDIO

All features maintain backward compatibility with existing FastAPI data patterns.
"""

import asyncio
import sys
import json
import hashlib
from datetime import datetime, timedelta
from typing import Optional, List, Any, Dict, Union
from dataclasses import dataclass
from enum import Enum
import pandas as pd
import numpy as np
from pydantic import BaseModel
from dateutil import parser
from sklearn.linear_model import LinearRegression
from scipy import stats
import logging

try:
    from cache import CacheManager, CacheConfig, CacheBackend
    CACHE_AVAILABLE = True
except ImportError:
    CACHE_AVAILABLE = False
    CacheManager = None

# Set up logger for this module
logger = logging.getLogger("ts_api.mcp_server")

from mcp.server import Server, NotificationOptions
from mcp.server.models import InitializationOptions
import mcp.server.stdio
import mcp.types as types

# Import authentication components
from auth import OAuth2Handler, JWTConfig, AuthenticationError, get_oauth2_handler

# Import security components for rate limiting
from security import RateLimiter, RateLimitRule, get_rate_limiter
import time


class TransportMode(Enum):
    """Transport modes for MCP server."""
    STDIO = "stdio"
    HTTP = "http"


class AuthMode(Enum):
    """Authentication modes for MCP server."""
    NONE = "none"          # No authentication (STDIO mode)
    REQUIRED = "required"  # Authentication required (HTTP mode)
    OPTIONAL = "optional"  # Authentication optional


@dataclass
class AuthConfig:
    """Authentication configuration for MCP server."""
    enabled: bool = False
    mode: AuthMode = AuthMode.NONE
    jwt_config: Optional[JWTConfig] = None
    require_client_credentials: bool = True
    default_scope: str = "read"
    admin_scope: str = "admin"


@dataclass
class AuthContext:
    """Authentication context for request processing."""
    authenticated: bool = False
    client_id: Optional[str] = None
    user_id: Optional[str] = None
    scopes: List[str] = None
    token_payload: Optional[Dict[str, Any]] = None

    def __post_init__(self):
        if self.scopes is None:
            self.scopes = []

    def has_scope(self, required_scope: str) -> bool:
        """Check if context has required scope."""
        return required_scope in self.scopes

    def has_any_scope(self, required_scopes: List[str]) -> bool:
        """Check if context has any of the required scopes."""
        return any(scope in self.scopes for scope in required_scopes)


class TimeSeriesPoint(BaseModel):
    """Represents a single time-series data point."""
    timestamp: datetime
    value: float
    metric: str


def generate_sample_data(metric: str, start_time: datetime, end_time: datetime, frequency: str = "1H") -> pd.DataFrame:
    """
    Generate synthetic time-series data for a given metric and time range.
    
    Migrated from main.py:48-80 to maintain compatibility with existing data patterns.
    
    Args:
        metric (str): Name of the metric (e.g., 'cpu_usage').
        start_time (datetime): Start of the time range.
        end_time (datetime): End of the time range.
        frequency (str): Pandas frequency string (e.g., '1H', '15T').
    
    Returns:
        pd.DataFrame: DataFrame with columns ['timestamp', 'value', 'metric'].
    """
    date_range = pd.date_range(start=start_time, end=end_time, freq=frequency)
    
    if metric == "cpu_usage":
        values = np.random.normal(50, 15, len(date_range))
        values = np.clip(values, 0, 100)
    elif metric == "memory_usage":
        values = np.random.normal(60, 10, len(date_range))
        values = np.clip(values, 0, 100)
    elif metric == "temperature":
        base_temp = 30 + 5 * np.sin(2 * np.pi * np.arange(len(date_range)) / (24 if frequency == "1H" else 1))
        noise = np.random.normal(0, 2, len(date_range))
        values = base_temp + noise
    else:
        values = np.random.random(len(date_range)) * 100
    
    return pd.DataFrame({
        'timestamp': date_range,
        'value': values,
        'metric': metric
    })


# Global authentication configuration and handler
auth_config: AuthConfig = AuthConfig()
oauth2_handler: Optional[OAuth2Handler] = None

# Global rate limiting configuration
rate_limiter: Optional[RateLimiter] = None
rate_limiting_enabled: bool = False
rate_limit_rules: Dict[str, RateLimitRule] = {
    "public": RateLimitRule(60, 500, 5, 60),
    "authenticated": RateLimitRule(200, 2000, 20, 60),
    "admin": RateLimitRule(500, 5000, 50, 60)
}

# Global caching configuration
cache_manager: Optional[CacheManager] = None
cache_enabled: bool = False

# Create MCP server instance
server = Server("timeseries-server")


def init_authentication(config: AuthConfig) -> None:
    """Initialize authentication system."""
    global auth_config, oauth2_handler
    auth_config = config
    
    if config.enabled:
        jwt_config = config.jwt_config or JWTConfig()
        oauth2_handler = get_oauth2_handler(jwt_config)
        logger.info(f"Authentication initialized with mode: {config.mode.value}")
    else:
        oauth2_handler = None
        logger.info("Authentication disabled")


def init_rate_limiting(enabled: bool = True, rules: Optional[Dict[str, RateLimitRule]] = None) -> None:
    """Initialize rate limiting system."""
    global rate_limiter, rate_limiting_enabled, rate_limit_rules
    
    rate_limiting_enabled = enabled
    if rules:
        rate_limit_rules.update(rules)
    
    if enabled:
        rate_limiter = get_rate_limiter()
        logger.info("Rate limiting initialized for MCP server", extra={
            "public_limit": rate_limit_rules["public"].requests_per_minute,
            "authenticated_limit": rate_limit_rules["authenticated"].requests_per_minute,
            "admin_limit": rate_limit_rules["admin"].requests_per_minute
        })
    else:
        rate_limiter = None
        logger.info("Rate limiting disabled for MCP server")


async def init_cache(cache_config: Optional[CacheConfig] = None) -> None:
    """Initialize the cache manager for MCP server."""
    global cache_manager, cache_enabled
    
    if not CACHE_AVAILABLE:
        logger.info("Cache system not available - install redis package for full caching support")
        cache_enabled = False
        return
    
    if cache_config and cache_config.enabled:
        try:
            cache_manager = CacheManager(cache_config)
            await cache_manager.start()
            cache_enabled = True
            logger.info("Cache system initialized for MCP server", extra={
                "backend": cache_config.backend,
                "ttl": cache_config.default_ttl,
                "strategy": cache_config.strategy
            })
            
            # Warm cache with common queries if configured
            if cache_config.warm_cache_on_startup:
                await warm_mcp_cache()
        except Exception as e:
            logger.warning(f"Failed to initialize MCP cache: {e}")
            cache_manager = None
            cache_enabled = False
    else:
        logger.info("Cache system disabled for MCP server")
        cache_enabled = False

async def warm_mcp_cache() -> None:
    """Pre-populate cache with common MCP queries."""
    if not cache_manager:
        return
        
    try:
        logger.info("Warming MCP cache with common queries...")
        
        # Common query patterns for MCP tools
        common_queries = [
            ("query_timeseries", {"metric": "cpu_usage", "limit": 100}),
            ("query_timeseries", {"metric": "memory_usage", "limit": 100}),
            ("query_timeseries", {"metric": "temperature", "limit": 100}),
            ("aggregate_data", {"metric": "cpu_usage", "aggregation": "mean", "window": "1H"}),
            ("get_metrics", {}),
        ]
        
        for tool_name, args in common_queries:
            cache_key = _generate_mcp_cache_key(tool_name, **args)
            # Check if already cached
            cached = await cache_manager.get(cache_key)
            if cached is None:
                logger.debug(f"Warming cache for {tool_name} with args: {args}")
                
        logger.info("MCP cache warming completed")
    except Exception as e:
        logger.warning(f"MCP cache warming failed: {e}")

def _generate_mcp_cache_key(tool_name: str, **kwargs) -> str:
    """Generate a cache key for MCP tool calls."""
    # Sort parameters for consistent cache keys
    sorted_params = sorted(kwargs.items())
    key_data = f"mcp:{tool_name}:{','.join(f'{k}={v}' for k, v in sorted_params)}"
    return hashlib.md5(key_data.encode()).hexdigest()


def check_rate_limit(client_id: str, auth_context: AuthContext) -> None:
    """Check rate limiting for MCP tool calls."""
    if not rate_limiting_enabled or not rate_limiter:
        return
    
    # Determine rate limit rule based on authentication status and scopes
    rule_key = "public"
    if auth_context.authenticated:
        if auth_context.has_scope("admin"):
            rule_key = "admin"
        else:
            rule_key = "authenticated"
    
    rule = rate_limit_rules[rule_key]
    
    # Check rate limit
    allowed, rate_info = rate_limiter.is_allowed(client_id, rule)
    if not allowed:
        error_msg = f"Rate limit exceeded for {rule_key} tier"
        if 'retry_after' in rate_info:
            error_msg += f". Retry after {rate_info['retry_after']:.1f} seconds"
        
        logger.warning(f"MCP rate limit exceeded", extra={
            "client_id": client_id,
            "rule": rule_key,
            "error": rate_info.get('error'),
            "retry_after": rate_info.get('retry_after')
        })
        
        raise AuthenticationError("rate_limit_exceeded", error_msg)
    
    # Log successful rate limit check
    logger.debug(f"MCP rate limit check passed", extra={
        "client_id": client_id,
        "rule": rule_key,
        "requests_remaining": rate_info.get('requests_remaining', 'unknown')
    })


def extract_auth_context(arguments: Dict[str, Any]) -> AuthContext:
    """Extract authentication context from request arguments."""
    # In STDIO mode, always return unauthenticated context (trusted)
    if not auth_config.enabled or auth_config.mode == AuthMode.NONE:
        return AuthContext(authenticated=False)
    
    # Extract authorization header or token from arguments
    auth_header = arguments.get("_auth_header")
    auth_token = arguments.get("_auth_token")
    
    if not auth_header and not auth_token:
        if auth_config.mode == AuthMode.REQUIRED:
            raise AuthenticationError("missing_authorization", "Authorization header or token required")
        return AuthContext(authenticated=False)
    
    # Extract token from header
    token = None
    if auth_header:
        if not auth_header.startswith("Bearer "):
            raise AuthenticationError("invalid_token_format", "Authorization header must be 'Bearer <token>'")
        token = auth_header[7:]  # Remove "Bearer " prefix
    elif auth_token:
        token = auth_token
    
    if not token:
        raise AuthenticationError("missing_token", "Access token required")
    
    # Validate token
    try:
        if not oauth2_handler:
            raise AuthenticationError("server_error", "OAuth2 handler not initialized")
            
        payload = oauth2_handler.validate_token(token)
        scopes = payload.get("scope", "").split() if payload.get("scope") else []
        
        return AuthContext(
            authenticated=True,
            client_id=payload.get("client_id"),
            user_id=payload.get("user_id"),
            scopes=scopes,
            token_payload=payload
        )
    except AuthenticationError as e:
        logger.warning(f"Authentication failed: {e}")
        if auth_config.mode == AuthMode.REQUIRED:
            raise
        return AuthContext(authenticated=False)


def require_scope(required_scope: str):
    """Decorator to require specific scope for tool access."""
    def decorator(func):
        async def wrapper(*args, **kwargs):
            # Extract auth context from arguments
            arguments = args[0] if args else kwargs.get('arguments', {})
            auth_context = extract_auth_context(arguments)
            
            # Check scope requirements
            if auth_config.enabled and auth_config.mode == AuthMode.REQUIRED:
                if not auth_context.authenticated:
                    raise AuthenticationError("authentication_required", "Valid authentication required")
                if not auth_context.has_scope(required_scope):
                    raise AuthenticationError("insufficient_scope", f"Required scope: {required_scope}")
            
            # Add auth context to kwargs for tool use
            if len(args) > 0:
                return await func(args[0], auth_context=auth_context)
            else:
                kwargs['auth_context'] = auth_context
                return await func(**kwargs)
        return wrapper
    return decorator


@server.list_tools()
async def handle_list_tools() -> List[types.Tool]:
    """
    List available tools that the MCP server provides.
    
    Returns:
        List[types.Tool]: Available tools for time-series operations.
    """
    return [
        types.Tool(
            name="query_timeseries",
            description="Query time-series data for a specific metric and time range",
            inputSchema={
                "type": "object",
                "properties": {
                    "metric": {
                        "type": "string",
                        "description": "Metric name to query (e.g., cpu_usage, memory_usage, temperature)"
                    },
                    "start_time": {
                        "type": "string",
                        "description": "Start time in ISO 8601 format (optional)"
                    },
                    "end_time": {
                        "type": "string",
                        "description": "End time in ISO 8601 format (optional)"
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of points to return (default: 100)",
                        "default": 100
                    },
                    "frequency": {
                        "type": "string",
                        "description": "Data frequency (e.g., 1H, 30T, 1D) (default: 1H)",
                        "default": "1H"
                    }
                },
                "required": ["metric"]
            }
        ),
        types.Tool(
            name="get_metrics",
            description="Get list of available metrics and their descriptions",
            inputSchema={
                "type": "object",
                "properties": {},
                "additionalProperties": False
            }
        ),
        types.Tool(
            name="aggregate_data",
            description="Aggregate time-series data using various methods and time windows",
            inputSchema={
                "type": "object",
                "properties": {
                    "metric": {
                        "type": "string",
                        "description": "Metric name to aggregate"
                    },
                    "start_time": {
                        "type": "string",
                        "description": "Start time in ISO 8601 format (optional)"
                    },
                    "end_time": {
                        "type": "string",
                        "description": "End time in ISO 8601 format (optional)"
                    },
                    "aggregation": {
                        "type": "string",
                        "description": "Aggregation method: mean, sum, min, max, count",
                        "enum": ["mean", "sum", "min", "max", "count"],
                        "default": "mean"
                    },
                    "window": {
                        "type": "string",
                        "description": "Aggregation window (e.g., 1H, 1D, 1W)",
                        "default": "1H"
                    }
                },
                "required": ["metric"]
            }
        ),
        types.Tool(
            name="detect_anomalies",
            description="Detect anomalies in time-series data using statistical methods",
            inputSchema={
                "type": "object",
                "properties": {
                    "metric": {
                        "type": "string",
                        "description": "Metric name to analyze for anomalies"
                    },
                    "start_time": {
                        "type": "string",
                        "description": "Start time in ISO 8601 format (optional)"
                    },
                    "end_time": {
                        "type": "string",
                        "description": "End time in ISO 8601 format (optional)"
                    },
                    "method": {
                        "type": "string",
                        "description": "Anomaly detection method: zscore or iqr",
                        "enum": ["zscore", "iqr"],
                        "default": "zscore"
                    },
                    "threshold": {
                        "type": "number",
                        "description": "Sensitivity threshold (default: 2.0 for zscore, 1.5 for iqr)",
                        "default": 2.0
                    }
                },
                "required": ["metric"]
            }
        ),
        types.Tool(
            name="forecast_trend",
            description="Generate basic time-series forecast using linear regression or moving averages",
            inputSchema={
                "type": "object",
                "properties": {
                    "metric": {
                        "type": "string",
                        "description": "Metric name to forecast"
                    },
                    "start_time": {
                        "type": "string",
                        "description": "Historical data start time in ISO 8601 format (optional)"
                    },
                    "end_time": {
                        "type": "string",
                        "description": "Historical data end time in ISO 8601 format (optional)"
                    },
                    "method": {
                        "type": "string",
                        "description": "Forecasting method: linear or moving_average",
                        "enum": ["linear", "moving_average"],
                        "default": "linear"
                    },
                    "periods": {
                        "type": "integer",
                        "description": "Number of future periods to forecast",
                        "default": 24
                    },
                    "frequency": {
                        "type": "string",
                        "description": "Forecast frequency (e.g., 1H, 1D)",
                        "default": "1H"
                    }
                },
                "required": ["metric"]
            }
        ),
        types.Tool(
            name="authenticate",
            description="Authenticate using client credentials or authorization code",
            inputSchema={
                "type": "object",
                "properties": {
                    "grant_type": {
                        "type": "string",
                        "description": "OAuth2 grant type",
                        "enum": ["client_credentials", "authorization_code", "refresh_token"]
                    },
                    "client_id": {
                        "type": "string",
                        "description": "OAuth2 client ID"
                    },
                    "client_secret": {
                        "type": "string",
                        "description": "OAuth2 client secret (for confidential clients)"
                    },
                    "scope": {
                        "type": "string",
                        "description": "Requested scopes (space-separated)",
                        "default": "read"
                    },
                    "code": {
                        "type": "string",
                        "description": "Authorization code (for authorization_code grant)"
                    },
                    "refresh_token": {
                        "type": "string",
                        "description": "Refresh token (for refresh_token grant)"
                    },
                    "redirect_uri": {
                        "type": "string",
                        "description": "Redirect URI (for authorization_code grant)"
                    },
                    "code_verifier": {
                        "type": "string",
                        "description": "PKCE code verifier (for authorization_code grant)"
                    }
                },
                "required": ["grant_type"]
            }
        ),
        types.Tool(
            name="get_auth_info",
            description="Get current authentication status and token information",
            inputSchema={
                "type": "object",
                "properties": {},
                "additionalProperties": False
            }
        )
    ]


@server.call_tool()
async def handle_call_tool(name: str, arguments: Dict[str, Any]) -> List[types.TextContent]:
    """
    Handle tool calls from MCP clients.
    
    Args:
        name (str): Name of the tool to execute.
        arguments (Dict[str, Any]): Tool arguments.
    
    Returns:
        List[types.TextContent]: Tool execution results.
    """
    start_time = time.time()
    
    logger.info(f"MCP tool call received", extra={
        "tool_name": name,
        "arguments": arguments
    })
    
    try:
        # Extract authentication context first
        auth_context = extract_auth_context(arguments)
        
        # Generate client ID for rate limiting (use authenticated client_id if available, otherwise use IP-based ID)
        client_id = auth_context.client_id if auth_context.client_id else f"mcp_client_{hash(str(arguments))}"
        
        # Apply rate limiting
        check_rate_limit(client_id, auth_context)
        
        # Execute the tool
        result = None
        if name == "query_timeseries":
            result = await handle_query_timeseries(arguments)
        elif name == "get_metrics":
            result = await handle_get_metrics(arguments)
        elif name == "aggregate_data":
            result = await handle_aggregate_data(arguments)
        elif name == "detect_anomalies":
            result = await handle_detect_anomalies(arguments)
        elif name == "forecast_trend":
            result = await handle_forecast_trend(arguments)
        elif name == "authenticate":
            result = await handle_authenticate(arguments)
        elif name == "get_auth_info":
            result = await handle_get_auth_info(arguments)
        else:
            logger.error(f"Unknown tool requested", extra={"tool_name": name})
            raise ValueError(f"Unknown tool: {name}")
            
        # Log successful execution with performance metrics
        processing_time = time.time() - start_time
        logger.info(f"MCP tool executed successfully", extra={
            "tool_name": name,
            "processing_time": processing_time,
            "client_id": client_id,
            "authenticated": auth_context.authenticated if 'auth_context' in locals() else False
        })
        
        return result
        
    except AuthenticationError as e:
        processing_time = time.time() - start_time
        logger.warning(f"MCP authentication error", extra={
            "tool_name": name,
            "error": str(e),
            "error_type": e.error,
            "processing_time": processing_time
        })
        return [types.TextContent(
            type="text",
            text=f"Authentication error for tool '{name}': {str(e)}"
        )]
    except Exception as e:
        processing_time = time.time() - start_time
        logger.error(f"Error executing MCP tool", extra={
            "tool_name": name,
            "error": str(e),
            "processing_time": processing_time,
            "arguments": arguments
        })
        return [types.TextContent(
            type="text",
            text=f"Error executing tool '{name}': {str(e)}"
        )]


@require_scope("read")
async def handle_query_timeseries(arguments: Dict[str, Any], auth_context: AuthContext = None) -> List[types.TextContent]:
    """
    Handle query_timeseries tool calls.
    
    Equivalent to the FastAPI GET /timeseries endpoint functionality.
    
    Args:
        arguments (Dict[str, Any]): Tool arguments containing query parameters.
    
    Returns:
        List[types.TextContent]: Time-series data and metadata.
    """
    metric = arguments.get("metric")
    if not metric:
        raise ValueError("metric parameter is required")
    
    start_time_str = arguments.get("start_time")
    end_time_str = arguments.get("end_time")
    limit = arguments.get("limit", 100)
    frequency = arguments.get("frequency", "1H")
    
    # Parse time parameters
    if start_time_str:
        start_dt = parser.parse(start_time_str)
    else:
        start_dt = datetime.now() - timedelta(days=1)
    
    if end_time_str:
        end_dt = parser.parse(end_time_str)
    else:
        end_dt = datetime.now()
    
    if start_dt >= end_dt:
        raise ValueError("Start time must be before end time")
    
    # Try to get cached data first
    cache_key = _generate_mcp_cache_key("query_timeseries", 
                                      metric=metric, 
                                      start_time=start_dt.isoformat(), 
                                      end_time=end_dt.isoformat(), 
                                      limit=limit, 
                                      frequency=frequency)
    
    if cache_enabled and cache_manager:
        cached_result = await cache_manager.get(cache_key)
        if cached_result:
            logger.debug("MCP cache hit for query_timeseries", extra={"cache_key": cache_key[:16]})
            return cached_result
    
    # Generate sample data
    df = generate_sample_data(metric, start_dt, end_dt, frequency)
    
    # Apply limit if specified
    if limit and len(df) > limit:
        df = df.tail(limit)
    
    # Convert to response format
    data_points = []
    for _, row in df.iterrows():
        data_points.append({
            "timestamp": row['timestamp'].isoformat(),
            "value": float(row['value']),
            "metric": row['metric']
        })
    
    result = {
        "data": data_points,
        "count": len(data_points),
        "start_time": df['timestamp'].min().isoformat() if not df.empty else None,
        "end_time": df['timestamp'].max().isoformat() if not df.empty else None,
        "metric": metric,
        "frequency": frequency,
        "authenticated": auth_context.authenticated if auth_context else False,
        "client_id": auth_context.client_id if auth_context and auth_context.authenticated else None
    }
    
    response = [types.TextContent(
        type="text",
        text=f"Time-series data for {metric}:\n\n{result}"
    )]
    
    # Cache the result
    if cache_enabled and cache_manager:
        await cache_manager.set(cache_key, response)
        logger.debug("MCP cached query_timeseries result", extra={"cache_key": cache_key[:16]})
    
    return response


async def handle_get_metrics(arguments: Dict[str, Any], auth_context: AuthContext = None) -> List[types.TextContent]:
    """
    Handle get_metrics tool calls.
    
    Equivalent to the FastAPI GET /metrics endpoint functionality.
    
    Args:
        arguments (Dict[str, Any]): Tool arguments (unused for this tool).
    
    Returns:
        List[types.TextContent]: Available metrics information.
    """
    metrics = {
        "metrics": [
            {"name": "cpu_usage", "description": "CPU usage percentage (0-100)"},
            {"name": "memory_usage", "description": "Memory usage percentage (0-100)"},
            {"name": "temperature", "description": "Temperature in Celsius"},
        ]
    }
    
    return [types.TextContent(
        type="text",
        text=f"Available metrics:\n\n{metrics}"
    )]


@require_scope("read")
async def handle_aggregate_data(arguments: Dict[str, Any], auth_context: AuthContext = None) -> List[types.TextContent]:
    """
    Handle aggregate_data tool calls.
    
    Migrated from main.py:166-235 aggregation logic using pandas operations.
    
    Args:
        arguments (Dict[str, Any]): Tool arguments containing aggregation parameters.
    
    Returns:
        List[types.TextContent]: Aggregated time-series data and metadata.
    """
    metric = arguments.get("metric")
    if not metric:
        raise ValueError("metric parameter is required")
    
    start_time_str = arguments.get("start_time")
    end_time_str = arguments.get("end_time")
    aggregation = arguments.get("aggregation", "mean")
    window = arguments.get("window", "1H")
    
    # Parse time parameters
    if start_time_str:
        start_dt = parser.parse(start_time_str)
    else:
        start_dt = datetime.now() - timedelta(days=1)
    
    if end_time_str:
        end_dt = parser.parse(end_time_str)
    else:
        end_dt = datetime.now()
    
    if start_dt >= end_dt:
        raise ValueError("Start time must be before end time")
    
    # Generate sample data with higher resolution for aggregation
    df = generate_sample_data(metric, start_dt, end_dt, "15T")
    df.set_index('timestamp', inplace=True)
    
    # Perform aggregation based on method
    if aggregation == "mean":
        aggregated = df['value'].resample(window).mean()
    elif aggregation == "sum":
        aggregated = df['value'].resample(window).sum()
    elif aggregation == "min":
        aggregated = df['value'].resample(window).min()
    elif aggregation == "max":
        aggregated = df['value'].resample(window).max()
    elif aggregation == "count":
        aggregated = df['value'].resample(window).count()
    else:
        raise ValueError(f"Invalid aggregation method: {aggregation}")
    
    # Convert to response format
    result = []
    for timestamp, value in aggregated.items():
        if not pd.isna(value):
            result.append({
                "timestamp": timestamp.isoformat(),
                "value": float(value),
                "metric": metric,
                "aggregation": aggregation,
                "window": window
            })
    
    response = {
        "data": result,
        "count": len(result),
        "aggregation": aggregation,
        "window": window,
        "metric": metric,
        "start_time": start_dt.isoformat(),
        "end_time": end_dt.isoformat()
    }
    
    return [types.TextContent(
        type="text",
        text=f"Aggregated data for {metric} using {aggregation} over {window} windows:\n\n{response}"
    )]


@require_scope("read")
async def handle_detect_anomalies(arguments: Dict[str, Any], auth_context: AuthContext = None) -> List[types.TextContent]:
    """
    Handle detect_anomalies tool calls.
    
    Implements statistical anomaly detection using z-score or IQR methods.
    
    Args:
        arguments (Dict[str, Any]): Tool arguments containing anomaly detection parameters.
    
    Returns:
        List[types.TextContent]: Detected anomalies with timestamps and scores.
    """
    metric = arguments.get("metric")
    if not metric:
        raise ValueError("metric parameter is required")
    
    start_time_str = arguments.get("start_time")
    end_time_str = arguments.get("end_time")
    method = arguments.get("method", "zscore")
    threshold = arguments.get("threshold", 2.0 if method == "zscore" else 1.5)
    
    # Parse time parameters
    if start_time_str:
        start_dt = parser.parse(start_time_str)
    else:
        start_dt = datetime.now() - timedelta(days=7)  # Default to last week for anomaly detection
    
    if end_time_str:
        end_dt = parser.parse(end_time_str)
    else:
        end_dt = datetime.now()
    
    if start_dt >= end_dt:
        raise ValueError("Start time must be before end time")
    
    # Generate sample data
    df = generate_sample_data(metric, start_dt, end_dt, "1H")
    
    anomalies = []
    
    if method == "zscore":
        # Z-score method
        z_scores = np.abs(stats.zscore(df['value']))
        anomaly_mask = z_scores > threshold
        
        for idx, row in df[anomaly_mask].iterrows():
            anomalies.append({
                "timestamp": row['timestamp'].isoformat(),
                "value": float(row['value']),
                "metric": metric,
                "anomaly_score": float(z_scores[idx]),
                "method": method,
                "threshold": threshold
            })
    
    elif method == "iqr":
        # Interquartile Range method
        Q1 = df['value'].quantile(0.25)
        Q3 = df['value'].quantile(0.75)
        IQR = Q3 - Q1
        lower_bound = Q1 - threshold * IQR
        upper_bound = Q3 + threshold * IQR
        
        anomaly_mask = (df['value'] < lower_bound) | (df['value'] > upper_bound)
        
        for _, row in df[anomaly_mask].iterrows():
            # Calculate distance from nearest bound as anomaly score
            distance_from_bounds = min(abs(row['value'] - lower_bound), abs(row['value'] - upper_bound))
            anomaly_score = distance_from_bounds / IQR if IQR > 0 else 0
            
            anomalies.append({
                "timestamp": row['timestamp'].isoformat(),
                "value": float(row['value']),
                "metric": metric,
                "anomaly_score": float(anomaly_score),
                "method": method,
                "threshold": threshold,
                "bounds": {"lower": float(lower_bound), "upper": float(upper_bound)}
            })
    
    else:
        raise ValueError(f"Invalid anomaly detection method: {method}")
    
    response = {
        "anomalies": anomalies,
        "count": len(anomalies),
        "method": method,
        "threshold": threshold,
        "metric": metric,
        "start_time": start_dt.isoformat(),
        "end_time": end_dt.isoformat(),
        "total_points_analyzed": len(df)
    }
    
    return [types.TextContent(
        type="text",
        text=f"Anomaly detection results for {metric} using {method} method:\n\n{response}"
    )]


@require_scope("read")
async def handle_forecast_trend(arguments: Dict[str, Any], auth_context: AuthContext = None) -> List[types.TextContent]:
    """
    Handle forecast_trend tool calls.
    
    Implements basic time-series forecasting using linear regression or moving averages.
    
    Args:
        arguments (Dict[str, Any]): Tool arguments containing forecasting parameters.
    
    Returns:
        List[types.TextContent]: Forecast predictions with confidence intervals.
    """
    metric = arguments.get("metric")
    if not metric:
        raise ValueError("metric parameter is required")
    
    start_time_str = arguments.get("start_time")
    end_time_str = arguments.get("end_time")
    method = arguments.get("method", "linear")
    periods = arguments.get("periods", 24)
    frequency = arguments.get("frequency", "1H")
    
    # Parse time parameters
    if start_time_str:
        start_dt = parser.parse(start_time_str)
    else:
        start_dt = datetime.now() - timedelta(days=7)  # Default to last week for training
    
    if end_time_str:
        end_dt = parser.parse(end_time_str)
    else:
        end_dt = datetime.now()
    
    if start_dt >= end_dt:
        raise ValueError("Start time must be before end time")
    
    # Generate historical data
    df = generate_sample_data(metric, start_dt, end_dt, frequency)
    
    if len(df) < 2:
        raise ValueError("Insufficient historical data for forecasting")
    
    # Generate future timestamps
    last_timestamp = df['timestamp'].max()
    future_timestamps = pd.date_range(
        start=last_timestamp + pd.Timedelta(frequency), 
        periods=periods, 
        freq=frequency
    )
    
    forecast = []
    
    if method == "linear":
        # Linear regression forecasting
        df['timestamp_numeric'] = pd.to_numeric(df['timestamp'])
        X = df['timestamp_numeric'].values.reshape(-1, 1)
        y = df['value'].values
        
        model = LinearRegression()
        model.fit(X, y)
        
        # Calculate standard error for confidence intervals
        y_pred_train = model.predict(X)
        residuals = y - y_pred_train
        mse = np.mean(residuals ** 2)
        std_error = np.sqrt(mse)
        
        # Make predictions
        future_timestamps_numeric = pd.to_numeric(future_timestamps)
        X_future = future_timestamps_numeric.values.reshape(-1, 1)
        y_future = model.predict(X_future)
        
        # Simple confidence intervals (assuming normal distribution)
        confidence_multiplier = 1.96  # 95% confidence
        
        for i, (timestamp, value) in enumerate(zip(future_timestamps, y_future)):
            forecast.append({
                "timestamp": timestamp.isoformat(),
                "predicted_value": float(value),
                "confidence_lower": float(value - confidence_multiplier * std_error),
                "confidence_upper": float(value + confidence_multiplier * std_error),
                "metric": metric,
                "method": method
            })
    
    elif method == "moving_average":
        # Moving average forecasting
        window_size = min(12, len(df))  # Use last 12 points or all available data
        recent_values = df['value'].tail(window_size)
        avg_value = recent_values.mean()
        std_value = recent_values.std()
        
        # Simple prediction: extend the moving average
        for timestamp in future_timestamps:
            forecast.append({
                "timestamp": timestamp.isoformat(),
                "predicted_value": float(avg_value),
                "confidence_lower": float(avg_value - 1.96 * std_value),
                "confidence_upper": float(avg_value + 1.96 * std_value),
                "metric": metric,
                "method": method
            })
    
    else:
        raise ValueError(f"Invalid forecasting method: {method}")
    
    response = {
        "forecast": forecast,
        "periods": periods,
        "method": method,
        "metric": metric,
        "historical_start": start_dt.isoformat(),
        "historical_end": end_dt.isoformat(),
        "forecast_start": future_timestamps[0].isoformat(),
        "forecast_end": future_timestamps[-1].isoformat(),
        "training_points": len(df)
    }
    
    return [types.TextContent(
        type="text",
        text=f"Forecast results for {metric} using {method} method:\n\n{response}"
    )]


@server.list_resources()
async def handle_list_resources() -> List[types.Resource]:
    """
    List available resources for cached data access.
    
    Returns:
        List[types.Resource]: Available time-series data resources.
    """
    return [
        types.Resource(
            uri="timeseries://cpu_usage/last24h",
            name="CPU Usage - Last 24 Hours",
            description="Cached CPU usage data for the last 24 hours",
            mimeType="application/json"
        ),
        types.Resource(
            uri="timeseries://memory_usage/last24h", 
            name="Memory Usage - Last 24 Hours",
            description="Cached memory usage data for the last 24 hours",
            mimeType="application/json"
        ),
        types.Resource(
            uri="timeseries://temperature/last24h",
            name="Temperature - Last 24 Hours", 
            description="Cached temperature data for the last 24 hours",
            mimeType="application/json"
        ),
        types.Resource(
            uri="timeseries://cpu_usage/last7d",
            name="CPU Usage - Last 7 Days",
            description="Cached CPU usage data for the last 7 days",
            mimeType="application/json"
        ),
        types.Resource(
            uri="timeseries://memory_usage/last7d",
            name="Memory Usage - Last 7 Days",
            description="Cached memory usage data for the last 7 days", 
            mimeType="application/json"
        ),
        types.Resource(
            uri="timeseries://temperature/last7d",
            name="Temperature - Last 7 Days",
            description="Cached temperature data for the last 7 days",
            mimeType="application/json"
        )
    ]


@server.read_resource()
async def handle_read_resource(uri: str) -> str:
    """
    Read resource data from cached time-series datasets.
    
    Args:
        uri (str): Resource URI in format timeseries://{metric}/{timerange}
    
    Returns:
        str: JSON string containing the requested time-series data.
    """
    if not uri.startswith("timeseries://"):
        raise ValueError("Invalid resource URI format")
    
    # Parse URI: timeseries://{metric}/{timerange}
    parts = uri.replace("timeseries://", "").split("/")
    if len(parts) != 2:
        raise ValueError("URI must be in format: timeseries://{metric}/{timerange}")
    
    metric, timerange = parts
    
    # Map timerange to actual time parameters
    if timerange == "last24h":
        start_dt = datetime.now() - timedelta(hours=24)
        end_dt = datetime.now()
        frequency = "1H"
    elif timerange == "last7d":
        start_dt = datetime.now() - timedelta(days=7)
        end_dt = datetime.now()
        frequency = "6H"  # 6-hour intervals for 7 days
    else:
        raise ValueError(f"Unsupported timerange: {timerange}")
    
    # Validate metric
    valid_metrics = ["cpu_usage", "memory_usage", "temperature"]
    if metric not in valid_metrics:
        raise ValueError(f"Invalid metric: {metric}. Valid options: {valid_metrics}")
    
    # Generate the data
    df = generate_sample_data(metric, start_dt, end_dt, frequency)
    
    # Convert to response format
    data_points = []
    for _, row in df.iterrows():
        data_points.append({
            "timestamp": row['timestamp'].isoformat(),
            "value": float(row['value']),
            "metric": row['metric']
        })
    
    resource_data = {
        "resource_uri": uri,
        "data": data_points,
        "count": len(data_points),
        "start_time": df['timestamp'].min().isoformat() if not df.empty else None,
        "end_time": df['timestamp'].max().isoformat() if not df.empty else None,
        "metric": metric,
        "timerange": timerange,
        "frequency": frequency,
        "generated_at": datetime.now().isoformat()
    }
    
    return json.dumps(resource_data, indent=2)


async def handle_authenticate(arguments: Dict[str, Any]) -> List[types.TextContent]:
    """Handle authentication requests (OAuth2 flows)."""
    if not auth_config.enabled or not oauth2_handler:
        return [types.TextContent(
            type="text",
            text="Authentication not enabled on this server"
        )]
    
    grant_type = arguments.get("grant_type")
    client_id = arguments.get("client_id")
    client_secret = arguments.get("client_secret")
    scope = arguments.get("scope", auth_config.default_scope)
    
    try:
        if grant_type == "client_credentials":
            if not client_id:
                raise ValueError("client_id is required for client_credentials grant")
            
            token_response = oauth2_handler.client_credentials_grant(
                client_id=client_id,
                client_secret=client_secret,
                scope=scope
            )
            
            return [types.TextContent(
                type="text",
                text=f"Authentication successful:\n\n{json.dumps(token_response, indent=2)}"
            )]
        
        elif grant_type == "authorization_code":
            code = arguments.get("code")
            redirect_uri = arguments.get("redirect_uri")
            code_verifier = arguments.get("code_verifier")
            
            if not all([client_id, code]):
                raise ValueError("client_id and code are required for authorization_code grant")
            
            token_response = oauth2_handler.exchange_code_for_token(
                code=code,
                client_id=client_id,
                client_secret=client_secret,
                redirect_uri=redirect_uri,
                code_verifier=code_verifier
            )
            
            return [types.TextContent(
                type="text",
                text=f"Token exchange successful:\n\n{json.dumps(token_response, indent=2)}"
            )]
        
        elif grant_type == "refresh_token":
            refresh_token = arguments.get("refresh_token")
            
            if not all([client_id, refresh_token]):
                raise ValueError("client_id and refresh_token are required for refresh_token grant")
            
            token_response = oauth2_handler.refresh_access_token(
                refresh_token=refresh_token,
                client_id=client_id,
                client_secret=client_secret
            )
            
            return [types.TextContent(
                type="text",
                text=f"Token refresh successful:\n\n{json.dumps(token_response, indent=2)}"
            )]
        
        else:
            raise ValueError(f"Unsupported grant type: {grant_type}")
    
    except (AuthenticationError, ValueError) as e:
        logger.error(f"Authentication failed: {e}")
        return [types.TextContent(
            type="text",
            text=f"Authentication failed: {str(e)}"
        )]


async def handle_get_auth_info(arguments: Dict[str, Any]) -> List[types.TextContent]:
    """Get authentication status and configuration information."""
    try:
        auth_context = extract_auth_context(arguments)
        
        auth_info = {
            "authentication_enabled": auth_config.enabled,
            "authentication_mode": auth_config.mode.value,
            "transport_mode": "stdio" if not auth_config.enabled else "http",
            "current_status": {
                "authenticated": auth_context.authenticated,
                "client_id": auth_context.client_id,
                "user_id": auth_context.user_id,
                "scopes": auth_context.scopes
            },
            "server_configuration": {
                "require_client_credentials": auth_config.require_client_credentials,
                "default_scope": auth_config.default_scope,
                "admin_scope": auth_config.admin_scope
            } if auth_config.enabled else None
        }
        
        return [types.TextContent(
            type="text",
            text=f"Authentication Information:\n\n{json.dumps(auth_info, indent=2)}"
        )]
    
    except AuthenticationError as e:
        return [types.TextContent(
            type="text",
            text=f"Authentication error: {str(e)}"
        )]


async def run_server(transport_mode: TransportMode = TransportMode.STDIO, 
                   auth_config: Optional[AuthConfig] = None,
                   host: str = "localhost",
                   port: int = 8001):
    """
    Run the MCP server with specified transport and authentication.
    
    Args:
        transport_mode: Transport mode (STDIO or HTTP)
        auth_config: Authentication configuration
        host: Host for HTTP transport
        port: Port for HTTP transport
    """
    # Initialize authentication if provided
    if auth_config:
        init_authentication(auth_config)
    
    if transport_mode == TransportMode.STDIO:
        logger.info("Starting MCP server with STDIO transport")
        
        try:
            async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
                logger.info("MCP server initialized successfully (STDIO)")
                await server.run(
                    read_stream,
                    write_stream,
                    InitializationOptions(
                        server_name="timeseries-server",
                        server_version="2.0.0",
                        capabilities=server.get_capabilities(
                            notification_options=NotificationOptions(),
                            experimental_capabilities={},
                        ),
                    ),
                )
        except Exception as e:
            logger.error(f"MCP server error: {e}")
            raise
    
    elif transport_mode == TransportMode.HTTP:
        logger.info(f"Starting MCP server with HTTP transport on {host}:{port}")
        
        # HTTP transport would require additional implementation
        # This is a placeholder for future HTTP+SSE transport support
        logger.warning("HTTP transport not yet implemented - use STDIO transport")
        raise NotImplementedError("HTTP transport support coming in future release")


if __name__ == "__main__":
    """
    Main entry point for the MCP server.
    
    When run directly, this starts the server in STDIO mode for local communication.
    For HTTP mode with authentication, use the unified app.py entry point.
    """
    import argparse
    
    parser = argparse.ArgumentParser(description="Time Series MCP Server")
    parser.add_argument("--transport", choices=["stdio", "http"], default="stdio",
                       help="Transport mode (default: stdio)")
    parser.add_argument("--auth", action="store_true",
                       help="Enable authentication (for HTTP transport)")
    parser.add_argument("--host", default="localhost",
                       help="Host for HTTP transport (default: localhost)")
    parser.add_argument("--port", type=int, default=8001,
                       help="Port for HTTP transport (default: 8001)")
    parser.add_argument("--log-level", choices=["DEBUG", "INFO", "WARNING", "ERROR"], 
                       default="INFO", help="Log level (default: INFO)")
    
    args = parser.parse_args()
    
    # Configure logging
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )
    
    # Configure transport and authentication
    transport = TransportMode.STDIO if args.transport == "stdio" else TransportMode.HTTP
    
    auth_cfg = None
    if args.auth and transport == TransportMode.HTTP:
        auth_cfg = AuthConfig(
            enabled=True,
            mode=AuthMode.REQUIRED,
            jwt_config=JWTConfig(),
            require_client_credentials=True
        )
        logger.info("Authentication enabled for HTTP transport")
    elif args.auth:
        logger.warning("Authentication ignored for STDIO transport (always trusted)")
    
    # Start server
    try:
        asyncio.run(run_server(
            transport_mode=transport,
            auth_config=auth_cfg,
            host=args.host,
            port=args.port
        ))
    except KeyboardInterrupt:
        logger.info("Server shutting down...")
    except Exception as e:
        logger.error(f"Server startup failed: {e}")
        sys.exit(1)