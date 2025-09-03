#!/usr/bin/env python3
"""
Configuration Management for Time Series API
Unified configuration support for both REST and MCP server modes
"""

import os
import json
import yaml
from dataclasses import dataclass, field
from typing import Dict, Any, Optional, List
from pathlib import Path


@dataclass
class LoggingConfig:
    """Logging configuration settings."""
    level: str = "INFO"
    format: str = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    json_format: bool = False
    file_path: Optional[str] = None
    max_bytes: int = 10 * 1024 * 1024  # 10MB
    backup_count: int = 5
    console_output: bool = True


@dataclass
class RestConfig:
    """REST API server configuration."""
    host: str = "0.0.0.0"
    port: int = 8000
    reload: bool = False
    workers: int = 1
    title: str = "Time Series API"
    description: str = "REST API for querying time-series data"
    version: str = "1.0.0"
    docs_url: str = "/docs"
    redoc_url: str = "/redoc"


@dataclass
class McpConfig:
    """MCP server configuration."""
    server_name: str = "timeseries-server"
    server_version: str = "1.0.0"
    transport: str = "stdio"  # stdio or http
    http_host: str = "localhost"
    http_port: int = 8001
    max_connections: int = 100
    request_timeout: int = 30


@dataclass
class DataConfig:
    """Data generation and processing configuration."""
    default_frequency: str = "1H"
    default_limit: int = 100
    max_limit: int = 10000
    default_days_back: int = 1
    cache_enabled: bool = True
    cache_ttl: int = 300  # 5 minutes
    available_metrics: List[str] = field(default_factory=lambda: [
        "cpu_usage", "memory_usage", "temperature"
    ])


@dataclass
class RateLimitRule:
    """Rate limiting rule configuration."""
    requests_per_minute: int = 100
    requests_per_hour: int = 1000
    burst_limit: int = 10
    window_size: int = 60  # seconds


@dataclass
class SecurityConfig:
    """Security and rate limiting configuration."""
    # Enable/disable security features
    enable_security: bool = True
    enable_rate_limiting: bool = True
    enable_security_headers: bool = True
    enable_ip_filtering: bool = False
    enable_input_validation: bool = True
    
    # Rate limiting rules by security level
    public_rate_limit: RateLimitRule = field(default_factory=lambda: RateLimitRule(60, 500, 5, 60))
    authenticated_rate_limit: RateLimitRule = field(default_factory=lambda: RateLimitRule(200, 2000, 20, 60))
    admin_rate_limit: RateLimitRule = field(default_factory=lambda: RateLimitRule(500, 5000, 50, 60))
    
    # Security headers
    cors_origins: List[str] = field(default_factory=lambda: ["http://localhost:3000", "http://localhost:8080"])
    cors_methods: List[str] = field(default_factory=lambda: ["GET", "POST", "PUT", "DELETE", "OPTIONS"])
    cors_headers: List[str] = field(default_factory=lambda: ["*"])
    
    # Input validation limits
    max_query_length: int = 1000
    max_metric_name_length: int = 100
    max_request_size: int = 1024 * 1024  # 1MB
    
    # Allowed values for validation
    allowed_aggregations: List[str] = field(default_factory=lambda: ["mean", "sum", "min", "max", "count", "std"])
    allowed_frequencies: List[str] = field(default_factory=lambda: ["1T", "5T", "15T", "30T", "1H", "6H", "12H", "1D"])
    
    # IP filtering (disabled by default)
    blocked_ips: List[str] = field(default_factory=list)
    allowed_ips: Optional[List[str]] = None
    
    # User agent filtering
    blocked_user_agents: List[str] = field(default_factory=lambda: ["bot", "crawler", "scraper"])


@dataclass
class PerformanceConfig:
    """Performance and monitoring configuration."""
    enable_metrics: bool = True
    slow_query_threshold: float = 1.0  # seconds
    max_concurrent_requests: int = 100
    health_check_interval: int = 30  # seconds
    memory_limit_mb: int = 1024  # 1GB


