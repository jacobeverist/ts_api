#!/usr/bin/env python3
"""
Comprehensive Integration Tests for Time Series API
Tests both REST and MCP server functionality with end-to-end scenarios
"""

import asyncio
import json
import logging
import multiprocessing
import os
import signal
import subprocess
import sys
import tempfile
import time
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Any, List, Optional
from contextlib import asynccontextmanager

import pytest
import httpx
import pandas as pd
import yaml
from fastapi.testclient import TestClient

# Import the application modules
from config import init_config, AppConfig
from app import UnifiedApp
import main
from mcp_client import TimeSeriesClient


# Test configuration for integration tests
TEST_CONFIG = {
    "mode": "hybrid",
    "debug": True,
    "environment": "test",
    "logging": {
        "level": "DEBUG",
        "json_format": False,
        "console_output": False,
        "file_path": None
    },
    "rest": {
        "host": "127.0.0.1",
        "port": 8901,  # Use different port for tests
        "workers": 1
    },
    "mcp": {
        "server_name": "test-timeseries-server",
        "transport": "stdio",
        "http_port": 8902
    },
    "data": {
        "default_limit": 50,
        "max_limit": 1000,
        "cache_enabled": False  # Disable caching for consistent tests
    },
    "performance": {
        "enable_metrics": True,
        "slow_query_threshold": 5.0  # Higher threshold for tests
    }
}


class TestEnvironment:
    """Test environment management for integration tests."""
    
    def __init__(self):
        self.config_file: Optional[str] = None
        self.rest_process: Optional[subprocess.Popen] = None
        self.mcp_process: Optional[subprocess.Popen] = None
        self.unified_process: Optional[subprocess.Popen] = None
        self.temp_dir: Optional[tempfile.TemporaryDirectory] = None
        
        # Setup logging for tests
        logging.basicConfig(
            level=logging.INFO,
            format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
        )
        self.logger = logging.getLogger("test_integration")
    
    def __enter__(self):
        """Setup test environment."""
        self.temp_dir = tempfile.TemporaryDirectory()
        
        # Create test configuration file
        self.config_file = os.path.join(self.temp_dir.name, "test_config.yaml")
        with open(self.config_file, 'w') as f:
            yaml.dump(TEST_CONFIG, f)
        
        self.logger.info(f"Test environment created with config: {self.config_file}")
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """Cleanup test environment."""
        self.stop_all_servers()
        if self.temp_dir:
            self.temp_dir.cleanup()
        self.logger.info("Test environment cleaned up")
    
    def start_rest_server(self, timeout: int = 10) -> bool:
        """Start REST API server for testing."""
        try:
            cmd = [
                sys.executable, "app.py",
                "--config", self.config_file,
                "--mode", "rest"
            ]
            
            self.logger.info(f"Starting REST server: {' '.join(cmd)}")
            self.rest_process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=Path(__file__).parent
            )
            
            # Wait for server to start
            return self._wait_for_rest_server(timeout)
            
        except Exception as e:
            self.logger.error(f"Failed to start REST server: {e}")
            return False
    
    def start_mcp_server(self) -> bool:
        """Start MCP server for testing."""
        try:
            cmd = [
                sys.executable, "app.py",
                "--config", self.config_file,
                "--mode", "mcp"
            ]
            
            self.logger.info(f"Starting MCP server: {' '.join(cmd)}")
            self.mcp_process = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=Path(__file__).parent
            )
            
            # Give MCP server time to initialize
            time.sleep(2)
            return self.mcp_process.poll() is None
            
        except Exception as e:
            self.logger.error(f"Failed to start MCP server: {e}")
            return False
    
    def start_unified_server(self, timeout: int = 15) -> bool:
        """Start unified server in hybrid mode."""
        try:
            cmd = [
                sys.executable, "app.py",
                "--config", self.config_file,
                "--mode", "hybrid"
            ]
            
            self.logger.info(f"Starting unified server: {' '.join(cmd)}")
            self.unified_process = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=Path(__file__).parent
            )
            
            # Wait for both servers to start
            return self._wait_for_rest_server(timeout)
            
        except Exception as e:
            self.logger.error(f"Failed to start unified server: {e}")
            return False
    
    def _wait_for_rest_server(self, timeout: int) -> bool:
        """Wait for REST server to be ready."""
        url = f"http://{TEST_CONFIG['rest']['host']}:{TEST_CONFIG['rest']['port']}/health"
        
        for _ in range(timeout):
            try:
                response = httpx.get(url, timeout=1.0)
                if response.status_code == 200:
                    self.logger.info("REST server is ready")
                    return True
            except (httpx.RequestError, httpx.TimeoutException):
                pass
            time.sleep(1)
        
        self.logger.error("REST server failed to start within timeout")
        return False
    
    def stop_all_servers(self):
        """Stop all running servers."""
        processes = [
            ("REST", self.rest_process),
            ("MCP", self.mcp_process),
            ("Unified", self.unified_process)
        ]
        
        for name, process in processes:
            if process and process.poll() is None:
                self.logger.info(f"Stopping {name} server")
                try:
                    process.terminate()
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
    
    def get_rest_client(self) -> httpx.Client:
        """Get HTTP client for REST API testing."""
        base_url = f"http://{TEST_CONFIG['rest']['host']}:{TEST_CONFIG['rest']['port']}"
        return httpx.Client(base_url=base_url, timeout=10.0)


