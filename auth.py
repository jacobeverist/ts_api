#!/usr/bin/env python3
"""
OAuth 2.1 Authentication System for Time Series API
Implements enterprise-grade authentication with JWT tokens, secure storage, and OAuth 2.1 flows
"""

import asyncio
import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any, Union, Tuple
from urllib.parse import urlencode, parse_qs, urlparse
from dataclasses import dataclass, field
from enum import Enum
import logging

import httpx
import jwt
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa, padding
from cryptography.hazmat.backends import default_backend
from passlib.context import CryptContext
from passlib.hash import bcrypt

logger = logging.getLogger("ts_api.auth")


class OAuth2GrantType(Enum):
    """OAuth 2.1 grant types supported."""
    AUTHORIZATION_CODE = "authorization_code"
    CLIENT_CREDENTIALS = "client_credentials"
    REFRESH_TOKEN = "refresh_token"
    DEVICE_CODE = "urn:ietf:params:oauth:grant-type:device_code"


class TokenType(Enum):
    """Token types for OAuth 2.1."""
    ACCESS_TOKEN = "access_token"
    REFRESH_TOKEN = "refresh_token"
    ID_TOKEN = "id_token"


@dataclass
class JWTConfig:
    """JWT token configuration."""
    algorithm: str = "RS256"
    access_token_expire_minutes: int = 60
    refresh_token_expire_days: int = 7
    issuer: str = "ts-api-server"
    audience: str = "ts-api-client"
    key_size: int = 2048


@dataclass
class OAuth2Client:
    """OAuth 2.1 client registration information."""
    client_id: str
    client_secret: Optional[str] = None
    client_name: str = "Unknown Client"
    redirect_uris: List[str] = field(default_factory=list)
    grant_types: List[OAuth2GrantType] = field(default_factory=lambda: [OAuth2GrantType.AUTHORIZATION_CODE])
    scope: str = "read"
    is_confidential: bool = True
    created_at: datetime = field(default_factory=datetime.utcnow)
    last_used: Optional[datetime] = None
    is_active: bool = True


@dataclass
class AccessToken:
    """Access token information."""
    token: str
    token_type: str = "Bearer"
    expires_in: int = 3600
    scope: str = "read"
    client_id: str = ""
    user_id: Optional[str] = None
    created_at: datetime = field(default_factory=datetime.utcnow)
    expires_at: Optional[datetime] = None

    def __post_init__(self):
        if not self.expires_at:
            self.expires_at = self.created_at + timedelta(seconds=self.expires_in)

    @property
    def is_expired(self) -> bool:
        """Check if token is expired."""
        return datetime.utcnow() > self.expires_at if self.expires_at else False


@dataclass
class AuthorizationCode:
    """Authorization code for OAuth 2.1 flow."""
    code: str
    client_id: str
    redirect_uri: str
    scope: str
    user_id: str
    challenge: Optional[str] = None
    challenge_method: Optional[str] = None
    created_at: datetime = field(default_factory=datetime.utcnow)
    expires_in: int = 600  # 10 minutes

    @property
    def is_expired(self) -> bool:
        """Check if authorization code is expired."""
        return (datetime.utcnow() - self.created_at).total_seconds() > self.expires_in


class AuthenticationError(Exception):
    """Authentication related errors."""
    def __init__(self, error: str, description: Optional[str] = None, status_code: int = 401):
        self.error = error
        self.description = description
        self.status_code = status_code
        super().__init__(f"{error}: {description}" if description else error)


