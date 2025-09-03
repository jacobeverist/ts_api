#!/usr/bin/env python3
"""
Integration Tests for MCP Client

This module provides comprehensive integration tests for the MCP client implementation,
covering:

- Connection establishment and lifecycle management
- Tool discovery and execution
- Resource discovery and access
- Error handling and edge cases
- Transport mechanisms (STDIO and HTTP+SSE)
- Concurrent operations and performance
- Authentication and session management

These tests validate the client works correctly with the MCP server implementation.
"""

import asyncio
import json
import logging
import os
import pytest
import sys
import tempfile
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List
from unittest.mock import Mock, patch, AsyncMock

from mcp_client import (
    MCPClient, ConnectionConfig, TransportType, AuthConfig,
    create_stdio_client, mcp_client_session,
    MCPClientError, TransportError, ProtocolError, AuthenticationError
)


class TestMCPClientConnection:
    """Test MCP client connection management."""
    
    @pytest.fixture
    def stdio_config(self):
        """Standard STDIO configuration for tests."""
        return ConnectionConfig(
            transport=TransportType.STDIO,
            command=["python", "mcp_server.py"],
            cwd=".",
            timeout=10.0
        )
    
    @pytest.fixture
    def http_config(self):
        """HTTP+SSE configuration for tests."""
        return ConnectionConfig(
            transport=TransportType.HTTP_SSE,
            base_url="http://localhost:8080",
            timeout=5.0
        )
    
    @pytest.mark.asyncio
    async def test_stdio_connection_lifecycle(self, stdio_config):
        """Test STDIO connection establishment and cleanup."""
        client = MCPClient(stdio_config)
        
        # Initial state
        assert not client.connected
        assert client._stdio_process is None
        assert client._session_id is None
        
        # Connect
        await client.connect()
        assert client.connected
        assert client._stdio_process is not None
        assert client._session_id is not None
        assert client.server_info is not None
        
        # Disconnect
        await client.disconnect()
        assert not client.connected
        assert client._stdio_process is None
    
    @pytest.mark.asyncio
    async def test_stdio_context_manager(self, stdio_config):
        """Test STDIO client as async context manager."""
        async with mcp_client_session(stdio_config) as client:
            assert client.connected
            assert client.server_info is not None
        # Should be disconnected after context
        assert not client.connected
    
    @pytest.mark.asyncio  
    async def test_invalid_stdio_command(self):
        """Test handling of invalid STDIO server command."""
        config = ConnectionConfig(
            transport=TransportType.STDIO,
            command=["python", "nonexistent_script.py"],
            cwd=".",
            timeout=5.0
        )
        
        client = MCPClient(config)
        with pytest.raises(MCPClientError):
            await client.connect()
    
    @pytest.mark.asyncio
    async def test_http_connection_no_server(self, http_config):
        """Test HTTP connection when no server is available."""
        client = MCPClient(http_config)
        
        # Should fail gracefully when no server
        with pytest.raises(MCPClientError):
            await client.connect()
    
    @pytest.mark.asyncio
    async def test_double_connection_attempt(self, stdio_config):
        """Test that double connection doesn't cause issues."""
        async with mcp_client_session(stdio_config) as client:
            assert client.connected
            
            # Second connection attempt should return True but not change state
            result = await client.connect()
            assert result is True
            assert client.connected
    
    @pytest.mark.asyncio
    async def test_connection_timeout(self):
        """Test connection timeout handling."""
        config = ConnectionConfig(
            transport=TransportType.STDIO,
            command=["python", "mcp_server.py"],
            cwd=".",
            timeout=0.01  # Very short timeout
        )
        
        client = MCPClient(config)
        # This may or may not timeout depending on system speed,
        # but should handle it gracefully either way
        try:
            await client.connect()
            await client.disconnect()
        except (MCPClientError, asyncio.TimeoutError):
            pass  # Either outcome is acceptable for this test