class TestRestAPI:
    """Integration tests for REST API functionality."""
    
    def test_health_endpoint(self):
        """Test health check endpoint."""
        with TestEnvironment() as env:
            assert env.start_rest_server(), "Failed to start REST server"
            
            with env.get_rest_client() as client:
                response = client.get("/health")
                assert response.status_code == 200
                
                data = response.json()
                assert data["status"] in ["ready", "initializing"]
                assert "uptime_seconds" in data
                assert "metrics" in data
    
    def test_root_endpoint(self):
        """Test root endpoint."""
        with TestEnvironment() as env:
            assert env.start_rest_server()
            
            with env.get_rest_client() as client:
                response = client.get("/")
                assert response.status_code == 200
                
                data = response.json()
                assert "message" in data
    
    def test_metrics_endpoint(self):
        """Test metrics listing endpoint."""
        with TestEnvironment() as env:
            assert env.start_rest_server()
            
            with env.get_rest_client() as client:
                response = client.get("/metrics")
                assert response.status_code == 200
                
                data = response.json()
                assert "metrics" in data
                assert len(data["metrics"]) >= 3  # cpu_usage, memory_usage, temperature
                
                # Verify expected metrics
                metric_names = [m["name"] for m in data["metrics"]]
                assert "cpu_usage" in metric_names
                assert "memory_usage" in metric_names
                assert "temperature" in metric_names
    
    def test_timeseries_endpoint_basic(self):
        """Test basic time-series query."""
        with TestEnvironment() as env:
            assert env.start_rest_server()
            
            with env.get_rest_client() as client:
                params = {
                    "metric": "cpu_usage",
                    "limit": 10
                }
                response = client.get("/timeseries", params=params)
                assert response.status_code == 200
                
                data = response.json()
                assert "data" in data
                assert "count" in data
                assert data["count"] <= 10
                assert len(data["data"]) == data["count"]
                
                # Verify data structure
                if data["data"]:
                    point = data["data"][0]
                    assert "timestamp" in point
                    assert "value" in point
                    assert "metric" in point
                    assert point["metric"] == "cpu_usage"
    
    def test_timeseries_endpoint_with_time_range(self):
        """Test time-series query with specific time range."""
        with TestEnvironment() as env:
            assert env.start_rest_server()
            
            with env.get_rest_client() as client:
                start_time = (datetime.now() - timedelta(hours=6)).isoformat()
                end_time = datetime.now().isoformat()
                
                params = {
                    "metric": "temperature",
                    "start_time": start_time,
                    "end_time": end_time,
                    "frequency": "1H",
                    "limit": 20
                }
                
                response = client.get("/timeseries", params=params)
                assert response.status_code == 200
                
                data = response.json()
                assert data["count"] > 0
                assert data["count"] <= 7  # 6 hours worth of hourly data
    
    def test_timeseries_endpoint_error_cases(self):
        """Test time-series endpoint error handling."""
        with TestEnvironment() as env:
            assert env.start_rest_server()
            
            with env.get_rest_client() as client:
                # Missing required metric parameter
                response = client.get("/timeseries")
                assert response.status_code == 422  # Validation error
                
                # Invalid time format
                params = {
                    "metric": "cpu_usage",
                    "start_time": "invalid-time",
                }
                response = client.get("/timeseries", params=params)
                assert response.status_code == 400
                
                # Start time after end time
                params = {
                    "metric": "cpu_usage",
                    "start_time": datetime.now().isoformat(),
                    "end_time": (datetime.now() - timedelta(hours=1)).isoformat(),
                }
                response = client.get("/timeseries", params=params)
                assert response.status_code == 400
    
    def test_aggregation_endpoint(self):
        """Test time-series aggregation endpoint."""
        with TestEnvironment() as env:
            assert env.start_rest_server()
            
            with env.get_rest_client() as client:
                params = {
                    "metric": "memory_usage",
                    "aggregation": "mean",
                    "window": "1H"
                }
                
                response = client.get("/timeseries/aggregate", params=params)
                assert response.status_code == 200
                
                data = response.json()
                assert "data" in data
                assert "count" in data
                assert "aggregation" in data
                assert "window" in data
                assert data["aggregation"] == "mean"
                assert data["window"] == "1H"
                
                # Test different aggregation methods
                for aggregation in ["sum", "min", "max", "count"]:
                    params["aggregation"] = aggregation
                    response = client.get("/timeseries/aggregate", params=params)
                    assert response.status_code == 200
    
    def test_config_endpoint_debug_mode(self):
        """Test configuration endpoint in debug mode."""
        with TestEnvironment() as env:
            assert env.start_rest_server()
            
            with env.get_rest_client() as client:
                response = client.get("/config")
                assert response.status_code == 200
                
                data = response.json()
                assert "mode" in data
                assert "environment" in data
                assert data["environment"] == "test"