class JWTManager:
    """JWT token management with RSA encryption."""
    
    def __init__(self, config: JWTConfig):
        """Initialize JWT manager with configuration."""
        self.config = config
        self.private_key: Optional[rsa.RSAPrivateKey] = None
        self.public_key: Optional[rsa.RSAPublicKey] = None
        self._generate_keys()
    
    def _generate_keys(self) -> None:
        """Generate RSA key pair for JWT signing."""
        try:
            self.private_key = rsa.generate_private_key(
                public_exponent=65537,
                key_size=self.config.key_size,
                backend=default_backend()
            )
            self.public_key = self.private_key.public_key()
            logger.info(f"Generated RSA key pair ({self.config.key_size} bits)")
        except Exception as e:
            logger.error(f"Failed to generate RSA keys: {e}")
            raise AuthenticationError("key_generation_failed", str(e))
    
    def get_private_key_pem(self) -> str:
        """Get private key in PEM format."""
        if not self.private_key:
            raise AuthenticationError("private_key_not_available")
        
        return self.private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption()
        ).decode('utf-8')
    
    def get_public_key_pem(self) -> str:
        """Get public key in PEM format."""
        if not self.public_key:
            raise AuthenticationError("public_key_not_available")
        
        return self.public_key.public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo
        ).decode('utf-8')
    
    def create_access_token(self, 
                          subject: str, 
                          scopes: List[str], 
                          client_id: str,
                          user_id: Optional[str] = None,
                          extra_claims: Optional[Dict[str, Any]] = None) -> str:
        """Create a new access token."""
        import time
        now = datetime.utcnow()
        expires_at = now + timedelta(minutes=self.config.access_token_expire_minutes)
        
        # Ensure we use current epoch time for iat claim
        current_time = int(time.time())
        
        payload = {
            "iss": self.config.issuer,
            "aud": self.config.audience,
            "sub": subject,
            "iat": current_time,
            "exp": int(expires_at.timestamp()),
            "jti": str(uuid.uuid4()),
            "scope": " ".join(scopes),
            "client_id": client_id,
            "token_type": "access_token"
        }
        
        if user_id:
            payload["user_id"] = user_id
        
        if extra_claims:
            payload.update(extra_claims)
        
        try:
            token = jwt.encode(payload, self.get_private_key_pem(), algorithm=self.config.algorithm)
            logger.debug(f"Created access token for subject: {subject}")
            return token
        except Exception as e:
            logger.error(f"Failed to create access token: {e}")
            raise AuthenticationError("token_creation_failed", str(e))
    
    def create_refresh_token(self, 
                           subject: str, 
                           client_id: str,
                           user_id: Optional[str] = None) -> str:
        """Create a new refresh token."""
        import time
        now = datetime.utcnow()
        expires_at = now + timedelta(days=self.config.refresh_token_expire_days)
        
        # Ensure we use current epoch time for iat claim
        current_time = int(time.time())
        
        payload = {
            "iss": self.config.issuer,
            "aud": self.config.audience,
            "sub": subject,
            "iat": current_time,
            "exp": int(expires_at.timestamp()),
            "jti": str(uuid.uuid4()),
            "client_id": client_id,
            "token_type": "refresh_token"
        }
        
        if user_id:
            payload["user_id"] = user_id
        
        try:
            token = jwt.encode(payload, self.get_private_key_pem(), algorithm=self.config.algorithm)
            logger.debug(f"Created refresh token for subject: {subject}")
            return token
        except Exception as e:
            logger.error(f"Failed to create refresh token: {e}")
            raise AuthenticationError("token_creation_failed", str(e))
    
    def verify_token(self, token: str) -> Dict[str, Any]:
        """Verify and decode JWT token."""
        try:
            payload = jwt.decode(
                token, 
                self.get_public_key_pem(), 
                algorithms=[self.config.algorithm],
                audience=self.config.audience,
                issuer=self.config.issuer,
                leeway=timedelta(seconds=10)  # Allow 10 seconds clock skew
            )
            logger.debug(f"Verified token for subject: {payload.get('sub')}")
            return payload
        except jwt.ExpiredSignatureError:
            raise AuthenticationError("token_expired", "Token has expired")
        except jwt.InvalidTokenError as e:
            raise AuthenticationError("invalid_token", str(e))
        except Exception as e:
            logger.error(f"Token verification error: {e}")
            raise AuthenticationError("token_verification_failed", str(e))


