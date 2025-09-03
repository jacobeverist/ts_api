import requests
import json
from datetime import datetime, timedelta

API_BASE_URL = "http://localhost:8000"

def test_api_endpoints():
    print("Testing Time Series API endpoints...\n")
    
    # Test root endpoint
    print("1. Testing root endpoint...")
    try:
        response = requests.get(f"{API_BASE_URL}/")
        print(f"Status: {response.status_code}")
        print(f"Response: {response.json()}\n")
    except requests.exceptions.ConnectionError:
        print("Error: API is not running. Start the server with 'python main.py' first.\n")
        return
    
    # Test metrics endpoint
    print("2. Testing /metrics endpoint...")
    response = requests.get(f"{API_BASE_URL}/metrics")
    print(f"Status: {response.status_code}")
    print(f"Response: {json.dumps(response.json(), indent=2)}\n")
    
    # Test timeseries endpoint
    print("3. Testing /timeseries endpoint with CPU usage...")
    start_time = (datetime.now() - timedelta(hours=6)).isoformat()
    end_time = datetime.now().isoformat()
    
    params = {
        "metric": "cpu_usage",
        "start_time": start_time,
        "end_time": end_time,
        "limit": 5
    }
    
    response = requests.get(f"{API_BASE_URL}/timeseries", params=params)
    print(f"Status: {response.status_code}")
    data = response.json()
    print(f"Count: {data['count']}")
    print(f"Sample data points:")
    for point in data['data'][:3]:
        print(f"  {point['timestamp']}: {point['value']:.2f}")
    print()
    
    # Test aggregation endpoint
    print("4. Testing /timeseries/aggregate endpoint...")
    params = {
        "metric": "temperature",
        "start_time": start_time,
        "end_time": end_time,
        "aggregation": "mean",
        "window": "2H"
    }
    
    response = requests.get(f"{API_BASE_URL}/timeseries/aggregate", params=params)
    print(f"Status: {response.status_code}")
    data = response.json()
    print(f"Count: {data['count']}")
    print(f"Aggregation: {data['aggregation']}")
    print(f"Sample aggregated data points:")
    for point in data['data'][:3]:
        print(f"  {point['timestamp']}: {point['value']:.2f}")
    print()
    
    print("All tests completed!")

if __name__ == "__main__":
    test_api_endpoints()