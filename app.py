#!/usr/bin/env python3
"""
Unified Entry Point for Time Series API
Supports both REST and MCP server modes with hybrid operation capability
"""

import asyncio
import argparse
import signal
import sys
import logging
import json
from datetime import datetime
from typing import Optional, List, Dict, Any
from pathlib import Path
import threading
import time
import os
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import pandas as pd

from config import init_config, AppConfig, get_config
from mcp_server import server as mcp_server, run_server as run_mcp_server
from security import SecurityMiddleware, init_security, get_security_config, get_rate_limiter
from auth import init_auth, get_oauth2_handler
import main


# Global state for application management
class AppState:
    def __init__(self):
        self.config: Optional[AppConfig] = None
        self.rest_server_task: Optional[asyncio.Task] = None
        self.mcp_server_task: Optional[asyncio.Task] = None
        self.shutdown_event = asyncio.Event()
        self.startup_time = datetime.now()
        self.health_status = "initializing"
        self.performance_metrics = {
            "requests_total": 0,
            "requests_active": 0,
            "errors_total": 0,
            "uptime_seconds": 0
        }
        self.security_middleware = None
        self.rate_limiter = None


# Global application state
app_state = AppState()


def setup_logging(config: AppConfig) -> logging.Logger:
    """
    Set up structured logging based on configuration.
    
    Args:
        config: Application configuration.
        
    Returns:
        logging.Logger: Configured logger instance.
    """
    logger = logging.getLogger("ts_api")
    logger.setLevel(getattr(logging, config.logging.level.upper()))
    
    # Clear existing handlers
    logger.handlers.clear()
    
    # Create formatter
    if config.logging.json_format:
        # JSON structured logging
        class JSONFormatter(logging.Formatter):
            def format(self, record):
                log_entry = {
                    "timestamp": datetime.utcnow().isoformat(),
                    "level": record.levelname,
                    "logger": record.name,
                    "message": record.getMessage(),
                    "module": record.module,
                    "function": record.funcName,
                    "line": record.lineno
                }
                
                # Add extra fields if present
                if hasattr(record, 'extra'):
                    log_entry.update(record.extra)
                
                return json.dumps(log_entry)
        
        formatter = JSONFormatter()
    else:
        # Standard text formatting
        formatter = logging.Formatter(config.logging.format)
    
    # Console handler
    if config.logging.console_output:
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setFormatter(formatter)
        logger.addHandler(console_handler)
    
    # File handler
    if config.logging.file_path:
        from logging.handlers import RotatingFileHandler
        file_handler = RotatingFileHandler(
            config.logging.file_path,
            maxBytes=config.logging.max_bytes,
            backupCount=config.logging.backup_count
        )
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    
    return logger


