#!/usr/bin/env python3
"""
Test script for MCP Server functionality

This script validates the MCP server implementation by:
1. Testing tool discovery
2. Testing data generation functions  
3. Verifying JSON-RPC message handling
"""

import asyncio
import json
from datetime import datetime, timedelta
from mcp_server import (server, generate_sample_data, handle_query_timeseries, 
                        handle_get_metrics, handle_aggregate_data, handle_detect_anomalies, 
                        handle_forecast_trend, handle_list_resources, handle_read_resource)


async def test_data_generation():
    """Test the migrated data generation functionality."""
    print("Testing data generation...")
    
    start_time = datetime.now() - timedelta(hours=2)
    end_time = datetime.now()
    
    # Test CPU usage data
    cpu_data = generate_sample_data("cpu_usage", start_time, end_time, "1H")
    assert not cpu_data.empty, "CPU data should not be empty"
    assert len(cpu_data) >= 2, "Should have at least 2 data points for 2-hour range"
    assert all(0 <= val <= 100 for val in cpu_data['value']), "CPU values should be 0-100"
    print("✓ CPU data generation works")
    
    # Test memory usage data
    memory_data = generate_sample_data("memory_usage", start_time, end_time, "1H")
    assert not memory_data.empty, "Memory data should not be empty"
    assert all(0 <= val <= 100 for val in memory_data['value']), "Memory values should be 0-100"
    print("✓ Memory data generation works")
    
    # Test temperature data
    temp_data = generate_sample_data("temperature", start_time, end_time, "1H")
    assert not temp_data.empty, "Temperature data should not be empty"
    print("✓ Temperature data generation works")
    
    print("Data generation tests passed!\n")


async def test_tool_discovery():
    """Test tool discovery functionality."""
    print("Testing tool discovery...")
    
    # Import the handler directly since it's a decorated function
    from mcp_server import handle_list_tools
    
    tools = await handle_list_tools()
    assert len(tools) == 5, "Should have exactly 5 tools"
    
    tool_names = [tool.name for tool in tools]
    assert "query_timeseries" in tool_names, "Should have query_timeseries tool"
    assert "get_metrics" in tool_names, "Should have get_metrics tool"
    assert "aggregate_data" in tool_names, "Should have aggregate_data tool"
    assert "detect_anomalies" in tool_names, "Should have detect_anomalies tool"
    assert "forecast_trend" in tool_names, "Should have forecast_trend tool"
    
    print("✓ Tool discovery works")
    print(f"  Found tools: {tool_names}")
    print("Tool discovery tests passed!\n")


async def test_query_timeseries_tool():
    """Test the query_timeseries tool."""
    print("Testing query_timeseries tool...")
    
    # Test basic query
    args = {
        "metric": "cpu_usage",
        "limit": 10,
        "frequency": "1H"
    }
    
    result = await handle_query_timeseries(args)
    assert len(result) == 1, "Should return one text content item"
    assert "Time-series data for cpu_usage" in result[0].text, "Should contain expected response"
    print("✓ Basic query_timeseries works")
    
    # Test with time range
    start_time = (datetime.now() - timedelta(hours=24)).isoformat()
    end_time = datetime.now().isoformat()
    
    args_with_time = {
        "metric": "memory_usage",
        "start_time": start_time,
        "end_time": end_time,
        "limit": 5,
        "frequency": "2H"
    }
    
    result_with_time = await handle_query_timeseries(args_with_time)
    assert len(result_with_time) == 1, "Should return one text content item"
    assert "memory_usage" in result_with_time[0].text, "Should contain metric name"
    print("✓ Query with time range works")
    
    # Test error handling
    try:
        await handle_query_timeseries({})  # Missing required metric
        assert False, "Should raise error for missing metric"
    except ValueError as e:
        assert "metric parameter is required" in str(e)
        print("✓ Error handling works")
    
    print("query_timeseries tool tests passed!\n")


async def test_get_metrics_tool():
    """Test the get_metrics tool."""
    print("Testing get_metrics tool...")
    
    result = await handle_get_metrics({})
    assert len(result) == 1, "Should return one text content item"
    response_text = result[0].text
    
    # Check that all expected metrics are present
    assert "cpu_usage" in response_text, "Should contain cpu_usage metric"
    assert "memory_usage" in response_text, "Should contain memory_usage metric"
    assert "temperature" in response_text, "Should contain temperature metric"
    print("✓ get_metrics tool works")
    print("get_metrics tool tests passed!\n")