@dataclass
class CacheConfig:
    """Caching system configuration."""
    enabled: bool = True
    backend: str = "memory"  # memory, redis, hybrid
    default_ttl: int = 300  # 5 minutes
    max_size: int = 1000  # Max items in memory cache
    
    # Redis configuration
    redis_url: str = "redis://localhost:6379"
    redis_db: int = 0
    redis_password: Optional[str] = None
    redis_max_connections: int = 10
    
    # Cache strategies
    strategy: str = "lru"  # lru, lfu, ttl
    compression_enabled: bool = True
    compression_threshold: int = 1024  # bytes
    
    # Cache warming
    warm_cache_on_startup: bool = True
    preload_common_queries: bool = True
    
    # Performance settings
    cache_stats_enabled: bool = True
    cleanup_interval: int = 60  # seconds
    max_memory_usage_mb: int = 256


@dataclass
class AppConfig:
    """Main application configuration container."""
    mode: str = "rest"  # rest, mcp, or hybrid
    debug: bool = False
    environment: str = "development"  # development, staging, production
    config_file: Optional[str] = None
    
    # Sub-configurations
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    rest: RestConfig = field(default_factory=RestConfig)
    mcp: McpConfig = field(default_factory=McpConfig)
    data: DataConfig = field(default_factory=DataConfig)
    performance: PerformanceConfig = field(default_factory=PerformanceConfig)
    security: SecurityConfig = field(default_factory=SecurityConfig)
    cache: CacheConfig = field(default_factory=CacheConfig)