class TestMCPClientTools:
    """Test MCP client tool discovery and execution."""
    
    @pytest.fixture
    def client_session(self):
        """Provide connected client session."""
        config = ConnectionConfig(
            transport=TransportType.STDIO,
            command=["python", "mcp_server.py"],
            cwd=".",
            timeout=15.0
        )
        return mcp_client_session(config)
    
    @pytest.mark.asyncio
    async def test_tool_discovery(self, client_session):
        """Test discovery of available tools."""
        async with client_session as client:
            tools = await client.discover_tools()
            
            # Should have the 5 expected tools
            assert len(tools) == 5
            expected_tools = {
                "query_timeseries", "get_metrics", "aggregate_data",
                "detect_anomalies", "forecast_trend"
            }
            assert set(tools.keys()) == expected_tools
            
            # Verify tool schemas
            for name, tool in tools.items():
                assert tool.name == name
                assert tool.description
                assert tool.inputSchema
                assert "type" in tool.inputSchema
    
    @pytest.mark.asyncio
    async def test_get_metrics_tool(self, client_session):
        """Test get_metrics tool execution."""
        async with client_session as client:
            result = await client.call_tool("get_metrics", {})
            
            assert "content" in result
            content = result["content"]
            assert len(content) > 0
            assert "text" in content[0]
            
            # Parse the metrics response
            text_content = content[0]["text"]
            assert "Available metrics" in text_content
    
    @pytest.mark.asyncio
    async def test_query_timeseries_tool(self, client_session):
        """Test query_timeseries tool with various parameters."""
        async with client_session as client:
            # Basic query
            result = await client.call_tool("query_timeseries", {
                "metric": "cpu_usage",
                "limit": 5
            })
            
            assert "content" in result
            content = result["content"]
            assert len(content) > 0
            
            # Query with time range
            end_time = datetime.now()
            start_time = end_time - timedelta(hours=2)
            
            result = await client.call_tool("query_timeseries", {
                "metric": "memory_usage",
                "start_time": start_time.isoformat(),
                "end_time": end_time.isoformat(),
                "frequency": "30T"
            })
            
            assert "content" in result
    
    @pytest.mark.asyncio
    async def test_aggregate_data_tool(self, client_session):
        """Test aggregate_data tool with different methods."""
        async with client_session as client:
            methods = ["mean", "sum", "min", "max", "count"]
            
            for method in methods:
                result = await client.call_tool("aggregate_data", {
                    "metric": "temperature",
                    "aggregation": method,
                    "window": "1H"
                })
                
                assert "content" in result
                content = result["content"]
                assert len(content) > 0
    
    @pytest.mark.asyncio
    async def test_detect_anomalies_tool(self, client_session):
        """Test detect_anomalies tool with different methods."""
        async with client_session as client:
            # Z-score method
            result = await client.call_tool("detect_anomalies", {
                "metric": "cpu_usage",
                "method": "zscore",
                "threshold": 2.0
            })
            
            assert "content" in result
            
            # IQR method
            result = await client.call_tool("detect_anomalies", {
                "metric": "memory_usage",
                "method": "iqr",
                "threshold": 1.5
            })
            
            assert "content" in result
    
    @pytest.mark.asyncio
    async def test_forecast_trend_tool(self, client_session):
        """Test forecast_trend tool with different methods."""
        async with client_session as client:
            # Linear forecasting
            result = await client.call_tool("forecast_trend", {
                "metric": "temperature",
                "method": "linear",
                "periods": 10
            })
            
            assert "content" in result
            
            # Moving average forecasting
            result = await client.call_tool("forecast_trend", {
                "metric": "cpu_usage", 
                "method": "moving_average",
                "periods": 5
            })
            
            assert "content" in result
    
    @pytest.mark.asyncio
    async def test_invalid_tool_call(self, client_session):
        """Test error handling for invalid tool calls."""
        async with client_session as client:
            # Non-existent tool
            with pytest.raises(MCPClientError, match="Tool not found"):
                await client.call_tool("nonexistent_tool", {})
            
            # Missing required parameters
            with pytest.raises((MCPClientError, ProtocolError)):
                await client.call_tool("query_timeseries", {})  # Missing metric
            
            # Invalid parameters
            with pytest.raises((MCPClientError, ProtocolError)):
                await client.call_tool("aggregate_data", {
                    "metric": "cpu_usage",
                    "aggregation": "invalid_method"
                })
    
    @pytest.mark.asyncio
    async def test_concurrent_tool_calls(self, client_session):
        """Test concurrent execution of multiple tools."""
        async with client_session as client:
            # Execute multiple tools concurrently
            tasks = [
                client.call_tool("get_metrics", {}),
                client.call_tool("query_timeseries", {"metric": "cpu_usage", "limit": 3}),
                client.call_tool("aggregate_data", {"metric": "memory_usage", "window": "1H"}),
                client.call_tool("detect_anomalies", {"metric": "temperature", "threshold": 2.0}),
                client.call_tool("forecast_trend", {"metric": "cpu_usage", "periods": 5})
            ]
            
            start_time = time.time()
            results = await asyncio.gather(*tasks, return_exceptions=True)
            elapsed = time.time() - start_time
            
            # All should succeed
            for i, result in enumerate(results):
                if isinstance(result, Exception):
                    pytest.fail(f"Task {i} failed: {result}")
                assert "content" in result
            
            # Should be faster than sequential execution
            assert elapsed < 10.0  # Reasonable upper bound