class UnifiedApp:
    """
    Unified application manager supporting both REST and MCP server modes.
    """
    
    def __init__(self, config: AppConfig):
        """
        Initialize the unified application.
        
        Args:
            config: Application configuration.
        """
        self.config = config
        self.logger = setup_logging(config)
        self.rest_app: Optional[FastAPI] = None
        self.performance_monitor_task: Optional[asyncio.Task] = None
        
        # Initialize security system if enabled
        if config.security.enable_security:
            try:
                # Convert config.security to security.SecurityConfig format
                from security import SecurityConfig, RateLimitRule
                security_config = SecurityConfig(
                    default_rate_limit=RateLimitRule(
                        requests_per_minute=config.security.public_rate_limit.requests_per_minute,
                        requests_per_hour=config.security.public_rate_limit.requests_per_hour,
                        burst_limit=config.security.public_rate_limit.burst_limit,
                        window_size=config.security.public_rate_limit.window_size
                    ),
                    authenticated_rate_limit=RateLimitRule(
                        requests_per_minute=config.security.authenticated_rate_limit.requests_per_minute,
                        requests_per_hour=config.security.authenticated_rate_limit.requests_per_hour,
                        burst_limit=config.security.authenticated_rate_limit.burst_limit,
                        window_size=config.security.authenticated_rate_limit.window_size
                    ),
                    admin_rate_limit=RateLimitRule(
                        requests_per_minute=config.security.admin_rate_limit.requests_per_minute,
                        requests_per_hour=config.security.admin_rate_limit.requests_per_hour,
                        burst_limit=config.security.admin_rate_limit.burst_limit,
                        window_size=config.security.admin_rate_limit.window_size
                    ),
                    enable_security_headers=config.security.enable_security_headers,
                    cors_origins=config.security.cors_origins,
                    cors_methods=config.security.cors_methods,
                    cors_headers=config.security.cors_headers,
                    max_query_length=config.security.max_query_length,
                    max_metric_name_length=config.security.max_metric_name_length,
                    max_request_size=config.security.max_request_size,
                    allowed_aggregations=set(config.security.allowed_aggregations),
                    allowed_frequencies=set(config.security.allowed_frequencies),
                    blocked_ips=set(config.security.blocked_ips),
                    allowed_ips=set(config.security.allowed_ips) if config.security.allowed_ips else None,
                    blocked_user_agents=set(config.security.blocked_user_agents)
                )
                
                init_security(security_config)
                app_state.rate_limiter = get_rate_limiter()
                
                # Initialize authentication if needed
                from auth import JWTConfig
                jwt_config = JWTConfig()
                init_auth(jwt_config)
                
                self.logger.info("Security system initialized", extra={
                    "rate_limiting_enabled": config.security.enable_rate_limiting,
                    "security_headers_enabled": config.security.enable_security_headers,
                    "ip_filtering_enabled": config.security.enable_ip_filtering,
                    "input_validation_enabled": config.security.enable_input_validation
                })
                
            except Exception as e:
                self.logger.error(f"Failed to initialize security system: {e}")
                # Continue without security if initialization fails
                config.security.enable_security = False
        
        app_state.config = config
        app_state.health_status = "ready"
        
        self.logger.info(f"Initialized UnifiedApp in {config.mode} mode", extra={
            "mode": config.mode,
            "environment": config.environment,
            "debug": config.debug,
            "security_enabled": config.security.enable_security
        })
    
    async def start_rest_server(self) -> None:
        """Start the REST API server."""
        try:
            self.logger.info(f"Starting REST server on {self.config.rest.host}:{self.config.rest.port}")
            
            # Create FastAPI app with enhanced configuration
            self.rest_app = self._create_rest_app()
            
            # Configure uvicorn
            uvicorn_config = uvicorn.Config(
                app=self.rest_app,
                host=self.config.rest.host,
                port=self.config.rest.port,
                reload=self.config.rest.reload and self.config.debug,
                workers=1 if self.config.debug else self.config.rest.workers,
                log_level=self.config.logging.level.lower(),
                access_log=True
            )
            
            server = uvicorn.Server(uvicorn_config)
            
            # Run in task for hybrid mode
            app_state.rest_server_task = asyncio.create_task(server.serve())
            await app_state.rest_server_task
            
        except Exception as e:
            self.logger.error(f"Failed to start REST server: {e}")
            app_state.health_status = "error"
            raise
    
    def _create_rest_app(self) -> FastAPI:
        """Create and configure FastAPI application."""
        # Use the existing FastAPI app from main.py but with enhanced configuration
        app = FastAPI(
            title=self.config.rest.title,
            description=self.config.rest.description,
            version=self.config.rest.version,
            docs_url=self.config.rest.docs_url,
            redoc_url=self.config.rest.redoc_url
        )
        
        # Add CORS middleware first
        if self.config.security.enable_security and self.config.security.cors_origins:
            app.add_middleware(
                CORSMiddleware,
                allow_origins=self.config.security.cors_origins,
                allow_credentials=True,
                allow_methods=self.config.security.cors_methods,
                allow_headers=self.config.security.cors_headers,
            )
            self.logger.info("CORS middleware enabled", extra={
                "origins": self.config.security.cors_origins,
                "methods": self.config.security.cors_methods
            })
        
        # Add SecurityMiddleware if security is enabled
        if self.config.security.enable_security:
            try:
                from security import SecurityConfig, RateLimitRule
                security_config = get_security_config()
                security_middleware = SecurityMiddleware(app, security_config)
                app.add_middleware(SecurityMiddleware, config=security_config)
                app_state.security_middleware = security_middleware
                
                self.logger.info("SecurityMiddleware enabled", extra={
                    "rate_limiting": self.config.security.enable_rate_limiting,
                    "input_validation": self.config.security.enable_input_validation,
                    "ip_filtering": self.config.security.enable_ip_filtering
                })
            except Exception as e:
                self.logger.error(f"Failed to add SecurityMiddleware: {e}")
                # Continue without security middleware
        
        # Add middleware for logging and performance monitoring
        @app.middleware("http")
        async def logging_middleware(request, call_next):
            start_time = time.time()
            app_state.performance_metrics["requests_active"] += 1
            
            try:
                response = await call_next(request)
                processing_time = time.time() - start_time
                
                self.logger.info(f"{request.method} {request.url.path}", extra={
                    "method": request.method,
                    "path": str(request.url.path),
                    "status_code": response.status_code,
                    "processing_time": processing_time,
                    "client_ip": request.client.host if request.client else None
                })
                
                app_state.performance_metrics["requests_total"] += 1
                
                if processing_time > self.config.performance.slow_query_threshold:
                    self.logger.warning(f"Slow query detected: {processing_time:.2f}s", extra={
                        "path": str(request.url.path),
                        "processing_time": processing_time
                    })
                
                return response
                
            except Exception as e:
                self.logger.error(f"Request error: {e}", extra={
                    "method": request.method,
                    "path": str(request.url.path),
                    "error": str(e)
                })
                app_state.performance_metrics["errors_total"] += 1
                raise
            finally:
                app_state.performance_metrics["requests_active"] -= 1
        
        # Include routes from main.py
        app.include_router(main.app.router)
        
        # Add health check endpoint
        @app.get("/health")
        async def health_check():
            """Health check endpoint for monitoring."""
            uptime_seconds = (datetime.now() - app_state.startup_time).total_seconds()
            app_state.performance_metrics["uptime_seconds"] = uptime_seconds
            
            health_data = {
                "status": app_state.health_status,
                "mode": self.config.mode,
                "uptime_seconds": uptime_seconds,
                "metrics": app_state.performance_metrics,
                "timestamp": datetime.utcnow().isoformat()
            }
            
            # Add security/rate limiting status if enabled
            if self.config.security.enable_security:
                security_status = {
                    "security_enabled": True,
                    "rate_limiting_enabled": self.config.security.enable_rate_limiting,
                    "security_headers_enabled": self.config.security.enable_security_headers,
                    "ip_filtering_enabled": self.config.security.enable_ip_filtering,
                    "input_validation_enabled": self.config.security.enable_input_validation
                }
                
                # Add rate limiter statistics if available
                if app_state.rate_limiter and self.config.security.enable_rate_limiting:
                    try:
                        # Clean up expired entries and get stats
                        cleaned_count = app_state.rate_limiter.cleanup_expired()
                        total_clients = len(app_state.rate_limiter.clients)
                        
                        security_status["rate_limiter"] = {
                            "active_clients": total_clients,
                            "expired_cleaned": cleaned_count,
                            "rate_limits": {
                                "public": {
                                    "requests_per_minute": self.config.security.public_rate_limit.requests_per_minute,
                                    "burst_limit": self.config.security.public_rate_limit.burst_limit
                                },
                                "authenticated": {
                                    "requests_per_minute": self.config.security.authenticated_rate_limit.requests_per_minute,
                                    "burst_limit": self.config.security.authenticated_rate_limit.burst_limit
                                },
                                "admin": {
                                    "requests_per_minute": self.config.security.admin_rate_limit.requests_per_minute,
                                    "burst_limit": self.config.security.admin_rate_limit.burst_limit
                                }
                            }
                        }
                    except Exception as e:
                        security_status["rate_limiter"] = {"error": f"Failed to get rate limiter stats: {e}"}
                
                # Add MCP server rate limiting status in hybrid mode
                if self.config.mode in ['mcp', 'hybrid']:
                    try:
                        from mcp_server import rate_limiting_enabled, rate_limit_rules
                        security_status["mcp_rate_limiting"] = {
                            "enabled": rate_limiting_enabled,
                            "rules": {
                                "public": {
                                    "requests_per_minute": rate_limit_rules["public"].requests_per_minute,
                                    "burst_limit": rate_limit_rules["public"].burst_limit
                                },
                                "authenticated": {
                                    "requests_per_minute": rate_limit_rules["authenticated"].requests_per_minute,
                                    "burst_limit": rate_limit_rules["authenticated"].burst_limit
                                },
                                "admin": {
                                    "requests_per_minute": rate_limit_rules["admin"].requests_per_minute,
                                    "burst_limit": rate_limit_rules["admin"].burst_limit
                                }
                            }
                        }
                    except Exception as e:
                        security_status["mcp_rate_limiting"] = {"error": f"Failed to get MCP rate limiter info: {e}"}
                
                health_data["security"] = security_status
            else:
                health_data["security"] = {"security_enabled": False}
            
            return health_data
        
        # Add configuration endpoint for debugging
        @app.get("/config")
        async def get_configuration():
            """Get current configuration (for debugging)."""
            if not self.config.debug:
                return {"error": "Configuration endpoint only available in debug mode"}
            
            config_data = {
                "mode": self.config.mode,
                "environment": self.config.environment,
                "logging_level": self.config.logging.level,
                "rest_config": {
                    "host": self.config.rest.host,
                    "port": self.config.rest.port,
                    "workers": self.config.rest.workers
                },
                "mcp_config": {
                    "server_name": self.config.mcp.server_name,
                    "transport": self.config.mcp.transport
                } if self.config.mode in ['mcp', 'hybrid'] else None,
                "security_config": {
                    "enabled": self.config.security.enable_security,
                    "rate_limiting": self.config.security.enable_rate_limiting,
                    "security_headers": self.config.security.enable_security_headers,
                    "ip_filtering": self.config.security.enable_ip_filtering,
                    "input_validation": self.config.security.enable_input_validation,
                    "public_rate_limit": {
                        "requests_per_minute": self.config.security.public_rate_limit.requests_per_minute,
                        "burst_limit": self.config.security.public_rate_limit.burst_limit
                    },
                    "authenticated_rate_limit": {
                        "requests_per_minute": self.config.security.authenticated_rate_limit.requests_per_minute,
                        "burst_limit": self.config.security.authenticated_rate_limit.burst_limit
                    },
                    "admin_rate_limit": {
                        "requests_per_minute": self.config.security.admin_rate_limit.requests_per_minute,
                        "burst_limit": self.config.security.admin_rate_limit.burst_limit
                    }
                } if self.config.security.enable_security else {"enabled": False}
            }
            
            return config_data
        
        return app
    
    async def start_mcp_server(self) -> None:
        """Start the MCP server."""
        try:
            self.logger.info(f"Starting MCP server '{self.config.mcp.server_name}' with {self.config.mcp.transport} transport")
            
            # Initialize MCP server with security configuration if enabled
            if self.config.security.enable_security:
                from mcp_server import init_rate_limiting
                from security import RateLimitRule
                
                # Convert config rate limit rules to MCP server format
                mcp_rate_rules = {
                    "public": RateLimitRule(
                        requests_per_minute=self.config.security.public_rate_limit.requests_per_minute,
                        requests_per_hour=self.config.security.public_rate_limit.requests_per_hour,
                        burst_limit=self.config.security.public_rate_limit.burst_limit,
                        window_size=self.config.security.public_rate_limit.window_size
                    ),
                    "authenticated": RateLimitRule(
                        requests_per_minute=self.config.security.authenticated_rate_limit.requests_per_minute,
                        requests_per_hour=self.config.security.authenticated_rate_limit.requests_per_hour,
                        burst_limit=self.config.security.authenticated_rate_limit.burst_limit,
                        window_size=self.config.security.authenticated_rate_limit.window_size
                    ),
                    "admin": RateLimitRule(
                        requests_per_minute=self.config.security.admin_rate_limit.requests_per_minute,
                        requests_per_hour=self.config.security.admin_rate_limit.requests_per_hour,
                        burst_limit=self.config.security.admin_rate_limit.burst_limit,
                        window_size=self.config.security.admin_rate_limit.window_size
                    )
                }
                
                init_rate_limiting(
                    enabled=self.config.security.enable_rate_limiting,
                    rules=mcp_rate_rules
                )
                
                self.logger.info("MCP server security initialized", extra={
                    "rate_limiting_enabled": self.config.security.enable_rate_limiting,
                    "public_limit": mcp_rate_rules["public"].requests_per_minute,
                    "authenticated_limit": mcp_rate_rules["authenticated"].requests_per_minute,
                    "admin_limit": mcp_rate_rules["admin"].requests_per_minute
                })
            
            if self.config.mcp.transport == "stdio":
                app_state.mcp_server_task = asyncio.create_task(run_mcp_server())
                await app_state.mcp_server_task
            elif self.config.mcp.transport == "http":
                # HTTP transport would be implemented here with full rate limiting support
                # For now, fall back to STDIO
                self.logger.warning("HTTP transport not yet implemented, falling back to STDIO")
                app_state.mcp_server_task = asyncio.create_task(run_mcp_server())
                await app_state.mcp_server_task
            else:
                raise ValueError(f"Unsupported MCP transport: {self.config.mcp.transport}")
                
        except Exception as e:
            self.logger.error(f"Failed to start MCP server: {e}")
            app_state.health_status = "error"
            raise
    
    async def start_performance_monitor(self) -> None:
        """Start background performance monitoring."""
        while not app_state.shutdown_event.is_set():
            try:
                # Log performance metrics periodically
                uptime = (datetime.now() - app_state.startup_time).total_seconds()
                app_state.performance_metrics["uptime_seconds"] = uptime
                
                self.logger.debug("Performance metrics", extra={
                    "metrics": app_state.performance_metrics
                })
                
                # Check memory usage if configured
                if self.config.performance.memory_limit_mb > 0:
                    try:
                        import psutil
                        process = psutil.Process()
                        memory_mb = process.memory_info().rss / (1024 * 1024)
                        
                        if memory_mb > self.config.performance.memory_limit_mb:
                            self.logger.warning(f"Memory usage ({memory_mb:.1f}MB) exceeds limit ({self.config.performance.memory_limit_mb}MB)")
                    except ImportError:
                        pass  # psutil not available
                
                await asyncio.sleep(self.config.performance.health_check_interval)
                
            except Exception as e:
                self.logger.error(f"Error in performance monitor: {e}")
                await asyncio.sleep(self.config.performance.health_check_interval)
    
    async def run(self) -> None:
        """Run the application in the configured mode."""
        try:
            self.logger.info(f"Starting application in {self.config.mode} mode")
            
            # Start performance monitoring
            if self.config.performance.enable_metrics:
                self.performance_monitor_task = asyncio.create_task(self.start_performance_monitor())
            
            if self.config.mode == "rest":
                await self.start_rest_server()
            elif self.config.mode == "mcp":
                await self.start_mcp_server()
            elif self.config.mode == "hybrid":
                # Run both servers concurrently
                await asyncio.gather(
                    self.start_rest_server(),
                    self.start_mcp_server(),
                    return_exceptions=True
                )
            else:
                raise ValueError(f"Invalid mode: {self.config.mode}")
                
        except Exception as e:
            self.logger.error(f"Application error: {e}")
            app_state.health_status = "error"
            raise
    
    async def shutdown(self) -> None:
        """Gracefully shutdown the application."""
        self.logger.info("Shutting down application...")
        app_state.shutdown_event.set()
        app_state.health_status = "shutting_down"
        
        # Cancel running tasks
        tasks_to_cancel = []
        if app_state.rest_server_task and not app_state.rest_server_task.done():
            tasks_to_cancel.append(app_state.rest_server_task)
        if app_state.mcp_server_task and not app_state.mcp_server_task.done():
            tasks_to_cancel.append(app_state.mcp_server_task)
        if self.performance_monitor_task and not self.performance_monitor_task.done():
            tasks_to_cancel.append(self.performance_monitor_task)
        
        for task in tasks_to_cancel:
            task.cancel()
        
        # Wait for tasks to complete cancellation
        if tasks_to_cancel:
            await asyncio.gather(*tasks_to_cancel, return_exceptions=True)
        
        self.logger.info("Application shutdown complete")