class OAuth2Handler:
    """OAuth 2.1 protocol handler with PKCE support."""
    
    def __init__(self, jwt_config: JWTConfig):
        """Initialize OAuth2 handler."""
        self.jwt_manager = JWTManager(jwt_config)
        self.clients: Dict[str, OAuth2Client] = {}
        self.authorization_codes: Dict[str, AuthorizationCode] = {}
        self.active_tokens: Dict[str, AccessToken] = {}
        self.refresh_tokens: Dict[str, str] = {}  # refresh_token -> access_token_id
        self.password_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
        
        logger.info("OAuth2Handler initialized with JWT support")
    
    def register_client(self, 
                       client_name: str,
                       redirect_uris: List[str],
                       grant_types: List[OAuth2GrantType] = None,
                       scope: str = "read",
                       is_confidential: bool = True) -> OAuth2Client:
        """Register a new OAuth2 client."""
        client_id = f"client_{secrets.token_urlsafe(16)}"
        client_secret = secrets.token_urlsafe(32) if is_confidential else None
        
        client = OAuth2Client(
            client_id=client_id,
            client_secret=client_secret,
            client_name=client_name,
            redirect_uris=redirect_uris,
            grant_types=grant_types or [OAuth2GrantType.AUTHORIZATION_CODE],
            scope=scope,
            is_confidential=is_confidential
        )
        
        self.clients[client_id] = client
        logger.info(f"Registered OAuth2 client: {client_name} (ID: {client_id})")
        return client
    
    def get_client(self, client_id: str) -> Optional[OAuth2Client]:
        """Get OAuth2 client by ID."""
        return self.clients.get(client_id)
    
    def authenticate_client(self, client_id: str, client_secret: Optional[str] = None) -> bool:
        """Authenticate OAuth2 client."""
        client = self.get_client(client_id)
        if not client or not client.is_active:
            return False
        
        if client.is_confidential:
            if not client_secret or not self._verify_secret(client_secret, client.client_secret):
                return False
        
        client.last_used = datetime.utcnow()
        return True
    
    def _verify_secret(self, provided_secret: str, stored_secret: str) -> bool:
        """Verify client secret using secure comparison."""
        return hmac.compare_digest(provided_secret, stored_secret)
    
    def generate_authorization_url(self, 
                                 client_id: str,
                                 redirect_uri: str,
                                 scope: str = "read",
                                 state: Optional[str] = None,
                                 code_challenge: Optional[str] = None,
                                 code_challenge_method: str = "S256") -> str:
        """Generate OAuth2 authorization URL with PKCE support."""
        client = self.get_client(client_id)
        if not client:
            raise AuthenticationError("invalid_client", "Client not found")
        
        if redirect_uri not in client.redirect_uris:
            raise AuthenticationError("invalid_redirect_uri", "Redirect URI not registered")
        
        params = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": scope,
            "state": state or secrets.token_urlsafe(16)
        }
        
        # Add PKCE parameters if provided
        if code_challenge:
            params["code_challenge"] = code_challenge
            params["code_challenge_method"] = code_challenge_method
        
        # In a real implementation, this would be your authorization server URL
        base_url = "https://auth.example.com/oauth/authorize"
        return f"{base_url}?{urlencode(params)}"
    
    def create_authorization_code(self, 
                                client_id: str,
                                redirect_uri: str,
                                scope: str,
                                user_id: str,
                                code_challenge: Optional[str] = None,
                                code_challenge_method: Optional[str] = None) -> str:
        """Create authorization code for OAuth2 flow."""
        code = secrets.token_urlsafe(32)
        
        auth_code = AuthorizationCode(
            code=code,
            client_id=client_id,
            redirect_uri=redirect_uri,
            scope=scope,
            user_id=user_id,
            challenge=code_challenge,
            challenge_method=code_challenge_method
        )
        
        self.authorization_codes[code] = auth_code
        logger.debug(f"Created authorization code for client: {client_id}")
        return code
    
    def exchange_code_for_token(self, 
                              code: str,
                              client_id: str,
                              client_secret: Optional[str] = None,
                              redirect_uri: Optional[str] = None,
                              code_verifier: Optional[str] = None) -> Dict[str, Any]:
        """Exchange authorization code for access token."""
        # Validate authorization code
        auth_code = self.authorization_codes.get(code)
        if not auth_code or auth_code.is_expired:
            raise AuthenticationError("invalid_grant", "Authorization code expired or invalid")
        
        if auth_code.client_id != client_id:
            raise AuthenticationError("invalid_client", "Client ID mismatch")
        
        if redirect_uri and auth_code.redirect_uri != redirect_uri:
            raise AuthenticationError("invalid_grant", "Redirect URI mismatch")
        
        # Verify PKCE if used
        if auth_code.challenge:
            if not code_verifier:
                raise AuthenticationError("invalid_request", "Code verifier required")
            
            if not self._verify_pkce_challenge(code_verifier, auth_code.challenge, auth_code.challenge_method):
                raise AuthenticationError("invalid_grant", "PKCE verification failed")
        
        # Authenticate client
        if not self.authenticate_client(client_id, client_secret):
            raise AuthenticationError("invalid_client", "Client authentication failed")
        
        # Create tokens
        scopes = auth_code.scope.split()
        access_token = self.jwt_manager.create_access_token(
            subject=auth_code.user_id,
            scopes=scopes,
            client_id=client_id,
            user_id=auth_code.user_id
        )
        
        refresh_token = self.jwt_manager.create_refresh_token(
            subject=auth_code.user_id,
            client_id=client_id,
            user_id=auth_code.user_id
        )
        
        # Store tokens
        token_id = str(uuid.uuid4())
        self.active_tokens[token_id] = AccessToken(
            token=access_token,
            expires_in=self.jwt_manager.config.access_token_expire_minutes * 60,
            scope=auth_code.scope,
            client_id=client_id,
            user_id=auth_code.user_id
        )
        self.refresh_tokens[refresh_token] = token_id
        
        # Clean up authorization code
        del self.authorization_codes[code]
        
        return {
            "access_token": access_token,
            "token_type": "Bearer",
            "expires_in": self.jwt_manager.config.access_token_expire_minutes * 60,
            "refresh_token": refresh_token,
            "scope": auth_code.scope
        }
    
    def _verify_pkce_challenge(self, verifier: str, challenge: str, method: str = "S256") -> bool:
        """Verify PKCE code challenge."""
        if method == "S256":
            digest = hashlib.sha256(verifier.encode()).digest()
            computed_challenge = base64.urlsafe_b64encode(digest).decode().rstrip('=')
            return hmac.compare_digest(challenge, computed_challenge)
        elif method == "plain":
            return hmac.compare_digest(challenge, verifier)
        else:
            return False
    
    def client_credentials_grant(self, 
                               client_id: str, 
                               client_secret: str, 
                               scope: str = "read") -> Dict[str, Any]:
        """Handle client credentials grant flow."""
        if not self.authenticate_client(client_id, client_secret):
            raise AuthenticationError("invalid_client", "Client authentication failed")
        
        client = self.get_client(client_id)
        if OAuth2GrantType.CLIENT_CREDENTIALS not in client.grant_types:
            raise AuthenticationError("unauthorized_client", "Client not authorized for this grant type")
        
        # Create access token (no refresh token for client credentials)
        scopes = scope.split()
        access_token = self.jwt_manager.create_access_token(
            subject=client_id,
            scopes=scopes,
            client_id=client_id
        )
        
        # Store token
        token_id = str(uuid.uuid4())
        self.active_tokens[token_id] = AccessToken(
            token=access_token,
            expires_in=self.jwt_manager.config.access_token_expire_minutes * 60,
            scope=scope,
            client_id=client_id
        )
        
        return {
            "access_token": access_token,
            "token_type": "Bearer",
            "expires_in": self.jwt_manager.config.access_token_expire_minutes * 60,
            "scope": scope
        }
    
    def refresh_access_token(self, refresh_token: str, client_id: str, client_secret: Optional[str] = None) -> Dict[str, Any]:
        """Refresh access token using refresh token."""
        # Authenticate client
        if not self.authenticate_client(client_id, client_secret):
            raise AuthenticationError("invalid_client", "Client authentication failed")
        
        # Verify refresh token
        try:
            payload = self.jwt_manager.verify_token(refresh_token)
            if payload.get("token_type") != "refresh_token" or payload.get("client_id") != client_id:
                raise AuthenticationError("invalid_grant", "Invalid refresh token")
        except AuthenticationError:
            raise
        
        # Find and remove old access token
        old_token_id = self.refresh_tokens.get(refresh_token)
        if old_token_id and old_token_id in self.active_tokens:
            old_token = self.active_tokens[old_token_id]
            del self.active_tokens[old_token_id]
        
        # Create new access token
        scopes = payload.get("scope", "read").split() if isinstance(payload.get("scope"), str) else ["read"]
        new_access_token = self.jwt_manager.create_access_token(
            subject=payload["sub"],
            scopes=scopes,
            client_id=client_id,
            user_id=payload.get("user_id")
        )
        
        # Store new token
        token_id = str(uuid.uuid4())
        self.active_tokens[token_id] = AccessToken(
            token=new_access_token,
            expires_in=self.jwt_manager.config.access_token_expire_minutes * 60,
            scope=" ".join(scopes),
            client_id=client_id,
            user_id=payload.get("user_id")
        )
        
        # Update refresh token mapping
        self.refresh_tokens[refresh_token] = token_id
        
        return {
            "access_token": new_access_token,
            "token_type": "Bearer",
            "expires_in": self.jwt_manager.config.access_token_expire_minutes * 60,
            "scope": " ".join(scopes)
        }
    
    def validate_token(self, token: str) -> Dict[str, Any]:
        """Validate access token and return payload."""
        payload = self.jwt_manager.verify_token(token)
        
        if payload.get("token_type") != "access_token":
            raise AuthenticationError("invalid_token", "Not an access token")
        
        return payload
    
    def revoke_token(self, token: str, client_id: str) -> bool:
        """Revoke access or refresh token."""
        try:
            payload = self.jwt_manager.verify_token(token)
            if payload.get("client_id") != client_id:
                return False
            
            # Remove from active tokens if it's an access token
            if payload.get("token_type") == "access_token":
                token_to_remove = None
                for token_id, stored_token in self.active_tokens.items():
                    if stored_token.token == token:
                        token_to_remove = token_id
                        break
                if token_to_remove:
                    del self.active_tokens[token_to_remove]
            
            # Remove from refresh tokens if it's a refresh token
            elif payload.get("token_type") == "refresh_token":
                if token in self.refresh_tokens:
                    associated_access_token_id = self.refresh_tokens[token]
                    if associated_access_token_id in self.active_tokens:
                        del self.active_tokens[associated_access_token_id]
                    del self.refresh_tokens[token]
            
            return True
            
        except AuthenticationError:
            return False
    
    def cleanup_expired_tokens(self) -> int:
        """Clean up expired tokens and return count of removed tokens."""
        expired_count = 0
        
        # Clean up expired access tokens
        expired_access_tokens = [
            token_id for token_id, token in self.active_tokens.items()
            if token.is_expired
        ]
        
        for token_id in expired_access_tokens:
            del self.active_tokens[token_id]
            expired_count += 1
        
        # Clean up expired authorization codes
        expired_codes = [
            code for code, auth_code in self.authorization_codes.items()
            if auth_code.is_expired
        ]
        
        for code in expired_codes:
            del self.authorization_codes[code]
            expired_count += 1
        
        # Clean up orphaned refresh tokens
        orphaned_refresh_tokens = [
            refresh_token for refresh_token, token_id in self.refresh_tokens.items()
            if token_id not in self.active_tokens
        ]
        
        for refresh_token in orphaned_refresh_tokens:
            del self.refresh_tokens[refresh_token]
        
        if expired_count > 0:
            logger.info(f"Cleaned up {expired_count} expired tokens")
        
        return expired_count