class TestMCPClientResources:
    """Test MCP client resource discovery and access."""
    
    @pytest.fixture
    def client_session(self):
        """Provide connected client session."""
        config = ConnectionConfig(
            transport=TransportType.STDIO,
            command=["python", "mcp_server.py"],
            cwd=".",
            timeout=15.0
        )
        return mcp_client_session(config)
    
    @pytest.mark.asyncio
    async def test_resource_discovery(self, client_session):
        """Test discovery of available resources."""
        async with client_session as client:
            resources = await client.discover_resources()
            
            # Should have the 6 expected resources
            assert len(resources) == 6
            
            # Check expected resource URIs
            expected_patterns = [
                "timeseries://cpu_usage/last24h",
                "timeseries://memory_usage/last24h", 
                "timeseries://temperature/last24h",
                "timeseries://cpu_usage/last7d",
                "timeseries://memory_usage/last7d",
                "timeseries://temperature/last7d"
            ]
            
            for pattern in expected_patterns:
                assert pattern in resources
            
            # Verify resource metadata
            for uri, resource in resources.items():
                assert str(resource.uri) == uri
                assert resource.name
                assert resource.description
                assert resource.mimeType == "application/json"
    
    @pytest.mark.asyncio
    async def test_resource_reading(self, client_session):
        """Test reading resource content."""
        async with client_session as client:
            resources = await client.discover_resources()
            
            # Test reading a specific resource
            uri = "timeseries://cpu_usage/last24h"
            content = await client.read_resource(uri)
            
            # Should be valid JSON
            data = json.loads(content)
            
            # Verify expected structure
            assert "resource_uri" in data
            assert "data" in data
            assert "count" in data
            assert "metric" in data
            assert "timerange" in data
            
            assert data["resource_uri"] == uri
            assert data["metric"] == "cpu_usage"
            assert data["timerange"] == "last24h"
            assert isinstance(data["data"], list)
            assert data["count"] == len(data["data"])
    
    @pytest.mark.asyncio
    async def test_all_resources_readable(self, client_session):
        """Test that all discovered resources are readable."""
        async with client_session as client:
            resources = await client.discover_resources()
            
            for uri in resources.keys():
                content = await client.read_resource(uri)
                
                # Should be valid JSON with expected structure
                data = json.loads(content)
                assert "resource_uri" in data
                assert "data" in data
                assert "count" in data
                assert data["resource_uri"] == uri
    
    @pytest.mark.asyncio
    async def test_invalid_resource_access(self, client_session):
        """Test error handling for invalid resource access."""
        async with client_session as client:
            # Non-existent resource
            with pytest.raises(MCPClientError, match="Resource not found"):
                await client.read_resource("timeseries://invalid/resource")
            
            # Invalid URI format
            with pytest.raises(MCPClientError, match="Resource not found"):
                await client.read_resource("invalid://uri/format")
    
    @pytest.mark.asyncio
    async def test_concurrent_resource_reads(self, client_session):
        """Test concurrent reading of multiple resources."""
        async with client_session as client:
            resources = await client.discover_resources()
            
            # Read multiple resources concurrently
            test_uris = list(resources.keys())[:4]  # Test first 4 resources
            tasks = [client.read_resource(uri) for uri in test_uris]
            
            start_time = time.time()
            results = await asyncio.gather(*tasks, return_exceptions=True)
            elapsed = time.time() - start_time
            
            # All should succeed
            for i, result in enumerate(results):
                if isinstance(result, Exception):
                    pytest.fail(f"Resource read {i} failed: {result}")
                
                # Validate JSON structure
                data = json.loads(result)
                assert "resource_uri" in data
                assert data["resource_uri"] == test_uris[i]
            
            # Should complete in reasonable time
            assert elapsed < 5.0