async def run_unified_app(config: AppConfig) -> None:
    """
    Run the unified application with proper signal handling.
    
    Args:
        config: Application configuration.
    """
    app = UnifiedApp(config)
    
    # Set up signal handlers for graceful shutdown
    def signal_handler(signum, frame):
        asyncio.create_task(app.shutdown())
    
    if sys.platform != "win32":
        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)
    
    try:
        await app.run()
    except KeyboardInterrupt:
        await app.shutdown()
    except Exception as e:
        logging.getLogger("ts_api").error(f"Unhandled exception: {e}")
        await app.shutdown()
        raise


def create_sample_config_file(file_path: str) -> None:
    """Create a sample configuration file."""
    sample_config = {
        "mode": "hybrid",
        "debug": False,
        "environment": "development",
        "logging": {
            "level": "INFO",
            "json_format": False,
            "file_path": "logs/ts_api.log",
            "console_output": True
        },
        "rest": {
            "host": "0.0.0.0",
            "port": 8000,
            "workers": 1
        },
        "mcp": {
            "server_name": "timeseries-server",
            "transport": "stdio",
            "http_port": 8001
        },
        "data": {
            "default_limit": 100,
            "max_limit": 10000,
            "cache_enabled": True,
            "cache_ttl": 300
        },
        "performance": {
            "enable_metrics": True,
            "slow_query_threshold": 1.0,
            "max_concurrent_requests": 100
        },
        "security": {
            "enable_security": True,
            "enable_rate_limiting": True,
            "enable_security_headers": True,
            "enable_ip_filtering": False,
            "enable_input_validation": True,
            "public_rate_limit": {
                "requests_per_minute": 60,
                "requests_per_hour": 500,
                "burst_limit": 5,
                "window_size": 60
            },
            "authenticated_rate_limit": {
                "requests_per_minute": 200,
                "requests_per_hour": 2000,
                "burst_limit": 20,
                "window_size": 60
            },
            "admin_rate_limit": {
                "requests_per_minute": 500,
                "requests_per_hour": 5000,
                "burst_limit": 50,
                "window_size": 60
            },
            "cors_origins": ["http://localhost:3000", "http://localhost:8080"],
            "cors_methods": ["GET", "POST", "PUT", "DELETE", "OPTIONS"],
            "cors_headers": ["*"],
            "max_query_length": 1000,
            "max_metric_name_length": 100,
            "max_request_size": 1048576,
            "allowed_aggregations": ["mean", "sum", "min", "max", "count", "std"],
            "allowed_frequencies": ["1T", "5T", "15T", "30T", "1H", "6H", "12H", "1D"],
            "blocked_ips": [],
            "allowed_ips": null,
            "blocked_user_agents": ["bot", "crawler", "scraper"]
        }
    }
    
    import yaml
    with open(file_path, 'w') as f:
        yaml.dump(sample_config, f, default_flow_style=False, indent=2)
    
    print(f"Sample configuration file created: {file_path}")


