#!/usr/bin/env python3
"""
Test script for MCP server OAuth 2.1 authentication integration.

This script tests the authentication functionality added to the MCP server,
including client registration, token generation, and authenticated tool calls.
"""

import asyncio
import logging
import json
from datetime import datetime
from typing import Dict, Any

# Import authentication components
from auth import OAuth2Handler, JWTConfig, OAuth2GrantType, AuthenticationError
from mcp_server import (
    AuthConfig, AuthMode, TransportMode, init_authentication,
    handle_authenticate, handle_get_auth_info, handle_query_timeseries,
    extract_auth_context, AuthContext
)

# Configure logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger("test_mcp_auth")


class TestMCPAuthentication:
    """Test suite for MCP server OAuth 2.1 authentication."""
    
    def __init__(self):
        self.oauth_handler = None
        self.test_client = None
        self.access_token = None
    
    async def setup_authentication(self):
        """Set up authentication system for testing."""
        logger.info("Setting up authentication system...")
        
        try:
            # Configure authentication
            jwt_config = JWTConfig(
                algorithm="RS256",
                access_token_expire_minutes=60,
                issuer="test-mcp-server",
                audience="test-mcp-client"
            )
            
            auth_config = AuthConfig(
                enabled=True,
                mode=AuthMode.REQUIRED,
                jwt_config=jwt_config,
                require_client_credentials=True,
                default_scope="read",
                admin_scope="admin"
            )
            
            # Initialize authentication in MCP server
            init_authentication(auth_config)
            
            # Get OAuth2 handler for direct testing
            from auth import get_oauth2_handler
            self.oauth_handler = get_oauth2_handler(jwt_config)
            
            logger.info("Authentication system initialized")
            return True
            
        except Exception as e:
            logger.error(f"Failed to setup authentication: {e}")
            return False
    
    async def test_client_registration(self):
        """Test OAuth2 client registration."""
        logger.info("Testing client registration...")
        
        self.test_client = self.oauth_handler.register_client(
            client_name="Test MCP Client",
            redirect_uris=["http://localhost:8080/callback"],
            grant_types=[OAuth2GrantType.CLIENT_CREDENTIALS, OAuth2GrantType.AUTHORIZATION_CODE],
            scope="read write admin",
            is_confidential=True
        )
        
        assert self.test_client is not None
        assert self.test_client.client_id is not None
        assert self.test_client.client_secret is not None
        assert len(self.test_client.redirect_uris) == 1
        
        logger.info(f"Client registered successfully: {self.test_client.client_name}")
        logger.info(f"Client ID: {self.test_client.client_id}")
        return True
    
    async def test_client_credentials_flow(self):
        """Test client credentials flow via MCP authenticate tool."""
        logger.info("Testing client credentials flow...")
        
        # Prepare authenticate tool arguments
        auth_args = {
            "grant_type": "client_credentials",
            "client_id": self.test_client.client_id,
            "client_secret": self.test_client.client_secret,
            "scope": "read write"
        }
        
        # Call authenticate tool
        result = await handle_authenticate(auth_args)
        
        # Small delay to ensure token timestamp is valid
        await asyncio.sleep(0.1)
        
        assert len(result) == 1
        response_text = result[0].text
        assert "Authentication successful" in response_text
        
        # Extract token from response
        try:
            # Debug: print the full response
            logger.debug(f"Full authenticate response: {response_text}")
            
            # Look for JSON in the response text
            json_start = response_text.find("{")
            if json_start == -1:
                raise ValueError("No JSON found in response")
            
            json_text = response_text[json_start:]
            token_data = json.loads(json_text)
            self.access_token = token_data["access_token"]
            
            assert token_data["token_type"] == "Bearer"
            assert token_data["expires_in"] > 0
            assert "read write" in token_data["scope"]
            
            logger.info("Client credentials flow successful")
            logger.info(f"Access token obtained: {self.access_token[:50]}...")
            return True
            
        except (json.JSONDecodeError, KeyError, IndexError) as e:
            logger.error(f"Failed to parse token response: {e}")
            return False
    
    async def test_token_validation(self):
        """Test token validation and context extraction."""
        logger.info("Testing token validation...")
        
        # Test valid token
        test_args = {
            "_auth_token": self.access_token
        }
        
        try:
            auth_context = extract_auth_context(test_args)
            
            assert auth_context.authenticated == True
            assert auth_context.client_id == self.test_client.client_id
            assert "read" in auth_context.scopes
            assert "write" in auth_context.scopes
            
            logger.info("Token validation successful")
            logger.info(f"Authenticated as client: {auth_context.client_id}")
            logger.info(f"Scopes: {auth_context.scopes}")
            return True
            
        except AuthenticationError as e:
            logger.error(f"Token validation failed: {e}")
            return False
    
    async def test_authenticated_tool_call(self):
        """Test authenticated tool call."""
        logger.info("Testing authenticated tool call...")
        
        # Prepare query_timeseries arguments with authentication
        query_args = {
            "metric": "cpu_usage",
            "limit": 5,
            "_auth_token": self.access_token
        }
        
        try:
            result = await handle_query_timeseries(query_args)
            
            assert len(result) == 1
            response_text = result[0].text
            assert "cpu_usage" in response_text
            assert "authenticated" in response_text.lower()
            
            logger.info("Authenticated tool call successful")
            return True
            
        except Exception as e:
            logger.error(f"Authenticated tool call failed: {e}")
            return False
    
    async def test_unauthenticated_access_denied(self):
        """Test that unauthenticated requests are denied."""
        logger.info("Testing unauthenticated access denial...")
        
        # Try to call protected tool without authentication
        query_args = {
            "metric": "cpu_usage",
            "limit": 5
            # No _auth_token provided
        }
        
        try:
            result = await handle_query_timeseries(query_args)
            logger.error("Unauthenticated request should have been denied!")
            return False
            
        except AuthenticationError as e:
            logger.info(f"Correctly denied unauthenticated request: {e}")
            return True
        except Exception as e:
            logger.error(f"Unexpected error: {e}")
            return False
    
    async def test_invalid_token_rejection(self):
        """Test that invalid tokens are rejected."""
        logger.info("Testing invalid token rejection...")
        
        # Use invalid token
        query_args = {
            "metric": "cpu_usage",
            "limit": 5,
            "_auth_token": "invalid.jwt.token"
        }
        
        try:
            result = await handle_query_timeseries(query_args)
            logger.error("Invalid token should have been rejected!")
            return False
            
        except AuthenticationError as e:
            logger.info(f"Correctly rejected invalid token: {e}")
            return True
        except Exception as e:
            logger.error(f"Unexpected error: {e}")
            return False
    
    async def test_get_auth_info(self):
        """Test get_auth_info tool."""
        logger.info("Testing get_auth_info tool...")
        
        # Test with valid token
        info_args = {
            "_auth_token": self.access_token
        }
        
        try:
            result = await handle_get_auth_info(info_args)
            
            assert len(result) == 1
            response_text = result[0].text
            assert "authentication_enabled" in response_text.lower()
            assert "authenticated" in response_text.lower()
            
            logger.info("Auth info tool successful")
            return True
            
        except Exception as e:
            logger.error(f"Auth info tool failed: {e}")
            return False
    
    async def run_all_tests(self):
        """Run all authentication tests."""
        logger.info("Starting MCP Authentication Tests")
        logger.info("=" * 50)
        
        tests = [
            ("Setup Authentication", self.setup_authentication),
            ("Client Registration", self.test_client_registration),
            ("Client Credentials Flow", self.test_client_credentials_flow),
            ("Token Validation", self.test_token_validation),
            ("Authenticated Tool Call", self.test_authenticated_tool_call),
            ("Unauthenticated Access Denial", self.test_unauthenticated_access_denied),
            ("Invalid Token Rejection", self.test_invalid_token_rejection),
            ("Get Auth Info", self.test_get_auth_info)
        ]
        
        passed = 0
        failed = 0
        
        for test_name, test_func in tests:
            try:
                logger.info(f"\\nRunning: {test_name}")
                result = await test_func()
                if result:
                    logger.info(f"✅ {test_name}: PASSED")
                    passed += 1
                else:
                    logger.error(f"❌ {test_name}: FAILED")
                    failed += 1
            except Exception as e:
                logger.error(f"❌ {test_name}: ERROR - {e}")
                failed += 1
        
        logger.info("\\n" + "=" * 50)
        logger.info(f"Test Results: {passed} passed, {failed} failed")
        
        if failed == 0:
            logger.info("🎉 All tests passed!")
            return True
        else:
            logger.error(f"💥 {failed} test(s) failed!")
            return False


async def main():
    """Main test function."""
    test_suite = TestMCPAuthentication()
    success = await test_suite.run_all_tests()
    
    if success:
        print("\\n✅ MCP OAuth 2.1 authentication integration successful!")
    else:
        print("\\n❌ MCP OAuth 2.1 authentication integration has issues!")
        return 1
    
    return 0


if __name__ == "__main__":
    import sys
    try:
        result = asyncio.run(main())
        sys.exit(result)
    except KeyboardInterrupt:
        print("\\nTest interrupted by user")
        sys.exit(1)
    except Exception as e:
        print(f"\\nTest failed with error: {e}")
        sys.exit(1)