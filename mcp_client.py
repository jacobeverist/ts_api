#!/usr/bin/env python3
"""
MCP Client for Time Series Data - Phase 3

This module implements a comprehensive Model Context Protocol (MCP) client that can
connect to MCP servers via both STDIO and HTTP+SSE transports. It provides:

- JSON-RPC 2.0 client protocol implementation  
- Authentication and session management framework
- Tool discovery and dynamic registration
- Resource discovery and access
- Connection management with reconnection logic
- Support for both local (STDIO) and remote (HTTP+SSE) servers

Phase 3 Features:
- MCPClient class with transport abstraction
- STDIO transport for local server communication
- HTTP+SSE transport for remote server communication  
- Automatic tool and resource discovery
- Session management with proper handshake
- Comprehensive error handling and logging
- Async/await patterns throughout
"""

import asyncio
import json
import logging
import subprocess
import sys
import uuid
from datetime import datetime, timedelta
from enum import Enum
from typing import Any, Dict, List, Optional, Union, Callable
from urllib.parse import urljoin, urlparse
from dataclasses import dataclass, field
from contextlib import asynccontextmanager
import time

import httpx
import httpx_sse
from mcp.types import (
    Tool, Resource, TextContent, 
    JSONRPCRequest, JSONRPCResponse, JSONRPCError,
    InitializeRequest, InitializeResult, InitializedNotification,
    ListToolsRequest, ListToolsResult,
    CallToolRequest, CallToolResult, 
    ListResourcesRequest, ListResourcesResult,
    ReadResourceRequest, ReadResourceResult
)


class TransportType(Enum):
    """Transport mechanisms supported by the MCP client."""
    STDIO = "stdio"
    HTTP_SSE = "http_sse"


@dataclass
class AuthConfig:
    """Authentication configuration for MCP connections."""
    auth_type: str = "none"  # none, basic, oauth2.1 (future)
    username: Optional[str] = None
    password: Optional[str] = None
    token: Optional[str] = None
    token_expires_at: Optional[datetime] = None
    headers: Dict[str, str] = field(default_factory=dict)


@dataclass
class ConnectionConfig:
    """Configuration for MCP client connections."""
    transport: TransportType
    # STDIO specific
    command: Optional[List[str]] = None
    cwd: Optional[str] = None
    env: Optional[Dict[str, str]] = None
    
    # HTTP+SSE specific  
    base_url: Optional[str] = None
    sse_endpoint: str = "/sse"
    api_endpoint: str = "/mcp"
    
    # Common settings
    timeout: float = 30.0
    max_retries: int = 3
    retry_delay: float = 1.0
    keepalive_interval: float = 30.0
    auth: AuthConfig = field(default_factory=AuthConfig)


class MCPClientError(Exception):
    """Base exception for MCP client errors."""
    pass


class TransportError(MCPClientError):
    """Transport-specific errors."""
    pass


class AuthenticationError(MCPClientError):
    """Authentication-related errors."""
    pass


class ProtocolError(MCPClientError):
    """MCP protocol-related errors."""  
    pass