def main():
    """Main entry point with command-line interface."""
    parser = argparse.ArgumentParser(
        description="Time Series API - Unified REST and MCP Server",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python app.py --mode rest                    # Run REST API only
  python app.py --mode mcp                     # Run MCP server only  
  python app.py --mode hybrid                  # Run both REST and MCP
  python app.py --config config.yaml          # Use config file
  python app.py --create-config config.yaml   # Create sample config
        """
    )
    
    parser.add_argument(
        "--mode",
        choices=["rest", "mcp", "hybrid"],
        default=None,
        help="Server mode: REST API, MCP server, or both (hybrid)"
    )
    
    parser.add_argument(
        "--config",
        type=str,
        help="Path to configuration file (YAML or JSON)"
    )
    
    parser.add_argument(
        "--create-config",
        type=str,
        metavar="FILE",
        help="Create a sample configuration file and exit"
    )
    
    parser.add_argument(
        "--host",
        type=str,
        help="REST API host (overrides config)"
    )
    
    parser.add_argument(
        "--port",
        type=int,
        help="REST API port (overrides config)"
    )
    
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable debug mode"
    )
    
    parser.add_argument(
        "--log-level",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="Set logging level (overrides config)"
    )
    
    parser.add_argument(
        "--validate-config",
        action="store_true",
        help="Validate configuration and exit"
    )
    
    args = parser.parse_args()
    
    # Handle create-config option
    if args.create_config:
        create_sample_config_file(args.create_config)
        return
    
    # Initialize configuration
    config = init_config(args.config)
    
    # Apply command-line overrides
    if args.mode:
        config.mode = args.mode
    if args.host:
        config.rest.host = args.host
    if args.port:
        config.rest.port = args.port
    if args.debug:
        config.debug = True
    if args.log_level:
        config.logging.level = args.log_level
    
    # Handle config validation
    if args.validate_config:
        from config import ConfigManager
        config_manager = ConfigManager()
        config_manager._config = config
        errors = config_manager.validate_config()
        
        if errors:
            print("Configuration validation errors:")
            for error in errors:
                print(f"  - {error}")
            sys.exit(1)
        else:
            print("Configuration is valid!")
            return
    
    # Create logs directory if needed
    if config.logging.file_path:
        log_dir = Path(config.logging.file_path).parent
        log_dir.mkdir(parents=True, exist_ok=True)
    
    # Run the application
    try:
        if sys.platform == "win32":
            # Windows specific event loop policy
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
        
        asyncio.run(run_unified_app(config))
        
    except KeyboardInterrupt:
        print("\nShutdown requested by user")
    except Exception as e:
        print(f"Fatal error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()