#!/usr/bin/env python3
"""
Phase 5 Security Integration Test Runner
Comprehensive test runner for OAuth 2.1, caching, rate limiting, and security features
"""

import argparse
import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional

import logging

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger("phase5_test_runner")


class Phase5TestRunner:
    """Test runner for Phase 5 security integration tests."""
    
    def __init__(self):
        """Initialize test runner."""
        self.project_root = Path(__file__).parent
        self.test_file = self.project_root / "test_phase5_integration.py"
        self.redis_required_tests = [
            "test_redis_cache_operations",
            "test_hybrid_cache_behavior"
        ]
    
    def check_dependencies(self) -> bool:
        """Check if required dependencies are available."""
        required_packages = [
            "pytest",
            "pytest-asyncio", 
            "pytest-benchmark",
            "httpx",
            "redis",
            "cryptography",
            "passlib"
        ]
        
        missing = []
        for package in required_packages:
            try:
                __import__(package.replace("-", "_"))
            except ImportError:
                missing.append(package)
        
        if missing:
            logger.error(f"Missing required packages: {', '.join(missing)}")
            logger.info("Install with: pip install " + " ".join(missing))
            return False
        
        return True
    
    def check_redis_availability(self) -> bool:
        """Check if Redis is available for testing."""
        try:
            import redis
            r = redis.Redis(host='localhost', port=6379, db=15, decode_responses=True)
            r.ping()
            logger.info("Redis is available for testing")
            return True
        except Exception as e:
            logger.warning(f"Redis not available: {e}")
            return False
    
    def run_oauth_tests(self, verbose: bool = False) -> int:
        """Run OAuth 2.1 authentication tests."""
        logger.info("Running OAuth 2.1 authentication tests...")
        
        cmd = [
            sys.executable, "-m", "pytest",
            str(self.test_file),
            "-m", "oauth or not oauth",  # Run all OAuth tests plus non-marked tests
            "-k", "TestOAuth2Authentication",
            "--tb=short"
        ]
        
        if verbose:
            cmd.extend(["-v", "-s"])
        
        return subprocess.run(cmd, cwd=self.project_root).returncode
    
    def run_rate_limiting_tests(self, verbose: bool = False) -> int:
        """Run rate limiting tests."""
        logger.info("Running rate limiting tests...")
        
        cmd = [
            sys.executable, "-m", "pytest",
            str(self.test_file),
            "-k", "TestRateLimiting",
            "--tb=short"
        ]
        
        if verbose:
            cmd.extend(["-v", "-s"])
        
        return subprocess.run(cmd, cwd=self.project_root).returncode
    
    def run_caching_tests(self, verbose: bool = False, skip_redis: bool = False) -> int:
        """Run caching system tests."""
        logger.info("Running caching system tests...")
        
        cmd = [
            sys.executable, "-m", "pytest",
            str(self.test_file),
            "-k", "TestCaching",
            "--tb=short"
        ]
        
        if skip_redis:
            # Skip Redis-specific tests
            redis_skip_expr = " and not " + " and not ".join(self.redis_required_tests)
            cmd[4] = cmd[4] + redis_skip_expr
            logger.info("Skipping Redis-dependent tests")
        
        if verbose:
            cmd.extend(["-v", "-s"])
        
        return subprocess.run(cmd, cwd=self.project_root).returncode
    
    def run_security_tests(self, verbose: bool = False) -> int:
        """Run security control tests."""
        logger.info("Running security control tests...")
        
        test_classes = [
            "TestInputValidation",
            "TestAccessControl", 
            "TestIPFiltering",
            "TestSecurityMiddleware"
        ]
        
        cmd = [
            sys.executable, "-m", "pytest",
            str(self.test_file),
            "-k", " or ".join(test_classes),
            "--tb=short"
        ]
        
        if verbose:
            cmd.extend(["-v", "-s"])
        
        return subprocess.run(cmd, cwd=self.project_root).returncode
    
    def run_mcp_security_tests(self, verbose: bool = False) -> int:
        """Run MCP security tests."""
        logger.info("Running MCP security tests...")
        
        cmd = [
            sys.executable, "-m", "pytest",
            str(self.test_file),
            "-k", "TestMCPSecurity",
            "--tb=short"
        ]
        
        if verbose:
            cmd.extend(["-v", "-s"])
        
        return subprocess.run(cmd, cwd=self.project_root).returncode
    
    def run_performance_tests(self, verbose: bool = False) -> int:
        """Run performance and benchmark tests."""
        logger.info("Running performance tests...")
        
        cmd = [
            sys.executable, "-m", "pytest",
            str(self.test_file),
            "-k", "TestPerformanceWithSecurity or TestSecurityBenchmarks",
            "--tb=short"
        ]
        
        if verbose:
            cmd.extend(["-v", "-s"])
        
        return subprocess.run(cmd, cwd=self.project_root).returncode
    
    def run_integration_tests(self, verbose: bool = False) -> int:
        """Run integration tests."""
        logger.info("Running security integration tests...")
        
        cmd = [
            sys.executable, "-m", "pytest",
            str(self.test_file),
            "-k", "TestSecurityIntegration",
            "--tb=short"
        ]
        
        if verbose:
            cmd.extend(["-v", "-s"])
        
        return subprocess.run(cmd, cwd=self.project_root).returncode
    
    def run_error_handling_tests(self, verbose: bool = False) -> int:
        """Run error handling tests."""
        logger.info("Running error handling tests...")
        
        cmd = [
            sys.executable, "-m", "pytest", 
            str(self.test_file),
            "-k", "TestErrorHandling",
            "--tb=short"
        ]
        
        if verbose:
            cmd.extend(["-v", "-s"])
        
        return subprocess.run(cmd, cwd=self.project_root).returncode
    
    def run_all_tests(self, verbose: bool = False, skip_redis: bool = False) -> int:
        """Run all Phase 5 tests."""
        logger.info("Running ALL Phase 5 security integration tests...")
        
        cmd = [
            sys.executable, "-m", "pytest",
            str(self.test_file),
            "--tb=short"
        ]
        
        if skip_redis:
            # Skip Redis tests
            redis_skip_expr = "not (" + " or ".join(self.redis_required_tests) + ")"
            cmd.extend(["-k", redis_skip_expr])
        
        if verbose:
            cmd.extend(["-v", "-s"])
        
        return subprocess.run(cmd, cwd=self.project_root).returncode
    
    def run_with_coverage(self, test_type: str = "all", verbose: bool = False) -> int:
        """Run tests with coverage reporting."""
        logger.info(f"Running {test_type} tests with coverage...")
        
        cmd = [
            sys.executable, "-m", "pytest",
            str(self.test_file),
            "--cov=auth",
            "--cov=cache", 
            "--cov=security",
            "--cov-report=html:htmlcov",
            "--cov-report=term-missing",
            "--tb=short"
        ]
        
        # Add test-specific filters
        if test_type == "oauth":
            cmd.extend(["-k", "TestOAuth2Authentication"])
        elif test_type == "cache":
            cmd.extend(["-k", "TestCaching"])
        elif test_type == "security":
            cmd.extend(["-k", "TestInputValidation or TestAccessControl or TestIPFiltering"])
        # "all" runs everything
        
        if verbose:
            cmd.extend(["-v", "-s"])
        
        result = subprocess.run(cmd, cwd=self.project_root).returncode
        
        if result == 0:
            logger.info("Coverage report generated in htmlcov/index.html")
        
        return result
    
    def run_benchmarks(self, verbose: bool = False) -> int:
        """Run performance benchmarks."""
        logger.info("Running performance benchmarks...")
        
        cmd = [
            sys.executable, "-m", "pytest",
            str(self.test_file),
            "--benchmark-only",
            "--benchmark-sort=mean",
            "--benchmark-columns=mean,stddev,ops,rounds",
            "-m", "benchmark"
        ]
        
        if verbose:
            cmd.extend(["-v", "-s"])
        
        return subprocess.run(cmd, cwd=self.project_root).returncode