class MCPClient:
    """
    Comprehensive MCP client supporting multiple transport mechanisms.
    
    This client can connect to MCP servers using STDIO (for local servers) or
    HTTP+SSE (for remote servers), with full support for tool discovery, 
    resource access, authentication, and session management.
    """
    
    def __init__(self, config: ConnectionConfig):
        """
        Initialize the MCP client.
        
        Args:
            config: Connection configuration specifying transport and settings
        """
        self.config = config
        self.logger = logging.getLogger(f"mcp_client.{id(self)}")
        
        # Connection state
        self._connected = False
        self._session_id: Optional[str] = None
        self._server_info: Optional[Dict[str, Any]] = None
        self._request_id = 0
        
        # Tool and resource caches  
        self._tools: Dict[str, Tool] = {}
        self._resources: Dict[str, Resource] = {}
        self._last_discovery = None
        
        # Transport-specific connections
        self._stdio_process: Optional[asyncio.subprocess.Process] = None
        self._http_client: Optional[httpx.AsyncClient] = None
        self._sse_client: Optional[httpx_sse.aconnect_sse] = None
        self._message_task: Optional[asyncio.Task] = None
        
        # Event handlers
        self._notification_handlers: Dict[str, Callable] = {}
        
        # Async synchronization
        self._request_futures: Dict[str, asyncio.Future] = {}
        self._connection_lock = asyncio.Lock()
        
    async def connect(self) -> bool:
        """
        Connect to the MCP server using the configured transport.
        
        Returns:
            bool: True if connection successful, False otherwise
        """
        async with self._connection_lock:
            if self._connected:
                self.logger.warning("Client already connected")
                return True
                
            try:
                if self.config.transport == TransportType.STDIO:
                    success = await self._connect_stdio()
                elif self.config.transport == TransportType.HTTP_SSE:
                    success = await self._connect_http_sse()
                else:
                    raise TransportError(f"Unsupported transport: {self.config.transport}")
                
                if success:
                    # Perform MCP handshake
                    await self._initialize_session()
                    # Discover available tools and resources
                    await self.discover_tools()
                    await self.discover_resources()
                    self._connected = True
                    self.logger.info("Successfully connected to MCP server")
                    return True
                else:
                    raise MCPClientError("Failed to establish connection to server")
                
            except Exception as e:
                self.logger.error(f"Failed to connect: {e}")
                await self._cleanup_connection()
                raise MCPClientError(f"Connection failed: {e}") from e
    
    async def _connect_stdio(self) -> bool:
        """Connect to local MCP server via STDIO transport."""
        if not self.config.command:
            raise TransportError("STDIO transport requires command configuration")
        
        try:
            self.logger.info(f"Starting STDIO server: {' '.join(self.config.command)}")
            self._stdio_process = await asyncio.create_subprocess_exec(
                *self.config.command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self.config.cwd,
                env=self.config.env
            )
            
            # Verify process started
            if self._stdio_process.returncode is not None:
                stderr = await self._stdio_process.stderr.read() if self._stdio_process.stderr else b""
                raise TransportError(f"STDIO server process failed to start: {stderr.decode()}")
            
            # Start background task to handle server messages
            self._message_task = asyncio.create_task(self._handle_stdio_messages())
            
            # Give the message handler a moment to start
            await asyncio.sleep(0.1)
            
            return True
            
        except Exception as e:
            self.logger.error(f"STDIO connection failed: {e}")
            return False
    
    async def _connect_http_sse(self) -> bool:
        """Connect to remote MCP server via HTTP+SSE transport."""
        if not self.config.base_url:
            raise TransportError("HTTP+SSE transport requires base_url configuration")
        
        try:
            # Create HTTP client with authentication
            headers = dict(self.config.auth.headers)
            if self.config.auth.auth_type == "basic" and self.config.auth.username:
                import base64
                credentials = base64.b64encode(
                    f"{self.config.auth.username}:{self.config.auth.password or ''}".encode()
                ).decode()
                headers["Authorization"] = f"Basic {credentials}"
            elif self.config.auth.token:
                headers["Authorization"] = f"Bearer {self.config.auth.token}"
            
            self._http_client = httpx.AsyncClient(
                base_url=self.config.base_url,
                headers=headers,
                timeout=self.config.timeout
            )
            
            # Test connection with a ping
            response = await self._http_client.get("/health", timeout=5.0)
            response.raise_for_status()
            
            # Establish SSE connection for real-time communication
            sse_url = urljoin(self.config.base_url, self.config.sse_endpoint)
            self.logger.info(f"Connecting to SSE endpoint: {sse_url}")
            
            # Start SSE connection in background
            asyncio.create_task(self._handle_sse_messages())
            
            return True
            
        except Exception as e:
            self.logger.error(f"HTTP+SSE connection failed: {e}")
            return False
    
    async def _initialize_session(self) -> None:
        """Perform MCP protocol initialization handshake."""
        self._session_id = str(uuid.uuid4())
        
        # Send initialize request
        init_request = {
            "jsonrpc": "2.0",
            "id": self._get_request_id(),
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {
                    "tools": {},
                    "resources": {}
                },
                "clientInfo": {
                    "name": "ts-api-mcp-client",
                    "version": "1.0.0"
                }
            }
        }
        
        response = await self._send_request(init_request)
        if response.get("error"):
            raise ProtocolError(f"Initialize failed: {response['error']}")
        
        self._server_info = response.get("result", {})
        self.logger.info(f"Session initialized: {self._server_info}")
        
        # Send initialized notification  
        initialized_notification = {
            "jsonrpc": "2.0",
            "method": "notifications/initialized"
        }
        await self._send_notification(initialized_notification)
    
    async def discover_tools(self) -> Dict[str, Tool]:
        """
        Discover and cache available tools from the server.
        
        Returns:
            Dict[str, Tool]: Available tools indexed by name
        """
        request = {
            "jsonrpc": "2.0", 
            "id": self._get_request_id(),
            "method": "tools/list"
        }
        
        response = await self._send_request(request)
        if response.get("error"):
            raise ProtocolError(f"Tool discovery failed: {response['error']}")
        
        tools_data = response.get("result", {}).get("tools", [])
        self._tools.clear()
        
        for tool_data in tools_data:
            tool = Tool(
                name=tool_data["name"],
                description=tool_data.get("description", ""),
                inputSchema=tool_data.get("inputSchema", {})
            )
            self._tools[tool.name] = tool
        
        self._last_discovery = datetime.now()
        self.logger.info(f"Discovered {len(self._tools)} tools: {list(self._tools.keys())}")
        return dict(self._tools)
    
    async def discover_resources(self) -> Dict[str, Resource]:
        """
        Discover and cache available resources from the server.
        
        Returns:
            Dict[str, Resource]: Available resources indexed by URI
        """
        request = {
            "jsonrpc": "2.0",
            "id": self._get_request_id(), 
            "method": "resources/list"
        }
        
        response = await self._send_request(request)
        if response.get("error"):
            raise ProtocolError(f"Resource discovery failed: {response['error']}")
        
        resources_data = response.get("result", {}).get("resources", [])
        self._resources.clear()
        
        for resource_data in resources_data:
            resource = Resource(
                uri=resource_data["uri"],
                name=resource_data.get("name", ""),
                description=resource_data.get("description", ""),
                mimeType=resource_data.get("mimeType", "application/json")
            )
            # Use string URI as key for easier access
            self._resources[str(resource.uri)] = resource
        
        self.logger.info(f"Discovered {len(self._resources)} resources")
        return dict(self._resources)
    
    async def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Any:
        """
        Execute a tool on the server.
        
        Args:
            tool_name: Name of the tool to execute
            arguments: Tool arguments
            
        Returns:
            Any: Tool execution result
        """
        if not self._connected:
            raise MCPClientError("Client not connected")
        
        if tool_name not in self._tools:
            raise MCPClientError(f"Tool not found: {tool_name}")
        
        request = {
            "jsonrpc": "2.0",
            "id": self._get_request_id(),
            "method": "tools/call",
            "params": {
                "name": tool_name,
                "arguments": arguments
            }
        }
        
        response = await self._send_request(request)
        if response.get("error"):
            raise ProtocolError(f"Tool call failed: {response['error']}")
        
        return response.get("result", {})
    
    async def read_resource(self, uri: str) -> str:
        """
        Read a resource from the server.
        
        Args:
            uri: Resource URI to read
            
        Returns:
            str: Resource content
        """
        if not self._connected:
            raise MCPClientError("Client not connected")
        
        if uri not in self._resources:
            raise MCPClientError(f"Resource not found: {uri}")
        
        request = {
            "jsonrpc": "2.0",
            "id": self._get_request_id(),
            "method": "resources/read", 
            "params": {
                "uri": uri
            }
        }
        
        response = await self._send_request(request)
        if response.get("error"):
            raise ProtocolError(f"Resource read failed: {response['error']}")
        
        contents = response.get("result", {}).get("contents", [])
        if contents and len(contents) > 0:
            return contents[0].get("text", "")
        
        return ""
    
    async def _send_request(self, request: Dict[str, Any]) -> Dict[str, Any]:
        """Send JSON-RPC request and wait for response."""
        request_id = str(request["id"])
        
        # Create future for response
        future = asyncio.Future()
        self._request_futures[request_id] = future
        
        try:
            # Send request based on transport
            if self.config.transport == TransportType.STDIO:
                await self._send_stdio_message(request)
            elif self.config.transport == TransportType.HTTP_SSE:
                await self._send_http_message(request)
            
            # Wait for response with timeout
            response = await asyncio.wait_for(future, timeout=self.config.timeout)
            return response
            
        except asyncio.TimeoutError:
            raise MCPClientError(f"Request timeout after {self.config.timeout}s")
        finally:
            self._request_futures.pop(request_id, None)
    
    async def _send_notification(self, notification: Dict[str, Any]) -> None:
        """Send JSON-RPC notification (no response expected)."""
        if self.config.transport == TransportType.STDIO:
            await self._send_stdio_message(notification)
        elif self.config.transport == TransportType.HTTP_SSE:
            await self._send_http_message(notification)
    
    async def _send_stdio_message(self, message: Dict[str, Any]) -> None:
        """Send message via STDIO transport."""
        if not self._stdio_process or not self._stdio_process.stdin:
            raise TransportError("STDIO connection not available")
        
        json_message = json.dumps(message)
        self.logger.debug(f"STDIO -> {json_message}")
        
        self._stdio_process.stdin.write((json_message + "\n").encode())
        await self._stdio_process.stdin.drain()
    
    async def _send_http_message(self, message: Dict[str, Any]) -> None:
        """Send message via HTTP transport."""
        if not self._http_client:
            raise TransportError("HTTP connection not available")
        
        endpoint = urljoin(self.config.base_url, self.config.api_endpoint)
        response = await self._http_client.post(endpoint, json=message)
        response.raise_for_status()
    
    async def _handle_stdio_messages(self) -> None:
        """Background task to handle STDIO server messages."""
        if not self._stdio_process or not self._stdio_process.stdout:
            return
        
        try:
            while self._stdio_process.returncode is None:
                try:
                    line = await self._stdio_process.stdout.readline()
                    if not line:
                        # EOF reached, process terminated
                        break
                    
                    line = line.decode().strip()
                    if not line:
                        continue
                    
                    try:
                        message = json.loads(line)
                        self.logger.debug(f"STDIO <- {message}")
                        await self._handle_message(message)
                    except json.JSONDecodeError as e:
                        self.logger.warning(f"Invalid JSON from server: {line} ({e})")
                        
                except Exception as e:
                    self.logger.error(f"Error reading from server: {e}")
                    break
                    
        except Exception as e:
            self.logger.error(f"STDIO message handling error: {e}")
        finally:
            self.logger.debug("STDIO message handling loop ended")
    
    async def _handle_sse_messages(self) -> None:
        """Background task to handle SSE server messages."""
        if not self._http_client:
            return
        
        try:
            sse_url = urljoin(self.config.base_url, self.config.sse_endpoint)
            
            async with httpx_sse.aconnect_sse(
                self._http_client, "GET", sse_url
            ) as event_source:
                async for sse in event_source.aiter_sse():
                    if sse.data:
                        try:
                            message = json.loads(sse.data)
                            self.logger.debug(f"SSE <- {message}")
                            await self._handle_message(message)
                        except json.JSONDecodeError as e:
                            self.logger.warning(f"Invalid JSON from SSE: {sse.data} ({e})")
                            
        except Exception as e:
            self.logger.error(f"SSE message handling error: {e}")
        finally:
            await self._cleanup_connection()
    
    async def _handle_message(self, message: Dict[str, Any]) -> None:
        """Handle incoming JSON-RPC message from server."""
        if "id" in message:
            # Response to our request
            request_id = str(message["id"])
            if request_id in self._request_futures:
                future = self._request_futures[request_id]
                if not future.done():
                    future.set_result(message)
        elif "method" in message:
            # Notification from server
            method = message["method"]
            if method in self._notification_handlers:
                try:
                    await self._notification_handlers[method](message.get("params", {}))
                except Exception as e:
                    self.logger.error(f"Notification handler error for {method}: {e}")
    
    def add_notification_handler(self, method: str, handler: Callable) -> None:
        """
        Register a handler for server notifications.
        
        Args:
            method: Notification method name
            handler: Async function to handle the notification
        """
        self._notification_handlers[method] = handler
    
    async def disconnect(self) -> None:
        """Disconnect from the MCP server."""
        async with self._connection_lock:
            if not self._connected:
                return
            
            self.logger.info("Disconnecting from MCP server")
            self._connected = False
            await self._cleanup_connection()
    
    async def _cleanup_connection(self) -> None:
        """Clean up connection resources."""
        # Cancel pending requests
        for future in self._request_futures.values():
            if not future.done():
                future.cancel()
        self._request_futures.clear()
        
        # Cancel message handling task
        if self._message_task and not self._message_task.done():
            self._message_task.cancel()
            try:
                await self._message_task
            except asyncio.CancelledError:
                pass
            self._message_task = None
        
        # Cleanup transport connections
        if self._stdio_process:
            try:
                self._stdio_process.terminate()
                await asyncio.wait_for(self._stdio_process.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                self._stdio_process.kill()
                await self._stdio_process.wait()
            except:
                pass
            finally:
                self._stdio_process = None
        
        if self._http_client:
            await self._http_client.aclose()
            self._http_client = None
        
        # Clear state
        self._session_id = None
        self._server_info = None
        self._tools.clear()
        self._resources.clear()
    
    def _get_request_id(self) -> str:
        """Generate unique request ID."""
        self._request_id += 1
        return f"req_{self._request_id}"
    
    # Context manager support
    async def __aenter__(self):
        """Async context manager entry."""
        await self.connect()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Async context manager exit."""
        await self.disconnect()
    
    # Properties for introspection
    @property
    def connected(self) -> bool:
        """Check if client is connected."""
        return self._connected
    
    @property  
    def tools(self) -> Dict[str, Tool]:
        """Get cached tools."""
        return dict(self._tools)
    
    @property
    def resources(self) -> Dict[str, Resource]:
        """Get cached resources.""" 
        return dict(self._resources)
    
    @property
    def server_info(self) -> Optional[Dict[str, Any]]:
        """Get server information from initialization."""
        return self._server_info


# Convenience functions for common use cases

async def create_stdio_client(command: List[str], **kwargs) -> MCPClient:
    """
    Create and connect a STDIO MCP client.
    
    Args:
        command: Command to start the MCP server
        **kwargs: Additional configuration options
        
    Returns:
        MCPClient: Connected MCP client
    """
    config = ConnectionConfig(
        transport=TransportType.STDIO,
        command=command,
        **kwargs
    )
    client = MCPClient(config)
    await client.connect()
    return client


async def create_http_client(base_url: str, **kwargs) -> MCPClient:
    """
    Create and connect an HTTP+SSE MCP client.
    
    Args:
        base_url: Base URL of the MCP server
        **kwargs: Additional configuration options
        
    Returns:
        MCPClient: Connected MCP client
    """
    config = ConnectionConfig(
        transport=TransportType.HTTP_SSE,
        base_url=base_url,
        **kwargs
    )
    client = MCPClient(config)
    await client.connect()
    return client


# Example usage and testing helpers

@asynccontextmanager
async def mcp_client_session(config: ConnectionConfig):
    """
    Context manager for MCP client sessions.
    
    Args:
        config: Client configuration
        
    Yields:
        MCPClient: Connected client instance
    """
    client = MCPClient(config)
    try:
        await client.connect()
        yield client
    finally:
        await client.disconnect()


if __name__ == "__main__":
    """
    Example usage of the MCP client.
    
    This demonstrates basic client usage patterns for both STDIO and HTTP transports.
    """
    import argparse
    
    async def demo_stdio_client():
        """Demo STDIO client connecting to local server."""
        print("Demo: STDIO MCP Client")
        print("=" * 40)
        
        # Start local MCP server
        config = ConnectionConfig(
            transport=TransportType.STDIO,
            command=["python", "mcp_server.py"],
            cwd="."
        )
        
        async with mcp_client_session(config) as client:
            print(f"Connected to server: {client.server_info}")
            
            # Show available tools
            tools = await client.discover_tools()
            print(f"\nAvailable tools: {list(tools.keys())}")
            
            # Show available resources  
            resources = await client.discover_resources()
            print(f"Available resources: {list(resources.keys())}")
            
            # Test tool call
            result = await client.call_tool("get_metrics", {})
            print(f"\nMetrics tool result: {result}")
            
            # Test resource read
            if resources:
                uri = list(resources.keys())[0]
                content = await client.read_resource(uri)
                print(f"\nResource content (first 200 chars): {content[:200]}...")
    
    async def demo_http_client():
        """Demo HTTP+SSE client connecting to remote server."""
        print("Demo: HTTP+SSE MCP Client")
        print("=" * 40)
        
        # This would connect to a remote MCP server
        config = ConnectionConfig(
            transport=TransportType.HTTP_SSE,
            base_url="http://localhost:8080"  # Example remote server
        )
        
        try:
            async with mcp_client_session(config) as client:
                print(f"Connected to server: {client.server_info}")
                
                tools = await client.discover_tools()
                print(f"Available tools: {list(tools.keys())}")
                
        except Exception as e:
            print(f"HTTP client demo failed (expected if no remote server): {e}")
    
    async def main():
        # Setup logging
        logging.basicConfig(
            level=logging.INFO,
            format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
        )
        
        parser = argparse.ArgumentParser(description="MCP Client Demo")
        parser.add_argument("--transport", choices=["stdio", "http"], default="stdio")
        args = parser.parse_args()
        
        if args.transport == "stdio":
            await demo_stdio_client()
        else:
            await demo_http_client()
    
    asyncio.run(main())