#!/usr/bin/env python3
"""
MCP Server for Time Series Data

This module implements a Model Context Protocol (MCP) server that provides
time-series data access and analytics capabilities to AI applications.

Key features:
- JSON-RPC 2.0 protocol support
- STDIO transport for local communication
- Time-series data generation and querying
- Compatible with existing FastAPI data patterns
"""

import asyncio
import sys
from datetime import datetime, timedelta
from typing import Optional, List, Any, Dict
import pandas as pd
import numpy as np
from pydantic import BaseModel
from dateutil import parser

from mcp.server import Server, NotificationOptions
from mcp.server.models import InitializationOptions
import mcp.server.stdio
import mcp.types as types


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


# Create MCP server instance
server = Server("timeseries-server")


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
    try:
        if name == "query_timeseries":
            return await handle_query_timeseries(arguments)
        elif name == "get_metrics":
            return await handle_get_metrics(arguments)
        else:
            raise ValueError(f"Unknown tool: {name}")
    except Exception as e:
        return [types.TextContent(
            type="text",
            text=f"Error executing tool '{name}': {str(e)}"
        )]


async def handle_query_timeseries(arguments: Dict[str, Any]) -> List[types.TextContent]:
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
        "frequency": frequency
    }
    
    return [types.TextContent(
        type="text",
        text=f"Time-series data for {metric}:\n\n{result}"
    )]


async def handle_get_metrics(arguments: Dict[str, Any]) -> List[types.TextContent]:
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


async def run_server():
    """
    Run the MCP server with STDIO transport.
    
    This function sets up the server to communicate via standard input/output,
    which is the primary transport mechanism for local MCP servers.
    """
    async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            InitializationOptions(
                server_name="timeseries-server",
                server_version="1.0.0",
                capabilities=server.get_capabilities(
                    notification_options=NotificationOptions(),
                    experimental_capabilities={},
                ),
            ),
        )


if __name__ == "__main__":
    """
    Main entry point for the MCP server.
    
    When run directly, this starts the server in STDIO mode for local communication.
    """
    asyncio.run(run_server())