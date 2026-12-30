"""Render and atomically create a private systemd user service unit."""

from pathlib import Path
import sys

from .setup_config import _absolute_path, _ensure_private_directory, write_new_file


def _reject_line_breaks(value: str) -> None:
    """Reject line breaks that could inject additional systemd directives."""
    if "\n" in value or "\r" in value:
        raise ValueError("Service path contains a line break")


def _quote(value: str) -> str:
    """Quote one systemd value and escape its command-line metacharacters."""
    _reject_line_breaks(value)
    escaped = value.replace("\\", "\\\\")
    escaped = escaped.replace('"', '\\"')
    escaped = escaped.replace("%", "%%")
    escaped = escaped.replace("$", "$$")
    return f'"{escaped}"'


def _escape_working_directory(value: str) -> str:
    """Escape percent signs without quoting a systemd working directory."""
    _reject_line_breaks(value)
    return value.replace("%", "%%")


def render_service_unit(config_path: Path, package_dir: Path) -> str:
    """Render a service that runs the package without installation."""
    return (
        "[Unit]\n"
        "Description=HomeBotManager server\n"
        "After=network.target\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        f"ExecStart={_quote(sys.executable)} -m homebotmanager serve --config {_quote(str(config_path))}\n"
        f"WorkingDirectory={_escape_working_directory(str(package_dir.parent))}\n"
        "Restart=on-failure\n"
        "KillMode=process\n"
        "UMask=0077\n"
        "NoNewPrivileges=yes\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def create_service_unit(config_path: Path) -> Path:
    """Create the default user unit without replacing an existing file."""
    config_path = _absolute_path(config_path)
    service_path = _absolute_path(Path("~/.config/systemd/user/homebotmanager.service"))
    package_dir = Path(__file__).resolve().parent
    unit = render_service_unit(config_path, package_dir)
    _ensure_private_directory(service_path.parent)
    write_new_file(service_path, unit, 0o600)
    return service_path
