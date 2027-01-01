"""Command-line entry point for the roost server."""

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
import subprocess
import sys

from .app import serve
from .audit import write_audit
from .config import BotConfig, Settings, load_settings
from .decision_check import InvalidDecision, load_verified_decision
from .doctor import check_settings
from .pairing import create_pairing_code
from .service_unit import create_service_unit
from .store import delete_phone
from .setup_config import _absolute_path, next_commands
from .setup_config import NO_READY_BOTS_MESSAGE, SkippedBot, discover_bots, init_config_report


def _add_config_argument(parser: argparse.ArgumentParser) -> None:
    """Add the required configuration path to a PC subcommand."""
    parser.add_argument(
        "--config",
        required=True,
        type=Path,
        help="Path to an absolute TOML configuration file",
    )


def _build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser with all PC subcommands."""
    parser = argparse.ArgumentParser(prog="python -m roost")
    subparsers = parser.add_subparsers(dest="command", required=True)
    init_parser = subparsers.add_parser("init", help="Create an initial configuration")
    init_parser.add_argument("--bots-dir", required=True, type=Path, help="Directory containing bot env files")
    init_parser.add_argument("--state-dir", type=Path, default=Path("~/.local/share/roost"))
    init_parser.add_argument("--config", type=Path, default=Path("~/.config/roost/roost.toml"))
    init_parser.add_argument("--port", type=int, default=8650)
    bots_parser = subparsers.add_parser("bots", help="List ready and skipped bots")
    bots_parser.add_argument("--bots-dir", required=True, type=Path, help="Directory containing bot env files")
    check_parser = subparsers.add_parser("check", help="Check settings and environment")
    _add_config_argument(check_parser)
    service_parser = subparsers.add_parser("service", help="Create a systemd user service")
    _add_config_argument(service_parser)
    serve_parser = subparsers.add_parser("serve", help="Start the roost server")
    _add_config_argument(serve_parser)
    pair_parser = subparsers.add_parser("pair", help="Create a one-time pairing code")
    _add_config_argument(pair_parser)
    revoke_parser = subparsers.add_parser("revoke", help="Revoke a paired phone")
    revoke_parser.add_argument("device_id", help="Phone identifier to revoke")
    _add_config_argument(revoke_parser)
    decision_parser = subparsers.add_parser("decision", help="Read a verified saved decision")
    decision_parser.add_argument("order_id", help="Order identifier to read")
    _add_config_argument(decision_parser)
    return parser


def _audit_cli(state_dir: Path, device_id: str, action: str, target: str) -> bool:
    """Write one CLI request event or report a static, secret-free error."""
    try:
        write_audit(state_dir, device_id, action, target, "requested")
    except OSError:
        print("Audit error", file=sys.stderr)
        return False
    return True


def _decision_command(state_dir: Path, order_id: str) -> int:
    """Print one verified decision or return its documented exit status."""
    try:
        decision = load_verified_decision(state_dir, order_id)
    except InvalidDecision as exc:
        print(f"Decision error: {exc}", file=sys.stderr)
        return 4
    if decision is None:
        return 3
    print(json.dumps(decision, sort_keys=True))
    return 0


def _check_command(config_path: Path) -> int:
    """Print diagnostic lines and return one when any check fails."""
    try:
        settings = load_settings(config_path)
    except ValueError as exc:
        print(f"FAIL Configuration: {exc}")
        return 1
    lines = check_settings(settings, subprocess.run)
    for line in lines:
        print(line)
    return int(any(line.startswith("FAIL") for line in lines))


def _service_command(config_path: Path) -> int:
    """Create a service file and print only the manual next commands."""
    try:
        create_service_unit(config_path)
    except FileExistsError:
        print("Service file already exists", file=sys.stderr)
        return 1
    except (OSError, ValueError):
        print("Service error: cannot create service file", file=sys.stderr)
        return 1
    print("systemctl --user daemon-reload")
    print("systemctl --user enable --now roost")
    return 0


def _print_bot_report(bots: list[BotConfig], skipped: list[SkippedBot], heading: str) -> int:
    """Print a bot report and return one when no ready bot exists."""
    lines = [heading] if bots else []
    lines.extend(
        f"{'Hermes' if bot.name == 'default' and bot.label == 'Hermes' else bot.name}: {bot.port}" for bot in bots
    )
    if skipped:
        lines += ["Skipped bots:"] + [f"{bot.name}: {bot.reason}" for bot in skipped]
    lines += [NO_READY_BOTS_MESSAGE] if not bots else []
    print("\n".join(lines))
    return int(not bots)


def _bots_command(args: argparse.Namespace) -> int:
    """List discovered bots without loading or creating a configuration."""
    bots, skipped = discover_bots(_absolute_path(args.bots_dir))
    return _print_bot_report(bots, skipped, "Ready bots:")


def _init_command(args: argparse.Namespace) -> int:
    """Create initial settings and print secret-free next commands."""
    try:
        config_path, bots, skipped = init_config_report(args.bots_dir, args.state_dir, args.config, args.port)
    except FileExistsError:
        print(f"Configuration file already exists: {args.config}", file=sys.stderr)
        return 1
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Initialization error: {exc}", file=sys.stderr)
        return 1
    if _print_bot_report(bots, skipped, "Found bots:"):
        return 1
    print(f"Configuration: {config_path}")
    print("Next commands:")
    for command in next_commands(config_path):
        print(command)
    return 0


def _run_loaded_command(settings: Settings, args: argparse.Namespace) -> int:
    """Run a command after its configuration has been loaded and validated."""
    if args.command == "service":
        return _service_command(args.config)
    if args.command == "pair":
        if not _audit_cli(settings.state_dir, "cli", "pair", "cli"):
            return 1
        print(create_pairing_code(settings.state_dir))
    elif args.command == "revoke":
        if not _audit_cli(settings.state_dir, args.device_id, "revoke", args.device_id):
            return 1
        delete_phone(settings.state_dir, args.device_id)
    elif args.command == "decision":
        return _decision_command(settings.state_dir, args.order_id)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the requested command and return a process exit status."""
    args = _build_parser().parse_args(argv)
    if args.command == "bots":
        return _bots_command(args)
    args.config = _absolute_path(args.config)
    if args.command == "init":
        return _init_command(args)
    if args.command == "check":
        return _check_command(args.config)
    try:
        settings = load_settings(args.config)
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    if args.command == "serve":
        serve(settings)
        return 0
    return _run_loaded_command(settings, args)


if __name__ == "__main__":
    raise SystemExit(main())
