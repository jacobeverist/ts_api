from fastapi import FastAPI, HTTPException, Query
from typing import Optional, List
from datetime import datetime, timedelta
import pandas as pd
import numpy as np
from pydantic import BaseModel
from dateutil import parser
import logging

# Set up logger for this module
logger = logging.getLogger("ts_api.main")

"""
This code defines a FastAPI application that exposes REST endpoints for querying and aggregating time-series data. The main features are:

- **Data Models**: Uses Pydantic models (`TimeSeriesPoint`, `TimeSeriesResponse`) to structure time-series data responses.
- **Sample Data Generation**: The `generate_sample_data` function creates synthetic data for metrics like CPU usage, memory usage, and temperature, using pandas and numpy.
- **Endpoints**:
  - `/`: Returns a welcome message.
  - `/timeseries`: Returns time-series data for a specified metric, time range, frequency, and limit. Parses ISO 8601 time strings and validates input.
  - `/metrics`: Lists available metrics and their descriptions.
  - `/timeseries/aggregate`: Returns aggregated time-series data (mean, sum, min, max, count) over a specified window using pandas resampling.
- **Error Handling**: Uses FastAPI's `HTTPException` for input validation and error reporting.
- **Main Entry Point**: Runs the app with Uvicorn if executed directly.

The code is modular, uses vectorized pandas operations for efficiency, and follows PEP8 style.
"""

app = FastAPI(
        title="Time Series API",
        description="REST API for querying time-series data",
        version="1.0.0"
)

class TimeSeriesPoint(BaseModel):
    """
    Represents a single time-series data point.
    """
    timestamp: datetime
    value: float
    metric: str

class TimeSeriesResponse(BaseModel):
    """
    Response model for time-series queries.
    """
    data: List[TimeSeriesPoint]
    count: int
    start_time: Optional[datetime]
    end_time: Optional[datetime]

def generate_sample_data(metric: str, start_time: datetime, end_time: datetime, frequency: str = "1H") -> pd.DataFrame:
    """
    Generate synthetic time-series data for a given metric and time range.

    Args:
        metric (str): Name of the metric (e.g., 'cpu_usage').
        start_time (datetime): Start of the time range.
        end_time (datetime): End of the time range.
        frequency (str): Pandas frequency string (e.g., '1H', '15T').

    Returns:
        pd.DataFrame: DataFrame with columns ['timestamp', 'value', 'metric'].
    """
    logger.debug(f"Generating sample data", extra={
        "metric": metric,
        "start_time": start_time.isoformat(),
        "end_time": end_time.isoformat(),
        "frequency": frequency
    })
    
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

@app.get("/")
def root():
    """
    Root endpoint. Returns a welcome message.
    """
    logger.info("Root endpoint accessed")
    return {"message": "Time Series API - Use /docs for API documentation"}

@app.get("/timeseries", response_model=TimeSeriesResponse)
def get_timeseries(
        metric: str = Query(..., description="Metric name to query"),
        start_time: Optional[str] = Query(None, description="Start time (ISO format)"),
        end_time: Optional[str] = Query(None, description="End time (ISO format)"),
        limit: Optional[int] = Query(100, description="Maximum number of points to return"),
        frequency: Optional[str] = Query("1H", description="Data frequency (e.g., 1H, 30T, 1D)")
):
    """
    Retrieve time-series data for a given metric and time range.

    Query Parameters:
        metric (str): Name of the metric.
        start_time (str, optional): Start time in ISO 8601 format.
        end_time (str, optional): End time in ISO 8601 format.
        limit (int, optional): Maximum number of points to return.
        frequency (str, optional): Data frequency.

    Returns:
        TimeSeriesResponse: Time-series data and metadata.
    """
    logger.info("Timeseries query received", extra={
        "metric": metric,
        "start_time": start_time,
        "end_time": end_time,
        "limit": limit,
        "frequency": frequency
    })
    
    try:
        if start_time:
            start_dt = parser.parse(start_time)
        else:
            start_dt = datetime.now() - timedelta(days=1)

        if end_time:
            end_dt = parser.parse(end_time)
        else:
            end_dt = datetime.now()

        if start_dt >= end_dt:
            logger.warning("Invalid time range", extra={
                "start_time": start_dt.isoformat(),
                "end_time": end_dt.isoformat()
            })
            raise HTTPException(status_code=400, detail="Start time must be before end time")

        df = generate_sample_data(metric, start_dt, end_dt, frequency)

        if limit and len(df) > limit:
            df = df.tail(limit)

        data_points = [
                TimeSeriesPoint(
                        timestamp=row['timestamp'],
                        value=row['value'],
                        metric=row['metric']
                )
                for _, row in df.iterrows()
        ]

        response = TimeSeriesResponse(
                data=data_points,
                count=len(data_points),
                start_time=df['timestamp'].min() if not df.empty else None,
                end_time=df['timestamp'].max() if not df.empty else None
        )
        
        logger.info("Timeseries query completed successfully", extra={
            "metric": metric,
            "data_points_returned": len(data_points)
        })
        
        return response

    except ValueError as e:
        logger.error("Invalid time format in timeseries query", extra={
            "error": str(e),
            "metric": metric,
            "start_time": start_time,
            "end_time": end_time
        })
        raise HTTPException(status_code=400, detail=f"Invalid time format: {str(e)}")
    except Exception as e:
        logger.error("Internal server error in timeseries query", extra={
            "error": str(e),
            "metric": metric
        })
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")

