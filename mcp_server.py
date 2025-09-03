#!/usr/bin/env python3
"""
MCP Server for Time Series Data - Phase 2

This module implements a Model Context Protocol (MCP) server that provides
advanced time-series data access and analytics capabilities to AI applications.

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

All features maintain backward compatibility with existing FastAPI data patterns.
"""

import asyncio
import sys
from datetime import datetime, timedelta
from typing import Optional, List, Any, Dict
import pandas as pd
import numpy as np
from pydantic import BaseModel
from dateutil import parser
from sklearn.linear_model import LinearRegression
from scipy import stats
import logging

# Set up logger for this module
logger = logging.getLogger("ts_api.mcp_server")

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
    logger.info(f"MCP tool call received", extra={
        "tool_name": name,
        "arguments": arguments
    })
    
    try:
        if name == "query_timeseries":
            return await handle_query_timeseries(arguments)
        elif name == "get_metrics":
            return await handle_get_metrics(arguments)
        elif name == "aggregate_data":
            return await handle_aggregate_data(arguments)
        elif name == "detect_anomalies":
            return await handle_detect_anomalies(arguments)
        elif name == "forecast_trend":
            return await handle_forecast_trend(arguments)
        else:
            logger.error(f"Unknown tool requested", extra={"tool_name": name})
            raise ValueError(f"Unknown tool: {name}")
    except Exception as e:
        logger.error(f"Error executing MCP tool", extra={
            "tool_name": name,
            "error": str(e),
            "arguments": arguments
        })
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


async def handle_aggregate_data(arguments: Dict[str, Any]) -> List[types.TextContent]:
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


async def handle_detect_anomalies(arguments: Dict[str, Any]) -> List[types.TextContent]:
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


async def handle_forecast_trend(arguments: Dict[str, Any]) -> List[types.TextContent]:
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
    
    import json
    return json.dumps(resource_data, indent=2)


async def run_server():
    """
    Run the MCP server with STDIO transport.
    
    This function sets up the server to communicate via standard input/output,
    which is the primary transport mechanism for local MCP servers.
    """
    logger.info("Starting MCP server with STDIO transport")
    
    try:
        async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
            logger.info("MCP server initialized successfully")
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
    except Exception as e:
        logger.error(f"MCP server error: {e}")
        raise


if __name__ == "__main__":
    """
    Main entry point for the MCP server.
    
    When run directly, this starts the server in STDIO mode for local communication.
    """
    asyncio.run(run_server())