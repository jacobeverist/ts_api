#!/usr/bin/env python3
"""
Test script for rate limiting integration in the unified Time Series API.
Tests both REST API and MCP server rate limiting functionality.
"""

import asyncio
import json
import time
import subprocess
from typing import Dict, Any
import httpx
import logging

# Set up logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class RateLimitTester:
    """Test suite for rate limiting functionality."""
    
    def __init__(self, rest_base_url: str = "http://localhost:8000"):
        self.rest_base_url = rest_base_url
        self.client = httpx.AsyncClient()
    
    async def test_rest_rate_limiting(self) -> Dict[str, Any]:
        """Test REST API rate limiting."""
        logger.info("Testing REST API rate limiting...")
        
        results = {
            "total_requests": 0,
            "successful_requests": 0,
            "rate_limited_requests": 0,
            "response_times": [],
            "rate_limit_headers": []
        }
        
        # Make rapid requests to trigger rate limiting
        for i in range(20):
            start_time = time.time()
            try:
                response = await self.client.get(f"{self.rest_base_url}/health")
                response_time = time.time() - start_time
                
                results["total_requests"] += 1
                results["response_times"].append(response_time)
                
                if response.status_code == 200:
                    results["successful_requests"] += 1
                elif response.status_code == 429:
                    results["rate_limited_requests"] += 1
                    logger.info(f"Rate limit hit on request {i+1}: {response.json()}")
                
                # Capture rate limit headers if present
                rate_limit_headers = {}
                if "X-RateLimit-Remaining" in response.headers:
                    rate_limit_headers["remaining"] = response.headers["X-RateLimit-Remaining"]
                if "X-RateLimit-Reset" in response.headers:
                    rate_limit_headers["reset"] = response.headers["X-RateLimit-Reset"]
                if "Retry-After" in response.headers:
                    rate_limit_headers["retry_after"] = response.headers["Retry-After"]
                
                if rate_limit_headers:
                    results["rate_limit_headers"].append(rate_limit_headers)
                
                # Small delay to prevent overwhelming the server
                await asyncio.sleep(0.1)
                
            except Exception as e:
                logger.error(f"Request {i+1} failed: {e}")
        
        return results
    
    async def test_health_endpoint_security_info(self) -> Dict[str, Any]:
        """Test health endpoint security information."""
        logger.info("Testing health endpoint security information...")
        
        try:
            response = await self.client.get(f"{self.rest_base_url}/health")
            if response.status_code == 200:
                health_data = response.json()
                return health_data.get("security", {})
            else:
                return {"error": f"Health endpoint returned status {response.status_code}"}
        except Exception as e:
            return {"error": f"Failed to get health info: {e}"}
    
    async def test_config_endpoint(self) -> Dict[str, Any]:
        """Test configuration endpoint (requires debug mode)."""
        logger.info("Testing configuration endpoint...")
        
        try:
            response = await self.client.get(f"{self.rest_base_url}/config")
            if response.status_code == 200:
                return response.json()
            else:
                return {"error": f"Config endpoint returned status {response.status_code}: {response.text}"}
        except Exception as e:
            return {"error": f"Failed to get config: {e}"}
    
    async def test_mcp_server_rate_limiting(self) -> Dict[str, Any]:
        """Test MCP server rate limiting via a simple client."""
        logger.info("Testing MCP server rate limiting...")
        
        # This would require a more complex setup with MCP client
        # For now, return a placeholder
        return {
            "message": "MCP rate limiting test requires MCP client setup",
            "note": "Rate limiting is implemented in mcp_server.py handle_call_tool function"
        }
    
    async def close(self):
        """Clean up resources."""
        await self.client.aclose()


async def main():
    """Main test function."""
    logger.info("Starting rate limiting integration tests...")
    
    tester = RateLimitTester()
    
    try:
        # Test 1: Check health endpoint for security information
        print("\n=== Test 1: Health Endpoint Security Info ===")
        health_security = await tester.test_health_endpoint_security_info()
        print(json.dumps(health_security, indent=2))
        
        # Test 2: Check configuration endpoint  
        print("\n=== Test 2: Configuration Endpoint ===")
        config_info = await tester.test_config_endpoint()
        print(json.dumps(config_info, indent=2))
        
        # Test 3: Test REST API rate limiting
        print("\n=== Test 3: REST API Rate Limiting ===")
        rest_results = await tester.test_rest_rate_limiting()
        print(f"Total requests: {rest_results['total_requests']}")
        print(f"Successful requests: {rest_results['successful_requests']}")
        print(f"Rate limited requests: {rest_results['rate_limited_requests']}")
        print(f"Average response time: {sum(rest_results['response_times'])/len(rest_results['response_times']):.3f}s")
        
        if rest_results['rate_limit_headers']:
            print("Sample rate limit headers:")
            print(json.dumps(rest_results['rate_limit_headers'][0], indent=2))
        
        # Test 4: MCP server rate limiting
        print("\n=== Test 4: MCP Server Rate Limiting ===")
        mcp_results = await tester.test_mcp_server_rate_limiting()
        print(json.dumps(mcp_results, indent=2))
        
        print("\n=== Rate Limiting Integration Tests Complete ===")
        
    except Exception as e:
        logger.error(f"Test suite failed: {e}")
    finally:
        await tester.close()


if __name__ == "__main__":
    asyncio.run(main())