# Utility functions for PKCE implementation
def generate_code_verifier() -> str:
    """Generate PKCE code verifier."""
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip('=')


def generate_code_challenge(verifier: str) -> str:
    """Generate PKCE code challenge from verifier."""
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip('=')


# Global OAuth2 handler instance
_oauth2_handler: Optional[OAuth2Handler] = None


def get_oauth2_handler(jwt_config: Optional[JWTConfig] = None) -> OAuth2Handler:
    """Get or create global OAuth2 handler instance."""
    global _oauth2_handler
    
    if _oauth2_handler is None:
        config = jwt_config or JWTConfig()
        _oauth2_handler = OAuth2Handler(config)
    
    return _oauth2_handler


def init_auth(jwt_config: Optional[JWTConfig] = None) -> OAuth2Handler:
    """Initialize authentication system."""
    global _oauth2_handler
    config = jwt_config or JWTConfig()
    _oauth2_handler = OAuth2Handler(config)
    logger.info("Authentication system initialized")
    return _oauth2_handler


if __name__ == "__main__":
    # Example usage and testing
    logging.basicConfig(level=logging.DEBUG)
    
    # Initialize OAuth2 handler
    oauth_handler = init_auth()
    
    # Register a test client
    client = oauth_handler.register_client(
        client_name="Test MCP Client",
        redirect_uris=["http://localhost:8080/callback"],
        grant_types=[OAuth2GrantType.AUTHORIZATION_CODE, OAuth2GrantType.CLIENT_CREDENTIALS],
        scope="read write admin"
    )
    
    print(f"Registered client: {client.client_name}")
    print(f"Client ID: {client.client_id}")
    print(f"Client Secret: {client.client_secret}")
    
    # Test client credentials flow
    try:
        token_response = oauth_handler.client_credentials_grant(
            client_id=client.client_id,
            client_secret=client.client_secret,
            scope="read write"
        )
        print(f"Access token obtained: {token_response['access_token'][:50]}...")
        
        # Validate the token
        payload = oauth_handler.validate_token(token_response['access_token'])
        print(f"Token validated. Subject: {payload['sub']}, Scope: {payload['scope']}")
        
    except AuthenticationError as e:
        print(f"Authentication error: {e}")