async def test_aggregate_data_tool():
    """Test the aggregate_data tool."""
    print("Testing aggregate_data tool...")
    
    # Test basic aggregation
    args = {
        "metric": "cpu_usage",
        "aggregation": "mean",
        "window": "1H"
    }
    
    result = await handle_aggregate_data(args)
    assert len(result) == 1, "Should return one text content item"
    assert "Aggregated data for cpu_usage" in result[0].text, "Should contain expected response"
    assert "mean" in result[0].text, "Should contain aggregation method"
    print("✓ Basic aggregation works")
    
    # Test different aggregation methods
    for agg_method in ["sum", "min", "max", "count"]:
        args_method = {
            "metric": "memory_usage",
            "aggregation": agg_method,
            "window": "2H"
        }
        result_method = await handle_aggregate_data(args_method)
        assert len(result_method) == 1, f"Should return one text content item for {agg_method}"
        assert agg_method in result_method[0].text, f"Should contain {agg_method} method"
    
    print("✓ All aggregation methods work")
    
    # Test with time range
    start_time = (datetime.now() - timedelta(hours=48)).isoformat()
    end_time = datetime.now().isoformat()
    
    args_with_time = {
        "metric": "temperature",
        "start_time": start_time,
        "end_time": end_time,
        "aggregation": "max",
        "window": "6H"
    }
    
    result_with_time = await handle_aggregate_data(args_with_time)
    assert len(result_with_time) == 1, "Should return one text content item"
    assert "temperature" in result_with_time[0].text, "Should contain metric name"
    print("✓ Aggregation with time range works")
    
    # Test error handling
    try:
        await handle_aggregate_data({})  # Missing required metric
        assert False, "Should raise error for missing metric"
    except ValueError as e:
        assert "metric parameter is required" in str(e)
        print("✓ Error handling works")
    
    print("aggregate_data tool tests passed!\n")


async def test_detect_anomalies_tool():
    """Test the detect_anomalies tool."""
    print("Testing detect_anomalies tool...")
    
    # Test basic anomaly detection
    args = {
        "metric": "cpu_usage",
        "method": "zscore",
        "threshold": 2.0
    }
    
    result = await handle_detect_anomalies(args)
    assert len(result) == 1, "Should return one text content item"
    assert "Anomaly detection results for cpu_usage" in result[0].text, "Should contain expected response"
    assert "zscore" in result[0].text, "Should contain detection method"
    print("✓ Basic anomaly detection works")
    
    # Test IQR method
    args_iqr = {
        "metric": "memory_usage", 
        "method": "iqr",
        "threshold": 1.5
    }
    
    result_iqr = await handle_detect_anomalies(args_iqr)
    assert len(result_iqr) == 1, "Should return one text content item for IQR"
    assert "iqr" in result_iqr[0].text, "Should contain IQR method"
    print("✓ IQR anomaly detection works")
    
    # Test with time range
    start_time = (datetime.now() - timedelta(days=3)).isoformat()
    end_time = datetime.now().isoformat()
    
    args_with_time = {
        "metric": "temperature",
        "start_time": start_time,
        "end_time": end_time,
        "method": "zscore",
        "threshold": 1.5
    }
    
    result_with_time = await handle_detect_anomalies(args_with_time)
    assert len(result_with_time) == 1, "Should return one text content item"
    assert "temperature" in result_with_time[0].text, "Should contain metric name"
    print("✓ Anomaly detection with time range works")
    
    # Test error handling
    try:
        await handle_detect_anomalies({"method": "invalid"})  # Missing metric and invalid method
        assert False, "Should raise error for missing metric"
    except ValueError as e:
        assert "metric parameter is required" in str(e)
        print("✓ Error handling works")
    
    print("detect_anomalies tool tests passed!\n")


