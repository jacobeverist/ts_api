#!/usr/bin/env python3
"""
MCP Client Demonstration Script

This script demonstrates the comprehensive usage of the MCP client to interact
with the time-series MCP server. It showcases:

- Connection management for both STDIO and HTTP+SSE transports
- Tool discovery and execution
- Resource discovery and access  
- Error handling and reconnection
- Advanced usage patterns

Run this script to see the MCP client in action with the time-series server.
"""

import asyncio
import json
import logging
import sys
import time
from datetime import datetime, timedelta
from typing import Any, Dict

from mcp_client import (
    MCPClient, ConnectionConfig, TransportType, AuthConfig,
    create_stdio_client, mcp_client_session, MCPClientError
)


class MCPClientDemo:
    """Comprehensive demonstration of MCP client capabilities."""
    
    def __init__(self):
        self.logger = logging.getLogger("mcp_demo")
    
    async def demo_basic_connection(self):
        """Demonstrate basic client connection and server info."""
        print("\n" + "=" * 60)
        print("DEMO 1: Basic Connection and Server Discovery")
        print("=" * 60)
        
        config = ConnectionConfig(
            transport=TransportType.STDIO,
            command=["python", "mcp_server.py"],
            cwd=".",
            timeout=10.0
        )
        
        try:
            async with mcp_client_session(config) as client:
                print(f"✓ Connected successfully!")
                print(f"  Server info: {json.dumps(client.server_info, indent=2)}")
                print(f"  Session ID: {client._session_id}")
                print(f"  Transport: {client.config.transport.value}")
                
        except Exception as e:
            print(f"✗ Connection failed: {e}")
    
    async def demo_tool_discovery_and_execution(self):
        """Demonstrate tool discovery and execution."""
        print("\n" + "=" * 60) 
        print("DEMO 2: Tool Discovery and Execution")
        print("=" * 60)
        
        config = ConnectionConfig(
            transport=TransportType.STDIO,
            command=["python", "mcp_server.py"],
            cwd="."
        )
        
        async with mcp_client_session(config) as client:
            # Discover tools
            tools = await client.discover_tools()
            print(f"✓ Discovered {len(tools)} tools:")
            for name, tool in tools.items():
                print(f"  - {name}: {tool.description}")
            
            print("\n--- Testing Each Tool ---")
            
            # Test get_metrics tool
            print("\n1. Testing get_metrics tool:")
            try:
                result = await client.call_tool("get_metrics", {})
                print(f"   Result: {json.dumps(result, indent=2)}")
            except Exception as e:
                print(f"   Error: {e}")
            
            # Test query_timeseries tool
            print("\n2. Testing query_timeseries tool:")
            try:
                result = await client.call_tool("query_timeseries", {
                    "metric": "cpu_usage",
                    "limit": 5,
                    "frequency": "1H"
                })
                print(f"   Result keys: {list(result.keys())}")
                if "content" in result:
                    print(f"   Data points: {len(result.get('content', []))}")
            except Exception as e:
                print(f"   Error: {e}")
            
            # Test aggregate_data tool  
            print("\n3. Testing aggregate_data tool:")
            try:
                result = await client.call_tool("aggregate_data", {
                    "metric": "memory_usage", 
                    "aggregation": "mean",
                    "window": "2H"
                })
                print(f"   Result keys: {list(result.keys())}")
            except Exception as e:
                print(f"   Error: {e}")
            
            # Test detect_anomalies tool
            print("\n4. Testing detect_anomalies tool:")
            try:
                result = await client.call_tool("detect_anomalies", {
                    "metric": "temperature",
                    "method": "zscore",
                    "threshold": 2.0
                })
                print(f"   Result keys: {list(result.keys())}")
            except Exception as e:
                print(f"   Error: {e}")
            
            # Test forecast_trend tool
            print("\n5. Testing forecast_trend tool:")
            try:
                result = await client.call_tool("forecast_trend", {
                    "metric": "cpu_usage",
                    "method": "linear", 
                    "periods": 5
                })
                print(f"   Result keys: {list(result.keys())}")
            except Exception as e:
                print(f"   Error: {e}")
    
    async def demo_resource_access(self):
        """Demonstrate resource discovery and access."""
        print("\n" + "=" * 60)
        print("DEMO 3: Resource Discovery and Access") 
        print("=" * 60)
        
        config = ConnectionConfig(
            transport=TransportType.STDIO,
            command=["python", "mcp_server.py"],
            cwd="."
        )
        
        async with mcp_client_session(config) as client:
            # Discover resources
            resources = await client.discover_resources()
            print(f"✓ Discovered {len(resources)} resources:")
            for uri, resource in resources.items():
                print(f"  - {uri}")
                print(f"    Name: {resource.name}")
                print(f"    Description: {resource.description}")
                print(f"    MIME Type: {resource.mimeType}")
            
            print("\n--- Reading Resource Data ---")
            
            # Read a few example resources
            test_uris = [
                "timeseries://cpu_usage/last24h",
                "timeseries://memory_usage/last7d", 
                "timeseries://temperature/last24h"
            ]
            
            for uri in test_uris:
                if uri in resources:
                    print(f"\nReading resource: {uri}")
                    try:
                        content = await client.read_resource(uri)
                        data = json.loads(content)
                        print(f"  ✓ Data points: {data.get('count', 0)}")
                        print(f"  ✓ Time range: {data.get('start_time')} to {data.get('end_time')}")
                        print(f"  ✓ Generated at: {data.get('generated_at')}")
                    except Exception as e:
                        print(f"  ✗ Error reading resource: {e}")
    
    async def demo_error_handling(self):
        """Demonstrate error handling and edge cases."""
        print("\n" + "=" * 60)
        print("DEMO 4: Error Handling and Edge Cases")
        print("=" * 60)
        
        config = ConnectionConfig(
            transport=TransportType.STDIO,
            command=["python", "mcp_server.py"],
            cwd="."
        )
        
        async with mcp_client_session(config) as client:
            print("Testing error scenarios:")
            
            # Test invalid tool name
            print("\n1. Invalid tool name:")
            try:
                await client.call_tool("nonexistent_tool", {})
                print("   ✗ Should have failed!")
            except Exception as e:
                print(f"   ✓ Correctly failed: {e}")
            
            # Test invalid tool arguments
            print("\n2. Invalid tool arguments:")
            try:
                await client.call_tool("query_timeseries", {
                    "metric": "",  # Invalid empty metric
                    "start_time": "invalid-date"  # Invalid date format
                })
                print("   ✗ Should have failed!")
            except Exception as e:
                print(f"   ✓ Correctly failed: {e}")
            
            # Test invalid resource URI
            print("\n3. Invalid resource URI:")
            try:
                await client.read_resource("invalid://resource/uri")
                print("   ✗ Should have failed!")
            except Exception as e:
                print(f"   ✓ Correctly failed: {e}")
            
            # Test missing required parameters
            print("\n4. Missing required parameters:")
            try:
                await client.call_tool("query_timeseries", {})  # Missing metric
                print("   ✗ Should have failed!")
            except Exception as e:
                print(f"   ✓ Correctly failed: {e}")
    
    async def demo_advanced_features(self):
        """Demonstrate advanced client features."""
        print("\n" + "=" * 60)
        print("DEMO 5: Advanced Features")
        print("=" * 60)
        
        config = ConnectionConfig(
            transport=TransportType.STDIO,
            command=["python", "mcp_server.py"],
            cwd=".",
            timeout=30.0,
            max_retries=3,
            retry_delay=1.0
        )
        
        # Test context manager usage
        print("1. Context manager usage:")
        async with mcp_client_session(config) as client:
            print(f"   ✓ Client connected: {client.connected}")
            print(f"   ✓ Tools available: {len(client.tools)}")
            print(f"   ✓ Resources available: {len(client.resources)}")
        print("   ✓ Client automatically disconnected")
        
        # Test multiple concurrent operations
        print("\n2. Concurrent operations:")
        async with mcp_client_session(config) as client:
            # Execute multiple tools concurrently
            tasks = [
                client.call_tool("get_metrics", {}),
                client.call_tool("query_timeseries", {"metric": "cpu_usage", "limit": 3}),
                client.call_tool("aggregate_data", {"metric": "memory_usage", "window": "1H"}),
            ]
            
            start_time = time.time()
            results = await asyncio.gather(*tasks, return_exceptions=True)
            elapsed = time.time() - start_time
            
            print(f"   ✓ Executed {len(tasks)} operations in {elapsed:.2f}s")
            success_count = sum(1 for r in results if not isinstance(r, Exception))
            print(f"   ✓ Successful operations: {success_count}/{len(tasks)}")
        
        # Test property access
        print("\n3. Client introspection:")
        client = MCPClient(config)
        await client.connect()
        try:
            print(f"   ✓ Connected: {client.connected}")
            print(f"   ✓ Transport type: {client.config.transport}")
            print(f"   ✓ Available tools: {list(client.tools.keys())}")
            print(f"   ✓ Available resources: {len(client.resources)}")
            print(f"   ✓ Server info available: {client.server_info is not None}")
        finally:
            await client.disconnect()
    
    async def demo_performance_test(self):
        """Demonstrate client performance with multiple operations."""
        print("\n" + "=" * 60)
        print("DEMO 6: Performance Testing")
        print("=" * 60)
        
        config = ConnectionConfig(
            transport=TransportType.STDIO,
            command=["python", "mcp_server.py"],
            cwd="."
        )
        
        async with mcp_client_session(config) as client:
            # Warm up
            await client.call_tool("get_metrics", {})
            
            # Performance test: rapid tool calls
            print("Testing rapid tool execution:")
            start_time = time.time()
            
            tasks = []
            for i in range(10):
                task = client.call_tool("query_timeseries", {
                    "metric": "cpu_usage", 
                    "limit": 2,
                    "frequency": "1H"
                })
                tasks.append(task)
            
            results = await asyncio.gather(*tasks, return_exceptions=True)
            elapsed = time.time() - start_time
            
            success_count = sum(1 for r in results if not isinstance(r, Exception))
            error_count = len(results) - success_count
            
            print(f"   ✓ Executed {len(tasks)} tool calls in {elapsed:.2f}s")
            print(f"   ✓ Average time per call: {elapsed/len(tasks):.3f}s")
            print(f"   ✓ Success rate: {success_count}/{len(tasks)} ({100*success_count/len(tasks):.1f}%)")
            if error_count > 0:
                print(f"   ! Errors encountered: {error_count}")
                for i, result in enumerate(results):
                    if isinstance(result, Exception):
                        print(f"     Task {i}: {result}")

    async def demo_connection_resilience(self):
        """Demonstrate connection resilience and cleanup."""
        print("\n" + "=" * 60)
        print("DEMO 7: Connection Resilience")
        print("=" * 60)
        
        # Test invalid command (should fail gracefully)
        print("1. Testing invalid server command:")
        config = ConnectionConfig(
            transport=TransportType.STDIO,
            command=["python", "nonexistent_server.py"],  # Invalid command
            cwd=".",
            timeout=5.0
        )
        
        try:
            async with mcp_client_session(config) as client:
                print("   ✗ Should not have connected!")
        except Exception as e:
            print(f"   ✓ Correctly failed to connect: {type(e).__name__}")
        
        # Test timeout handling
        print("\n2. Testing timeout handling:")
        config = ConnectionConfig(
            transport=TransportType.STDIO,
            command=["python", "mcp_server.py"],
            cwd=".",
            timeout=0.001  # Very short timeout
        )
        
        try:
            client = MCPClient(config)
            await client.connect()
            # This should timeout due to very short timeout
            await client.call_tool("get_metrics", {})
            await client.disconnect()
            print("   ? Operation completed (timeout not triggered)")
        except Exception as e:
            print(f"   ✓ Timeout handling works: {type(e).__name__}")
        
        print("\n3. Testing proper cleanup:")
        config = ConnectionConfig(
            transport=TransportType.STDIO,
            command=["python", "mcp_server.py"],
            cwd="."
        )
        
        client = MCPClient(config)
        await client.connect()
        print(f"   ✓ Client connected: {client.connected}")
        
        await client.disconnect()
        print(f"   ✓ Client disconnected: {not client.connected}")
        print(f"   ✓ Resources cleaned up: {client._stdio_process is None}")

    async def run_all_demos(self):
        """Run all demonstration scenarios."""
        print("MCP CLIENT COMPREHENSIVE DEMONSTRATION")
        print("=====================================")
        print(f"Start time: {datetime.now().isoformat()}")
        
        demos = [
            ("Basic Connection", self.demo_basic_connection),
            ("Tool Discovery & Execution", self.demo_tool_discovery_and_execution),
            ("Resource Access", self.demo_resource_access),
            ("Error Handling", self.demo_error_handling),
            ("Advanced Features", self.demo_advanced_features),
            ("Performance Testing", self.demo_performance_test),
            ("Connection Resilience", self.demo_connection_resilience)
        ]
        
        results = []
        for name, demo_func in demos:
            print(f"\nRunning: {name}")
            start = time.time()
            try:
                await demo_func()
                elapsed = time.time() - start
                results.append((name, "SUCCESS", elapsed))
                print(f"✓ {name} completed in {elapsed:.2f}s")
            except Exception as e:
                elapsed = time.time() - start
                results.append((name, f"ERROR: {e}", elapsed))
                print(f"✗ {name} failed after {elapsed:.2f}s: {e}")
        
        # Summary
        print("\n" + "=" * 60)
        print("DEMONSTRATION SUMMARY")
        print("=" * 60)
        for name, status, elapsed in results:
            print(f"{name:.<40} {status} ({elapsed:.2f}s)")
        
        success_count = sum(1 for _, status, _ in results if status == "SUCCESS")
        print(f"\nOverall: {success_count}/{len(results)} demos successful")
        print(f"End time: {datetime.now().isoformat()}")


