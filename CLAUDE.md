# CLAUDE.md

## Additional Context

The @README.md file provides instructions as well as an overview of the project, including its purpose, architecture, and key components.

See @PLAN.md for current MCP project plan and milestones.  We are currently in Phase 5.

The response for Phase 1 is in @PHASE1_DOCUMENTATION.md .
The response for Phase 2 is in @PHASE2_DOCUMENTATION.md .
The ocumentation for Phase 3 is in @PHASE3_MCP_CLIENT_DOCUMENTATION.md .
The response for Phase 4 is in @PHASE4_DOCUMENTATION.md .
The response for Phase 5 is in @PHASE5_OAUTH_INTEGRATION.md , @PHASE5_TESTING.md , @PHASE5_DOCUMENTATION.md .


This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Common Commands

### Running the API
```bash
python main.py
```
The API runs on `http://localhost:8000` with interactive docs at `/docs`

### Testing
```bash
python test_api.py
```
Runs comprehensive endpoint tests (requires server to be running)

### Installing Dependencies
```bash
pip install -r requirements.txt
```

## Architecture

This is a FastAPI-based time-series REST API with the following structure:

### Core Components
- **`main.py`** - Single-file FastAPI application containing all endpoints and data generation logic
- **Data Models** - Pydantic models (`TimeSeriesPoint`, `TimeSeriesResponse`) for API request/response validation
- **Sample Data Generator** - `generate_sample_data()` function creates realistic time-series data for testing

### API Endpoints
- **GET `/timeseries`** - Primary endpoint for querying time-series data with time range, frequency, and limit parameters
- **GET `/timeseries/aggregate`** - Aggregation endpoint supporting mean, sum, min, max, count operations with configurable time windows
- **GET `/metrics`** - Returns available metrics metadata

### Data Generation Strategy
The API uses pandas and numpy to generate sample data:
- **CPU/Memory Usage**: Normal distribution with clipping to 0-100% range
- **Temperature**: Sinusoidal pattern with noise to simulate realistic temperature variations
- **Frequency Support**: Pandas frequency strings ("1H", "30T", "1D") for flexible time intervals

### Key Design Patterns
- All time parameters use ISO format strings parsed by `dateutil.parser`
- Pandas DataFrame operations for efficient time-series manipulation and aggregation
- FastAPI automatic validation and OpenAPI documentation generation
- Error handling with appropriate HTTP status codes and descriptive messages

### Extension Points
To integrate real data sources:
1. Replace `generate_sample_data()` with database queries or external API calls
2. Update `/metrics` endpoint to return actual available metrics
3. Consider adding authentication for production use