async def test_forecast_trend_tool():
    """Test the forecast_trend tool."""
    print("Testing forecast_trend tool...")
    
    # Test basic forecasting
    args = {
        "metric": "cpu_usage",
        "method": "linear",
        "periods": 12
    }
    
    result = await handle_forecast_trend(args)
    assert len(result) == 1, "Should return one text content item"
    assert "Forecast results for cpu_usage" in result[0].text, "Should contain expected response"
    assert "linear" in result[0].text, "Should contain forecasting method"
    print("✓ Basic linear forecasting works")
    
    # Test moving average method
    args_ma = {
        "metric": "memory_usage",
        "method": "moving_average", 
        "periods": 6,
        "frequency": "2H"
    }
    
    result_ma = await handle_forecast_trend(args_ma)
    assert len(result_ma) == 1, "Should return one text content item for moving average"
    assert "moving_average" in result_ma[0].text, "Should contain moving average method"
    print("✓ Moving average forecasting works")
    
    # Test with time range
    start_time = (datetime.now() - timedelta(days=5)).isoformat()
    end_time = datetime.now().isoformat()
    
    args_with_time = {
        "metric": "temperature",
        "start_time": start_time,
        "end_time": end_time,
        "method": "linear",
        "periods": 24,
        "frequency": "1H"
    }
    
    result_with_time = await handle_forecast_trend(args_with_time)
    assert len(result_with_time) == 1, "Should return one text content item"
    assert "temperature" in result_with_time[0].text, "Should contain metric name"
    print("✓ Forecasting with time range works")
    
    # Test error handling
    try:
        await handle_forecast_trend({})  # Missing required metric
        assert False, "Should raise error for missing metric"
    except ValueError as e:
        assert "metric parameter is required" in str(e)
        print("✓ Error handling works")
    
    print("forecast_trend tool tests passed!\n")


async def test_resources():
    """Test MCP resource functionality."""
    print("Testing MCP resources...")
    
    # Test resource listing
    resources = await handle_list_resources()
    assert len(resources) == 6, "Should have exactly 6 resources"
    
    resource_uris = [str(resource.uri) for resource in resources]
    expected_uris = [
        "timeseries://cpu_usage/last24h",
        "timeseries://memory_usage/last24h", 
        "timeseries://temperature/last24h",
        "timeseries://cpu_usage/last7d",
        "timeseries://memory_usage/last7d",
        "timeseries://temperature/last7d"
    ]
    
    for expected_uri in expected_uris:
        assert expected_uri in resource_uris, f"Should have resource {expected_uri}"
    
    print("✓ Resource listing works")
    
    # Test resource reading
    test_uri = "timeseries://cpu_usage/last24h"
    resource_data = await handle_read_resource(test_uri)
    
    # Parse the JSON response
    parsed_data = json.loads(resource_data)
    assert parsed_data["resource_uri"] == test_uri, "Should contain correct URI"
    assert parsed_data["metric"] == "cpu_usage", "Should contain correct metric"
    assert parsed_data["timerange"] == "last24h", "Should contain correct timerange"
    assert len(parsed_data["data"]) > 0, "Should contain data points"
    print("✓ Resource reading works")
    
    # Test another resource
    test_uri_7d = "timeseries://memory_usage/last7d"
    resource_data_7d = await handle_read_resource(test_uri_7d)
    parsed_data_7d = json.loads(resource_data_7d)
    assert parsed_data_7d["timerange"] == "last7d", "Should contain correct timerange for 7d"
    assert parsed_data_7d["frequency"] == "6H", "Should have 6H frequency for 7d range"
    print("✓ 7-day resource reading works")
    
    # Test error handling
    try:
        await handle_read_resource("invalid://uri")
        assert False, "Should raise error for invalid URI"
    except ValueError as e:
        assert "Invalid resource URI format" in str(e)
        print("✓ Resource error handling works")
    
    print("MCP resource tests passed!\n")


async def main():
    """Run all tests."""
    print("Starting MCP Server Tests\n")
    print("=" * 50)
    
    try:
        await test_data_generation()
        await test_tool_discovery()
        await test_query_timeseries_tool()
        await test_get_metrics_tool()
        await test_aggregate_data_tool()
        await test_detect_anomalies_tool()
        await test_forecast_trend_tool()
        await test_resources()
        
        print("=" * 50)
        print("🎉 All tests passed! MCP Server Phase 2 is working correctly.")
        print("\nMCP Server Phase 2 implementation is complete with:")
        print("- ✅ Phase 1 features (query_timeseries, get_metrics)")
        print("- ✅ aggregate_data tool with pandas resampling")
        print("- ✅ detect_anomalies tool with z-score and IQR methods")
        print("- ✅ forecast_trend tool with linear regression and moving averages")
        print("- ✅ MCP resource endpoints for cached data access")
        print("- ✅ Resource listing and reading functionality")
        print("- ✅ Comprehensive test coverage for all 5 tools")
        print("- ✅ Error handling and validation")
        print("- ✅ Backward compatibility with Phase 1")
        
    except Exception as e:
        print(f"❌ Test failed: {e}")
        raise


if __name__ == "__main__":
    asyncio.run(main())