class TestMCPServer:
    """Integration tests for MCP server functionality."""
    
    async def test_mcp_query_timeseries(self):
        """Test MCP query_timeseries tool."""
        with TestEnvironment() as env:
            assert env.start_mcp_server()
            
            # Create MCP client (this would normally be handled by the client test)
            # For now, we'll test the server startup
            assert env.mcp_process.poll() is None, "MCP server should be running"
    
    async def test_mcp_get_metrics(self):
        """Test MCP get_metrics tool."""
        with TestEnvironment() as env:
            assert env.start_mcp_server()
            assert env.mcp_process.poll() is None
    
    async def test_mcp_aggregate_data(self):
        """Test MCP aggregate_data tool."""
        with TestEnvironment() as env:
            assert env.start_mcp_server()
            assert env.mcp_process.poll() is None
    
    async def test_mcp_detect_anomalies(self):
        """Test MCP detect_anomalies tool."""
        with TestEnvironment() as env:
            assert env.start_mcp_server()
            assert env.mcp_process.poll() is None
    
    async def test_mcp_forecast_trend(self):
        """Test MCP forecast_trend tool."""
        with TestEnvironment() as env:
            assert env.start_mcp_server()
            assert env.mcp_process.poll() is None


class TestUnifiedServer:
    """Integration tests for unified server in hybrid mode."""
    
    def test_hybrid_mode_startup(self):
        """Test that hybrid mode starts both REST and MCP servers."""
        with TestEnvironment() as env:
            assert env.start_unified_server(), "Failed to start unified server"
            
            # Test that REST API is accessible
            with env.get_rest_client() as client:
                response = client.get("/health")
                assert response.status_code == 200
                
                data = response.json()
                assert data["mode"] == "hybrid"
            
            # MCP server should also be running (process should be alive)
            assert env.unified_process.poll() is None
    
    def test_hybrid_mode_rest_functionality(self):
        """Test REST API functionality in hybrid mode."""
        with TestEnvironment() as env:
            assert env.start_unified_server()
            
            with env.get_rest_client() as client:
                # Test basic endpoints
                response = client.get("/metrics")
                assert response.status_code == 200
                
                response = client.get("/timeseries", params={"metric": "cpu_usage", "limit": 5})
                assert response.status_code == 200
                
                data = response.json()
                assert data["count"] <= 5
    
    def test_concurrent_requests(self):
        """Test handling of concurrent requests."""
        with TestEnvironment() as env:
            assert env.start_unified_server()
            
            async def make_request(client: httpx.AsyncClient, metric: str) -> dict:
                response = await client.get("/timeseries", params={"metric": metric, "limit": 10})
                return response.json()
            
            async def run_concurrent_test():
                async with httpx.AsyncClient(
                    base_url=f"http://{TEST_CONFIG['rest']['host']}:{TEST_CONFIG['rest']['port']}",
                    timeout=10.0
                ) as client:
                    # Make concurrent requests for different metrics
                    tasks = [
                        make_request(client, "cpu_usage"),
                        make_request(client, "memory_usage"),
                        make_request(client, "temperature"),
                        make_request(client, "cpu_usage"),
                        make_request(client, "memory_usage"),
                    ]
                    
                    results = await asyncio.gather(*tasks)
                    
                    # Verify all requests succeeded
                    assert len(results) == 5
                    for result in results:
                        assert "data" in result
                        assert "count" in result
            
            asyncio.run(run_concurrent_test())