@app.get("/metrics")
def get_available_metrics():
    """
    List available metrics and their descriptions.

    Returns:
        dict: List of supported metrics.
    """
    logger.info("Metrics endpoint accessed")
    metrics = {
            "metrics": [
                    {"name": "cpu_usage", "description": "CPU usage percentage (0-100)"},
                    {"name": "memory_usage", "description": "Memory usage percentage (0-100)"},
                    {"name": "temperature", "description": "Temperature in Celsius"},
            ]
    }
    logger.debug(f"Returned {len(metrics['metrics'])} available metrics")
    return metrics

@app.get("/timeseries/aggregate")
def get_aggregated_timeseries(
        metric: str = Query(..., description="Metric name to query"),
        start_time: Optional[str] = Query(None, description="Start time (ISO format)"),
        end_time: Optional[str] = Query(None, description="End time (ISO format)"),
        aggregation: str = Query("mean", description="Aggregation method: mean, sum, min, max, count"),
        window: str = Query("1H", description="Aggregation window (e.g., 1H, 1D)")
):
    """
    Retrieve aggregated time-series data for a given metric and time range.

    Query Parameters:
        metric (str): Name of the metric.
        start_time (str, optional): Start time in ISO 8601 format.
        end_time (str, optional): End time in ISO 8601 format.
        aggregation (str): Aggregation method.
        window (str): Aggregation window.

    Returns:
        dict: Aggregated time-series data and metadata.
    """
    logger.info("Aggregation query received", extra={
        "metric": metric,
        "start_time": start_time,
        "end_time": end_time,
        "aggregation": aggregation,
        "window": window
    })
    
    try:
        if start_time:
            start_dt = parser.parse(start_time)
        else:
            start_dt = datetime.now() - timedelta(days=1)

        if end_time:
            end_dt = parser.parse(end_time)
        else:
            end_dt = datetime.now()

        if start_dt >= end_dt:
            logger.warning("Invalid time range in aggregation query", extra={
                "start_time": start_dt.isoformat(),
                "end_time": end_dt.isoformat()
            })
            raise HTTPException(status_code=400, detail="Start time must be before end time")

        df = generate_sample_data(metric, start_dt, end_dt, "15T")
        df.set_index('timestamp', inplace=True)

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
            logger.warning("Invalid aggregation method", extra={
                "aggregation": aggregation,
                "metric": metric
            })
            raise HTTPException(status_code=400, detail="Invalid aggregation method")

        result = []
        for timestamp, value in aggregated.items():
            if not pd.isna(value):
                result.append({
                        "timestamp": timestamp,
                        "value": float(value),
                        "metric": metric,
                        "aggregation": aggregation,
                        "window": window
                })

        response = {
                "data": result,
                "count": len(result),
                "aggregation": aggregation,
                "window": window
        }
        
        logger.info("Aggregation query completed successfully", extra={
            "metric": metric,
            "aggregation": aggregation,
            "window": window,
            "data_points_returned": len(result)
        })
        
        return response

    except ValueError as e:
        logger.error("Invalid parameter in aggregation query", extra={
            "error": str(e),
            "metric": metric,
            "aggregation": aggregation,
            "window": window
        })
        raise HTTPException(status_code=400, detail=f"Invalid parameter: {str(e)}")
    except Exception as e:
        logger.error("Internal server error in aggregation query", extra={
            "error": str(e),
            "metric": metric,
            "aggregation": aggregation
        })
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
    # Example usage of the Time Series API
    print("Starting Time Series API...")
    print("Visit http://localhost:8000/docs for API documentation")