class ConfigManager:
    """Configuration manager with support for multiple config sources."""
    
    def __init__(self, config_file: Optional[str] = None):
        """
        Initialize configuration manager.
        
        Args:
            config_file: Path to configuration file (JSON or YAML).
        """
        self.config_file = config_file
        self._config: Optional[AppConfig] = None
    
    def load_config(self) -> AppConfig:
        """
        Load configuration from multiple sources in order of precedence:
        1. Environment variables
        2. Configuration file (if specified)
        3. Default values
        
        Returns:
            AppConfig: Loaded configuration object.
        """
        if self._config is not None:
            return self._config
        
        # Start with default configuration
        config = AppConfig()
        
        # Load from configuration file if specified
        if self.config_file:
            file_config = self._load_config_file(self.config_file)
            if file_config:
                config = self._merge_config(config, file_config)
        
        # Override with environment variables
        config = self._load_from_environment(config)
        
        # Store and return
        self._config = config
        return config
    
    def _load_config_file(self, file_path: str) -> Optional[Dict[str, Any]]:
        """Load configuration from file."""
        try:
            path = Path(file_path)
            if not path.exists():
                return None
            
            with open(path, 'r') as f:
                if path.suffix.lower() in ['.yaml', '.yml']:
                    return yaml.safe_load(f)
                elif path.suffix.lower() == '.json':
                    return json.load(f)
                else:
                    raise ValueError(f"Unsupported config file format: {path.suffix}")
        
        except Exception as e:
            print(f"Warning: Failed to load config file {file_path}: {e}")
            return None
    
    def _merge_config(self, base_config: AppConfig, file_config: Dict[str, Any]) -> AppConfig:
        """Merge file configuration into base configuration."""
        # Top-level settings
        if 'mode' in file_config:
            base_config.mode = file_config['mode']
        if 'debug' in file_config:
            base_config.debug = file_config['debug']
        if 'environment' in file_config:
            base_config.environment = file_config['environment']
        
        # Logging configuration
        if 'logging' in file_config:
            logging_config = file_config['logging']
            for key, value in logging_config.items():
                if hasattr(base_config.logging, key):
                    setattr(base_config.logging, key, value)
        
        # REST configuration
        if 'rest' in file_config:
            rest_config = file_config['rest']
            for key, value in rest_config.items():
                if hasattr(base_config.rest, key):
                    setattr(base_config.rest, key, value)
        
        # MCP configuration
        if 'mcp' in file_config:
            mcp_config = file_config['mcp']
            for key, value in mcp_config.items():
                if hasattr(base_config.mcp, key):
                    setattr(base_config.mcp, key, value)
        
        # Data configuration
        if 'data' in file_config:
            data_config = file_config['data']
            for key, value in data_config.items():
                if hasattr(base_config.data, key):
                    setattr(base_config.data, key, value)
        
        # Performance configuration
        if 'performance' in file_config:
            perf_config = file_config['performance']
            for key, value in perf_config.items():
                if hasattr(base_config.performance, key):
                    setattr(base_config.performance, key, value)
        
        # Security configuration
        if 'security' in file_config:
            sec_config = file_config['security']
            for key, value in sec_config.items():
                if key in ['public_rate_limit', 'authenticated_rate_limit', 'admin_rate_limit']:
                    # Handle rate limit rule sub-objects
                    if isinstance(value, dict):
                        current_rule = getattr(base_config.security, key)
                        for rule_key, rule_value in value.items():
                            if hasattr(current_rule, rule_key):
                                setattr(current_rule, rule_key, rule_value)
                elif hasattr(base_config.security, key):
                    setattr(base_config.security, key, value)
        
        return base_config
    
    def _load_from_environment(self, config: AppConfig) -> AppConfig:
        """Load configuration from environment variables."""
        # Top-level environment variables
        config.mode = os.getenv('TS_API_MODE', config.mode)
        config.debug = os.getenv('TS_API_DEBUG', str(config.debug)).lower() == 'true'
        config.environment = os.getenv('TS_API_ENVIRONMENT', config.environment)
        
        # Logging environment variables
        config.logging.level = os.getenv('TS_API_LOG_LEVEL', config.logging.level)
        config.logging.json_format = os.getenv('TS_API_LOG_JSON', str(config.logging.json_format)).lower() == 'true'
        config.logging.file_path = os.getenv('TS_API_LOG_FILE', config.logging.file_path)
        
        # REST API environment variables
        config.rest.host = os.getenv('TS_API_REST_HOST', config.rest.host)
        config.rest.port = int(os.getenv('TS_API_REST_PORT', str(config.rest.port)))
        config.rest.workers = int(os.getenv('TS_API_REST_WORKERS', str(config.rest.workers)))
        
        # MCP environment variables
        config.mcp.server_name = os.getenv('TS_API_MCP_SERVER_NAME', config.mcp.server_name)
        config.mcp.transport = os.getenv('TS_API_MCP_TRANSPORT', config.mcp.transport)
        config.mcp.http_host = os.getenv('TS_API_MCP_HTTP_HOST', config.mcp.http_host)
        config.mcp.http_port = int(os.getenv('TS_API_MCP_HTTP_PORT', str(config.mcp.http_port)))
        
        # Data configuration environment variables
        config.data.default_limit = int(os.getenv('TS_API_DEFAULT_LIMIT', str(config.data.default_limit)))
        config.data.max_limit = int(os.getenv('TS_API_MAX_LIMIT', str(config.data.max_limit)))
        config.data.cache_enabled = os.getenv('TS_API_CACHE_ENABLED', str(config.data.cache_enabled)).lower() == 'true'
        config.data.cache_ttl = int(os.getenv('TS_API_CACHE_TTL', str(config.data.cache_ttl)))
        
        # Performance configuration
        config.performance.max_concurrent_requests = int(os.getenv('TS_API_MAX_CONCURRENT', str(config.performance.max_concurrent_requests)))
        config.performance.memory_limit_mb = int(os.getenv('TS_API_MEMORY_LIMIT_MB', str(config.performance.memory_limit_mb)))
        
        # Security configuration environment variables
        config.security.enable_security = os.getenv('TS_API_ENABLE_SECURITY', str(config.security.enable_security)).lower() == 'true'
        config.security.enable_rate_limiting = os.getenv('TS_API_ENABLE_RATE_LIMITING', str(config.security.enable_rate_limiting)).lower() == 'true'
        config.security.enable_security_headers = os.getenv('TS_API_ENABLE_SECURITY_HEADERS', str(config.security.enable_security_headers)).lower() == 'true'
        config.security.enable_ip_filtering = os.getenv('TS_API_ENABLE_IP_FILTERING', str(config.security.enable_ip_filtering)).lower() == 'true'
        config.security.enable_input_validation = os.getenv('TS_API_ENABLE_INPUT_VALIDATION', str(config.security.enable_input_validation)).lower() == 'true'
        
        # Rate limiting rules
        if os.getenv('TS_API_PUBLIC_RATE_LIMIT'):
            config.security.public_rate_limit.requests_per_minute = int(os.getenv('TS_API_PUBLIC_RATE_LIMIT'))
        if os.getenv('TS_API_AUTH_RATE_LIMIT'):
            config.security.authenticated_rate_limit.requests_per_minute = int(os.getenv('TS_API_AUTH_RATE_LIMIT'))
        if os.getenv('TS_API_ADMIN_RATE_LIMIT'):
            config.security.admin_rate_limit.requests_per_minute = int(os.getenv('TS_API_ADMIN_RATE_LIMIT'))
        
        # Cache configuration environment variables
        config.cache.enabled = os.getenv('TS_API_CACHE_ENABLED', str(config.cache.enabled)).lower() == 'true'
        config.cache.backend = os.getenv('TS_API_CACHE_BACKEND', config.cache.backend)
        config.cache.default_ttl = int(os.getenv('TS_API_CACHE_TTL', str(config.cache.default_ttl)))
        config.cache.max_size = int(os.getenv('TS_API_CACHE_MAX_SIZE', str(config.cache.max_size)))
        config.cache.redis_url = os.getenv('TS_API_REDIS_URL', config.cache.redis_url)
        config.cache.redis_db = int(os.getenv('TS_API_REDIS_DB', str(config.cache.redis_db)))
        config.cache.strategy = os.getenv('TS_API_CACHE_STRATEGY', config.cache.strategy)
        config.cache.compression_enabled = os.getenv('TS_API_CACHE_COMPRESSION', str(config.cache.compression_enabled)).lower() == 'true'
        
        return config
    
    def save_config(self, file_path: str, format: str = 'yaml') -> bool:
        """
        Save current configuration to file.
        
        Args:
            file_path: Output file path.
            format: Output format ('yaml' or 'json').
            
        Returns:
            bool: True if successful, False otherwise.
        """
        if self._config is None:
            return False
        
        try:
            config_dict = self._config_to_dict(self._config)
            
            with open(file_path, 'w') as f:
                if format.lower() == 'yaml':
                    yaml.dump(config_dict, f, default_flow_style=False, indent=2)
                elif format.lower() == 'json':
                    json.dump(config_dict, f, indent=2, default=str)
                else:
                    raise ValueError(f"Unsupported format: {format}")
            
            return True
        
        except Exception as e:
            print(f"Error saving config to {file_path}: {e}")
            return False
    
    def _config_to_dict(self, config: AppConfig) -> Dict[str, Any]:
        """Convert AppConfig to dictionary."""
        return {
            'mode': config.mode,
            'debug': config.debug,
            'environment': config.environment,
            'logging': {
                'level': config.logging.level,
                'format': config.logging.format,
                'json_format': config.logging.json_format,
                'file_path': config.logging.file_path,
                'max_bytes': config.logging.max_bytes,
                'backup_count': config.logging.backup_count,
                'console_output': config.logging.console_output
            },
            'rest': {
                'host': config.rest.host,
                'port': config.rest.port,
                'reload': config.rest.reload,
                'workers': config.rest.workers,
                'title': config.rest.title,
                'description': config.rest.description,
                'version': config.rest.version
            },
            'mcp': {
                'server_name': config.mcp.server_name,
                'server_version': config.mcp.server_version,
                'transport': config.mcp.transport,
                'http_host': config.mcp.http_host,
                'http_port': config.mcp.http_port,
                'max_connections': config.mcp.max_connections,
                'request_timeout': config.mcp.request_timeout
            },
            'data': {
                'default_frequency': config.data.default_frequency,
                'default_limit': config.data.default_limit,
                'max_limit': config.data.max_limit,
                'default_days_back': config.data.default_days_back,
                'cache_enabled': config.data.cache_enabled,
                'cache_ttl': config.data.cache_ttl,
                'available_metrics': config.data.available_metrics
            },
            'performance': {
                'enable_metrics': config.performance.enable_metrics,
                'slow_query_threshold': config.performance.slow_query_threshold,
                'max_concurrent_requests': config.performance.max_concurrent_requests,
                'health_check_interval': config.performance.health_check_interval,
                'memory_limit_mb': config.performance.memory_limit_mb
            },
            'security': {
                'enable_security': config.security.enable_security,
                'enable_rate_limiting': config.security.enable_rate_limiting,
                'enable_security_headers': config.security.enable_security_headers,
                'enable_ip_filtering': config.security.enable_ip_filtering,
                'enable_input_validation': config.security.enable_input_validation,
                'public_rate_limit': {
                    'requests_per_minute': config.security.public_rate_limit.requests_per_minute,
                    'requests_per_hour': config.security.public_rate_limit.requests_per_hour,
                    'burst_limit': config.security.public_rate_limit.burst_limit,
                    'window_size': config.security.public_rate_limit.window_size
                },
                'authenticated_rate_limit': {
                    'requests_per_minute': config.security.authenticated_rate_limit.requests_per_minute,
                    'requests_per_hour': config.security.authenticated_rate_limit.requests_per_hour,
                    'burst_limit': config.security.authenticated_rate_limit.burst_limit,
                    'window_size': config.security.authenticated_rate_limit.window_size
                },
                'admin_rate_limit': {
                    'requests_per_minute': config.security.admin_rate_limit.requests_per_minute,
                    'requests_per_hour': config.security.admin_rate_limit.requests_per_hour,
                    'burst_limit': config.security.admin_rate_limit.burst_limit,
                    'window_size': config.security.admin_rate_limit.window_size
                },
                'cors_origins': config.security.cors_origins,
                'cors_methods': config.security.cors_methods,
                'cors_headers': config.security.cors_headers,
                'max_query_length': config.security.max_query_length,
                'max_metric_name_length': config.security.max_metric_name_length,
                'max_request_size': config.security.max_request_size,
                'allowed_aggregations': config.security.allowed_aggregations,
                'allowed_frequencies': config.security.allowed_frequencies,
                'blocked_ips': config.security.blocked_ips,
                'allowed_ips': config.security.allowed_ips,
                'blocked_user_agents': config.security.blocked_user_agents
            }
        }
    
    def validate_config(self) -> List[str]:
        """
        Validate configuration and return list of validation errors.
        
        Returns:
            List[str]: List of validation error messages.
        """
        if self._config is None:
            return ["Configuration not loaded"]
        
        errors = []
        config = self._config
        
        # Validate mode
        if config.mode not in ['rest', 'mcp', 'hybrid']:
            errors.append(f"Invalid mode '{config.mode}'. Must be 'rest', 'mcp', or 'hybrid'")
        
        # Validate ports
        if not (1 <= config.rest.port <= 65535):
            errors.append(f"Invalid REST port {config.rest.port}. Must be between 1 and 65535")
        
        if not (1 <= config.mcp.http_port <= 65535):
            errors.append(f"Invalid MCP HTTP port {config.mcp.http_port}. Must be between 1 and 65535")
        
        # Validate logging level
        valid_log_levels = ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']
        if config.logging.level.upper() not in valid_log_levels:
            errors.append(f"Invalid log level '{config.logging.level}'. Must be one of: {valid_log_levels}")
        
        # Validate data limits
        if config.data.default_limit > config.data.max_limit:
            errors.append(f"Default limit ({config.data.default_limit}) cannot exceed max limit ({config.data.max_limit})")
        
        # Validate MCP transport
        if config.mcp.transport not in ['stdio', 'http']:
            errors.append(f"Invalid MCP transport '{config.mcp.transport}'. Must be 'stdio' or 'http'")
        
        return errors


# Global configuration instance
_config_manager = ConfigManager()


def get_config() -> AppConfig:
    """Get the current application configuration."""
    return _config_manager.load_config()


def init_config(config_file: Optional[str] = None) -> AppConfig:
    """
    Initialize configuration with optional config file.
    
    Args:
        config_file: Path to configuration file.
        
    Returns:
        AppConfig: Loaded configuration.
    """
    global _config_manager
    _config_manager = ConfigManager(config_file)
    return _config_manager.load_config()


if __name__ == "__main__":
    # Example usage and testing
    config = get_config()
    print(f"Current configuration mode: {config.mode}")
    print(f"REST API will run on {config.rest.host}:{config.rest.port}")
    print(f"MCP server name: {config.mcp.server_name}")
    print(f"Log level: {config.logging.level}")
    
    # Validate configuration
    errors = _config_manager.validate_config()
    if errors:
        print("Configuration validation errors:")
        for error in errors:
            print(f"  - {error}")
    else:
        print("Configuration is valid!")