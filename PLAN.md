
# MCP Conversion Plan for Time-Series API

## Current State Analysis

The existing FastAPI application (main.py:240) provides:
- Three endpoints: /timeseries, /timeseries/aggregate, /metrics
- Synthetic data generation for CPU, memory, and temperature metrics
- Pydantic models for data validation
- Pandas-based time-series processing

## MCP Architecture Design

### 1. MCP Server Component

Purpose: Expose time-series data and analytics capabilities to AI models

Core Capabilities:
- Resources: Historical time-series data access
- Tools: Data querying, aggregation, and analysis functions
- Prompts: Templates for common analytics workflows

Structure:

```python
# mcp_server.py
class TimeSeriesServer:
    resources = [
        "timeseries/{metric}/{start}/{end}",  # Historical data
        "metrics/available",                   # Metric metadata
    ]

    tools = [
        "query_timeseries",      # Flexible data querying
        "aggregate_data",        # Statistical aggregations
        "detect_anomalies",      # Basic anomaly detection
        "forecast_trend",        # Simple trend analysis
      ]

    prompts = [
        "analyze_metrics",       # Guided metric analysis
        "compare_periods",       # Time period comparisons
        "generate_report",       # Automated reporting
      ]
```

### 2. MCP Client Component

Purpose: Interface for AI applications to consume time-series services

Features:
- JSON-RPC 2.0 communication over STDIO/HTTP
- Authentication and authorization handling
- Resource discovery and tool registration
- Response caching and optimization

## Data Transformation Strategy

From REST to MCP Format:

- REST Query: GET /timeseries?metric=cpu_usage&start_time=2025-01-01
- MCP Resource: timeseries/cpu_usage/2025-01-01/2025-01-02
- MCP Tool Call: query_timeseries(metric="cpu_usage", start="2025-01-01")

Message Format:

```json
{
  "jsonrpc": "2.0",
  "method": "tools/call",
  "params": {
    "name": "query_timeseries",
    "arguments": {
      "metric": "cpu_usage",
      "start_time": "2025-01-01T00:00:00Z",
      "end_time": "2025-01-02T00:00:00Z",
      "aggregation": "1H"
    }
  }
}
```

## Implementation Roadmap

### Phase 1: Core MCP Server (2-3 days)

1. Install MCP Python SDK: pip install mcp
2. Create mcp_server.py with basic JSON-RPC handling
3. Migrate data generation logic from main.py:48-80
4. Implement core tools: query_timeseries, get_metrics
5. Add STDIO transport support

### Phase 2: Advanced Tools (2-3 days)

1. Implement aggregate_data tool using pandas operations from main.py:166-235
2. Add detect_anomalies tool with statistical analysis
3. Create forecast_trend tool with basic time-series prediction
4. Implement resource endpoints for cached data access

### Phase 3: MCP Client (1-2 days)

1. Create mcp_client.py with JSON-RPC client logic
2. Add authentication and session management
3. Implement tool discovery and registration
4. Add HTTP+SSE transport support for remote servers

### Phase 4: Integration & Testing (1-2 days)

1. Create unified entry point supporting both MCP and legacy REST
2. Add comprehensive error handling and logging
3. Write integration tests for client-server communication
4. Update documentation and usage examples

### Phase 5: Security & Production (1-2 days)

1. Implement OAuth 2.1 authentication for HTTP transport
2. Add rate limiting and access controls
3. Security audit for prompt injection vulnerabilities
4. Performance optimization and caching strategies

## File Structure

```
ts_api/
├── main.py              # Legacy FastAPI (maintained for compatibility)
├── mcp_server.py        # MCP server implementation
├── mcp_client.py        # MCP client implementation  
├── mcp_tools.py         # Tool implementations
├── mcp_resources.py     # Resource handlers
├── requirements.txt     # Updated dependencies
└── tests/
├── test_mcp_server.py
└── test_mcp_client.py
```

## Key Dependencies

- mcp - Official MCP Python SDK
- pandas - Time-series data processing (existing)
- numpy - Numerical operations (existing)
- pydantic - Data validation (existing)
- uvicorn - ASGI server (existing)

## Migration Benefits

- Standardized Integration: AI applications can seamlessly access time-series data
- Enhanced Capabilities: Rich tool ecosystem for analytics beyond simple REST queries
- Security: Built-in authentication and consent flows
- Extensibility: Easy addition of new metrics, tools, and analytics capabilities
- Future-Proof: Compliance with emerging MCP industry standard

This plan maintains backward compatibility while adding modern MCP capabilities, enabling both traditional REST API usage and advanced AI-driven analytics
workflows.