def main():
    """Main test runner entry point."""
    parser = argparse.ArgumentParser(
        description="Phase 5 Security Integration Test Runner",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Test Categories:
  oauth       - OAuth 2.1 authentication tests
  cache       - Caching system tests (Redis + Memory)
  rate-limit  - Rate limiting tests
  security    - Security control tests (validation, access control, IP filtering)
  mcp         - MCP server security tests
  performance - Performance and load tests
  integration - End-to-end integration tests
  errors      - Error handling tests
  all         - All tests (default)
  
Examples:
  python run_phase5_tests.py oauth -v
  python run_phase5_tests.py cache --skip-redis
  python run_phase5_tests.py all --coverage
  python run_phase5_tests.py --benchmarks
        """
    )
    
    parser.add_argument(
        "test_type",
        nargs="?",
        default="all",
        choices=["oauth", "cache", "rate-limit", "security", "mcp", "performance", "integration", "errors", "all"],
        help="Type of tests to run (default: all)"
    )
    
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Verbose test output"
    )
    
    parser.add_argument(
        "--skip-redis",
        action="store_true",
        help="Skip tests that require Redis"
    )
    
    parser.add_argument(
        "--coverage",
        action="store_true",
        help="Run tests with coverage reporting"
    )
    
    parser.add_argument(
        "--benchmarks",
        action="store_true",
        help="Run performance benchmarks only"
    )
    
    parser.add_argument(
        "--check-deps",
        action="store_true",
        help="Check dependencies and exit"
    )
    
    args = parser.parse_args()
    
    runner = Phase5TestRunner()
    
    # Check dependencies
    if args.check_deps:
        deps_ok = runner.check_dependencies()
        redis_ok = runner.check_redis_availability()
        
        print(f"Dependencies: {'✓' if deps_ok else '✗'}")
        print(f"Redis: {'✓' if redis_ok else '✗'}")
        
        sys.exit(0 if deps_ok else 1)
    
    if not runner.check_dependencies():
        sys.exit(1)
    
    # Check Redis availability
    redis_available = runner.check_redis_availability()
    if not redis_available and not args.skip_redis:
        logger.warning("Redis not available. Consider using --skip-redis to skip Redis tests")
    
    # Run benchmarks
    if args.benchmarks:
        return runner.run_benchmarks(args.verbose)
    
    # Run with coverage
    if args.coverage:
        return runner.run_with_coverage(args.test_type, args.verbose)
    
    # Run specific test types
    test_runners = {
        "oauth": runner.run_oauth_tests,
        "cache": lambda v: runner.run_caching_tests(v, args.skip_redis or not redis_available),
        "rate-limit": runner.run_rate_limiting_tests,
        "security": runner.run_security_tests,
        "mcp": runner.run_mcp_security_tests,
        "performance": runner.run_performance_tests,
        "integration": runner.run_integration_tests,
        "errors": runner.run_error_handling_tests,
        "all": lambda v: runner.run_all_tests(v, args.skip_redis or not redis_available)
    }
    
    test_func = test_runners.get(args.test_type)
    if not test_func:
        logger.error(f"Unknown test type: {args.test_type}")
        sys.exit(1)
    
    start_time = time.time()
    result = test_func(args.verbose)
    duration = time.time() - start_time
    
    logger.info(f"Tests completed in {duration:.2f} seconds")
    
    if result == 0:
        logger.info("✓ All tests passed!")
    else:
        logger.error("✗ Some tests failed")
    
    sys.exit(result)


if __name__ == "__main__":
    main()