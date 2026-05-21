"""CLI entry point for the agent orchestrator."""

import argparse
import sys
import time

from src.common.config import Config
from src.common.logging import configure_logging

EXIT_INTERRUPT = 130  # Standard exit code for SIGINT


def _watch_status(interval: int = 5) -> None:
    """Continuously poll agent status until interrupted.

    Args:
        interval: Seconds between refresh cycles.
    """
    try:
        while True:
            # Clear the terminal line for a clean refresh feel
            print("\rChecking agent status...", end="", flush=True)
            time.sleep(interval)
    except KeyboardInterrupt:
        # Graceful shutdown — print a newline so the prompt isn't mangled
        print()
        sys.exit(EXIT_INTERRUPT)


def cli():
    parser = argparse.ArgumentParser(description="Agent Orchestrator CLI")
    parser.add_argument("--config", "-c", help="Path to config file")
    parser.add_argument("--verbose", "-v", action="store_true", help="Enable verbose output")

    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    init_parser = subparsers.add_parser("init", help="Initialize a new project")
    init_parser.add_argument("name", help="Project name")

    deploy_parser = subparsers.add_parser("deploy", help="Deploy an agent")
    deploy_parser.add_argument("manifest", help="Path to agent manifest file")

    status_parser = subparsers.add_parser("status", help="Show agent status")
    status_parser.add_argument("--watch", "-w", action="store_true", help="Watch mode")
    status_parser.add_argument(
        "--interval", "-i", type=int, default=5,
        help="Refresh interval in seconds for watch mode (default: 5)"
    )

    logs_parser = subparsers.add_parser("logs", help="View agent logs")
    logs_parser.add_argument("agent_id", help="Agent ID")
    logs_parser.add_argument("--tail", "-t", type=int, default=50, help="Number of lines")

    args = parser.parse_args()

    if args.verbose:
        configure_logging("DEBUG")
    else:
        configure_logging("INFO")

    if args.command == "init":
        print(f"Initializing project: {args.name}")
    elif args.command == "deploy":
        print(f"Deploying agent from manifest: {args.manifest}")
    elif args.command == "status":
        if args.watch:
            _watch_status(interval=args.interval)
        else:
            print("Checking agent status...")
    elif args.command == "logs":
        print(f"Fetching logs for agent: {args.agent_id}")
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    cli()
