# Time Series REST API

A Python-based REST API built with FastAPI that queries and returns time-series data.

## Features

- Query time-series data by metric name and time range
- Support for different data frequencies (hourly, daily, etc.)
- Data aggregation with various methods (mean, sum, min, max, count)
- Automatic sample data generation for testing
- Interactive API documentation with Swagger UI

## Installation

1. Install dependencies:
```bash
pip install -r requirements.txt
```

## Running the API

```bash
python main.py
```

The API will be available at `http://localhost:8000`

## API Documentation

Once running, visit `http://localhost:8000/docs` for interactive API documentation.

## Endpoints

### GET /timeseries
Query time-series data for a specific metric.

Parameters:
- `metric` (required): Metric name (e.g., "cpu_usage", "memory_usage", "temperature")
- `start_time` (optional): Start time in ISO format
- `end_time` (optional): End time in ISO format  
- `limit` (optional): Maximum number of points to return (default: 100)
- `frequency` (optional): Data frequency like "1H", "30T", "1D" (default: "1H")

Example:
```bash
curl "http://localhost:8000/timeseries?metric=cpu_usage&start_time=2023-01-01T00:00:00&end_time=2023-01-02T00:00:00&limit=50"
```

### GET /timeseries/aggregate
Get aggregated time-series data.

Parameters:
- `metric` (required): Metric name
- `start_time` (optional): Start time in ISO format
- `end_time` (optional): End time in ISO format
- `aggregation` (optional): Aggregation method - "mean", "sum", "min", "max", "count" (default: "mean")
- `window` (optional): Aggregation window like "1H", "1D" (default: "1H")

### GET /metrics
Get list of available metrics.

## Sample Metrics

The API includes sample data generators for:
- `cpu_usage`: CPU usage percentage (0-100%)
- `memory_usage`: Memory usage percentage (0-100%) 
- `temperature`: Temperature readings in Celsius

## Development

To extend the API with real data sources:
1. Replace the `generate_sample_data()` function with your data retrieval logic
2. Add database connections or external API calls as needed
3. Update the metrics list in `/metrics` endpoint