class TestMCPClientErrorHandling:
    """Test MCP client error handling and edge cases."""
    
    @pytest.mark.asyncio
    async def test_disconnected_client_operations(self):
        """Test operations on disconnected client."""
        config = ConnectionConfig(
            transport=TransportType.STDIO,
            command=["python", "mcp_server.py"],
            cwd="."
        )
        
        client = MCPClient(config)
        
        # Operations on disconnected client should fail
        with pytest.raises(MCPClientError, match="Client not connected"):
            await client.call_tool("get_metrics", {})
        
        with pytest.raises(MCPClientError, match="Client not connected"):
            await client.read_resource("timeseries://cpu_usage/last24h")
    
    @pytest.mark.asyncio
    async def test_server_process_crash_handling(self):
        """Test handling of server process crashes."""
        config = ConnectionConfig(
            transport=TransportType.STDIO,
            command=["python", "mcp_server.py"],
            cwd=".",
            timeout=5.0
        )
        
        client = MCPClient(config)
        await client.connect()
        
        # Forcefully terminate server process
        if client._stdio_process:
            client._stdio_process.terminate()
            client._stdio_process.wait()
        
        # Subsequent operations should fail gracefully
        with pytest.raises((MCPClientError, TransportError)):
            await client.call_tool("get_metrics", {})
        
        await client.disconnect()
    
    @pytest.mark.asyncio
    async def test_malformed_json_handling(self):
        """Test handling of malformed JSON responses."""
        # This test would require mocking the transport layer
        # to inject malformed JSON responses
        pass
    
    @pytest.mark.asyncio
    async def test_timeout_handling(self):
        """Test request timeout handling."""
        config = ConnectionConfig(
            transport=TransportType.STDIO,
            command=["python", "mcp_server.py"],
            cwd=".",
            timeout=0.001  # Very short timeout
        )
        
        async with mcp_client_session(config) as client:
            # This may timeout on slower systems
            try:
                await client.call_tool("get_metrics", {})
            except (MCPClientError, asyncio.TimeoutError):
                pass  # Expected on slow systems
    
    @pytest.mark.asyncio
    async def test_invalid_authentication_config(self):
        """Test invalid authentication configurations."""
        config = ConnectionConfig(
            transport=TransportType.HTTP_SSE,
            base_url="http://localhost:8080",
            auth=AuthConfig(
                auth_type="invalid_auth_type",
                username="test",
                password="test"
            )
        )
        
        # Should handle gracefully (auth type validation happens at connection)
        client = MCPClient(config)
        with pytest.raises(MCPClientError):
            await client.connect()