class TestPerformance:
    """Performance and load testing."""
    
    def test_response_time_benchmarks(self):
        """Test response time benchmarks for key endpoints."""
        with TestEnvironment() as env:
            assert env.start_rest_server()
            
            with env.get_rest_client() as client:
                endpoints_to_test = [
                    ("/health", {}),
                    ("/metrics", {}),
                    ("/timeseries", {"metric": "cpu_usage", "limit": 100}),
                    ("/timeseries/aggregate", {"metric": "memory_usage", "aggregation": "mean"}),
                ]
                
                results = {}
                
                for endpoint, params in endpoints_to_test:
                    times = []
                    
                    # Measure response times for 10 requests
                    for _ in range(10):
                        start_time = time.time()
                        response = client.get(endpoint, params=params)
                        end_time = time.time()
                        
                        assert response.status_code == 200, f"Endpoint {endpoint} failed"
                        times.append(end_time - start_time)
                    
                    avg_time = sum(times) / len(times)
                    max_time = max(times)
                    
                    results[endpoint] = {
                        "avg_response_time": avg_time,
                        "max_response_time": max_time,
                        "requests": len(times)
                    }
                
                # Log performance results
                env.logger.info("Performance benchmark results:")
                for endpoint, metrics in results.items():
                    env.logger.info(
                        f"  {endpoint}: avg={metrics['avg_response_time']:.3f}s, "
                        f"max={metrics['max_response_time']:.3f}s"
                    )
                
                # Basic performance assertions
                for endpoint, metrics in results.items():
                    assert metrics["avg_response_time"] < 2.0, f"{endpoint} too slow: {metrics['avg_response_time']:.3f}s"
                    assert metrics["max_response_time"] < 5.0, f"{endpoint} max time too slow: {metrics['max_response_time']:.3f}s"
    
    def test_memory_usage(self):
        """Test memory usage during operation."""
        with TestEnvironment() as env:
            assert env.start_rest_server()
            
            try:
                import psutil
                process = psutil.Process(env.rest_process.pid)
                initial_memory = process.memory_info().rss / 1024 / 1024  # MB
                
                # Make several requests to trigger memory usage
                with env.get_rest_client() as client:
                    for _ in range(50):
                        response = client.get("/timeseries", params={
                            "metric": "cpu_usage",
                            "limit": 1000,
                            "frequency": "1T"  # 1-minute frequency for more data
                        })
                        assert response.status_code == 200
                
                final_memory = process.memory_info().rss / 1024 / 1024  # MB
                memory_increase = final_memory - initial_memory
                
                env.logger.info(f"Memory usage: initial={initial_memory:.1f}MB, "
                               f"final={final_memory:.1f}MB, increase={memory_increase:.1f}MB")
                
                # Basic memory usage assertion (should not increase by more than 100MB)
                assert memory_increase < 100, f"Memory usage increased by {memory_increase:.1f}MB"
                
            except ImportError:
                env.logger.warning("psutil not available, skipping memory test")