async def main():
    """Main demo runner with command line options."""
    import argparse
    
    # Setup logging
    logging.basicConfig(
        level=logging.WARNING,  # Reduce noise, but show errors
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )
    
    parser = argparse.ArgumentParser(description="MCP Client Demonstration")
    parser.add_argument("--demo", type=int, choices=range(1, 8), 
                      help="Run specific demo (1-7), or all if not specified")
    parser.add_argument("--verbose", action="store_true", 
                      help="Enable verbose logging")
    parser.add_argument("--quick", action="store_true",
                      help="Run a quick subset of demos")
    
    args = parser.parse_args()
    
    if args.verbose:
        logging.getLogger().setLevel(logging.INFO)
        logging.getLogger("mcp_client").setLevel(logging.DEBUG)
        logging.getLogger("mcp_demo").setLevel(logging.DEBUG)
    
    demo = MCPClientDemo()
    
    if args.demo:
        # Run specific demo
        demo_map = {
            1: demo.demo_basic_connection,
            2: demo.demo_tool_discovery_and_execution,
            3: demo.demo_resource_access,
            4: demo.demo_error_handling,
            5: demo.demo_advanced_features,
            6: demo.demo_performance_test,
            7: demo.demo_connection_resilience
        }
        await demo_map[args.demo]()
    elif args.quick:
        # Run essential demos only
        print("QUICK MCP CLIENT DEMONSTRATION")
        print("=============================")
        await demo.demo_basic_connection()
        await demo.demo_tool_discovery_and_execution()
        await demo.demo_resource_access()
        print("\n✓ Quick demo completed")
    else:
        # Run all demos
        await demo.run_all_demos()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n\nDemo interrupted by user")
        sys.exit(0)
    except Exception as e:
        print(f"\n\nDemo failed with error: {e}")
        sys.exit(1)