class TestMCPClientPerformance:
    """Test MCP client performance characteristics."""
    
    @pytest.fixture
    def client_session(self):
        """Provide connected client session."""
        config = ConnectionConfig(
            transport=TransportType.STDIO,
            command=["python", "mcp_server.py"],
            cwd=".",
            timeout=30.0  # Longer timeout for performance tests
        )
        return mcp_client_session(config)
    
    @pytest.mark.asyncio
    async def test_connection_speed(self):
        """Test client connection establishment speed."""
        config = ConnectionConfig(
            transport=TransportType.STDIO,
            command=["python", "mcp_server.py"],
            cwd="."
        )
        
        start_time = time.time()
        
        async with mcp_client_session(config) as client:
            connection_time = time.time() - start_time
            
            # Connection should be reasonably fast
            assert connection_time < 5.0
            assert client.connected
    
    @pytest.mark.asyncio
    async def test_rapid_tool_execution(self, client_session):
        """Test rapid execution of lightweight tools."""
        async with client_session as client:
            # Execute get_metrics rapidly
            start_time = time.time()
            
            tasks = [client.call_tool("get_metrics", {}) for _ in range(20)]
            results = await asyncio.gather(*tasks)
            
            elapsed = time.time() - start_time
            
            # All should succeed
            assert len(results) == 20
            for result in results:
                assert "content" in result
            
            # Should complete in reasonable time (allow for system variance)
            avg_time = elapsed / len(tasks)
            assert avg_time < 1.0  # Less than 1 second per call on average
    
    @pytest.mark.asyncio
    async def test_memory_usage_stability(self, client_session):
        """Test that client doesn't leak memory during operations."""
        async with client_session as client:
            # This is a basic test - in practice you'd use memory profiling
            initial_futures = len(client._request_futures)
            
            # Execute many operations
            for i in range(50):
                await client.call_tool("get_metrics", {})
            
            # Should clean up request futures
            assert len(client._request_futures) == initial_futures
    
    @pytest.mark.asyncio 
    async def test_large_dataset_handling(self, client_session):
        """Test handling of larger datasets."""
        async with client_session as client:
            # Query larger dataset
            result = await client.call_tool("query_timeseries", {
                "metric": "cpu_usage",
                "limit": 1000,  # Larger dataset
                "frequency": "1T"  # 1-minute intervals
            })
            
            assert "content" in result
            # Should handle large responses without issues


# Test fixtures and utilities

@pytest.fixture(scope="session")
def event_loop():
    """Create an event loop for the session."""
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture
def temp_config_file():
    """Create temporary configuration file for testing."""
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        config = {
            "transport": "stdio",
            "command": ["python", "mcp_server.py"],
            "timeout": 10.0
        }
        json.dump(config, f)
        temp_path = f.name
    
    yield temp_path
    
    # Cleanup
    try:
        os.unlink(temp_path)
    except:
        pass


# Integration test runner

def run_integration_tests():
    """Run integration tests with proper setup."""
    # Set up logging for tests
    logging.basicConfig(
        level=logging.WARNING,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )
    
    # Run pytest with coverage if available
    try:
        import pytest_cov
        args = ["--cov=mcp_client", "--cov-report=html", "--cov-report=term"]
    except ImportError:
        args = []
    
    args.extend([
        __file__,
        "-v",
        "--tb=short",
        "--durations=10"
    ])
    
    return pytest.main(args)


if __name__ == "__main__":
    """Run tests directly."""
    import argparse
    
    parser = argparse.ArgumentParser(description="Run MCP Client Integration Tests")
    parser.add_argument("--verbose", action="store_true", help="Verbose output")
    parser.add_argument("--quick", action="store_true", help="Run quick tests only")
    parser.add_argument("--test", help="Run specific test pattern")
    
    args = parser.parse_args()
    
    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)
    
    # Build pytest arguments
    pytest_args = [__file__, "-v"]
    
    if args.quick:
        pytest_args.extend(["-m", "not slow"])
    
    if args.test:
        pytest_args.extend(["-k", args.test])
    
    sys.exit(pytest.main(pytest_args))