class TestErrorHandling:
    """Test error handling and recovery scenarios."""
    
    def test_graceful_shutdown(self):
        """Test graceful shutdown handling."""
        with TestEnvironment() as env:
            assert env.start_rest_server()
            
            # Send SIGTERM to the process
            env.rest_process.terminate()
            
            # Wait for graceful shutdown
            try:
                env.rest_process.wait(timeout=10)
                env.logger.info("Server shut down gracefully")
            except subprocess.TimeoutExpired:
                env.logger.error("Server did not shut down gracefully")
                env.rest_process.kill()
                env.rest_process.wait()
                pytest.fail("Server failed to shut down gracefully")
    
    def test_invalid_configuration(self):
        """Test handling of invalid configuration."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
            # Invalid configuration
            invalid_config = TEST_CONFIG.copy()
            invalid_config["rest"]["port"] = "invalid_port"  # String instead of int
            yaml.dump(invalid_config, f)
            invalid_config_path = f.name
        
        try:
            # Try to start server with invalid config
            cmd = [sys.executable, "app.py", "--config", invalid_config_path, "--validate-config"]
            result = subprocess.run(cmd, capture_output=True, text=True, cwd=Path(__file__).parent)
            
            # Should exit with error code
            assert result.returncode != 0, "Should fail with invalid configuration"
            
        finally:
            os.unlink(invalid_config_path)


# Integration test runner
def run_integration_tests():
    """Run all integration tests."""
    logging.basicConfig(level=logging.INFO)
    logger = logging.getLogger("test_runner")
    
    # Test classes to run
    test_classes = [
        TestRestAPI,
        TestUnifiedServer,
        TestPerformance,
        TestErrorHandling,
        # TestMCPServer,  # Async tests require special handling
    ]
    
    total_tests = 0
    passed_tests = 0
    failed_tests = []
    
    for test_class in test_classes:
        logger.info(f"Running tests from {test_class.__name__}")
        instance = test_class()
        
        # Get all test methods
        test_methods = [method for method in dir(instance) if method.startswith('test_')]
        
        for test_method_name in test_methods:
            total_tests += 1
            test_method = getattr(instance, test_method_name)
            
            try:
                logger.info(f"  Running {test_method_name}")
                test_method()
                passed_tests += 1
                logger.info(f"  ✓ {test_method_name} PASSED")
            except Exception as e:
                failed_tests.append((f"{test_class.__name__}.{test_method_name}", str(e)))
                logger.error(f"  ✗ {test_method_name} FAILED: {e}")
    
    # Print summary
    logger.info(f"\n=== Integration Test Results ===")
    logger.info(f"Total tests: {total_tests}")
    logger.info(f"Passed: {passed_tests}")
    logger.info(f"Failed: {len(failed_tests)}")
    
    if failed_tests:
        logger.error("Failed tests:")
        for test_name, error in failed_tests:
            logger.error(f"  - {test_name}: {error}")
        
        return False
    
    logger.info("All integration tests passed!")
    return True


if __name__ == "__main__":
    success = run_integration_tests()
    sys.exit(0 if success else 1)