"""CLI entry for the new-device OneMem connector.

The stdio mode launches one protected connection alias on demand for an MCP
client.  The UI mode opens a fixed loopback setup console.  Neither mode opens
the server database or exposes owner-management operations.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from onemem_connect.connector import (  # noqa: E402
    Connector,
    ConnectorFailure,
    MemoryCredentialStore,
    stdio_bridge,
)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="onemem-connector",
        description="Connect this computer to an existing OneMem HTTPS service.",
    )
    parser.add_argument("--version", action="version", version="OneMem connector 1.1.0")
    sub = parser.add_subparsers(dest="command", required=True)

    stdio = sub.add_parser("stdio", help="Relay restricted MCP messages for one saved connection alias")
    stdio.add_argument("--alias", required=True)
    stdio.add_argument("--profile-dir", type=Path)
    stdio.add_argument("--session-credentials", action="store_true")

    ui = sub.add_parser("ui", help="Open a local setup page for a new computer")
    ui.add_argument("--alias", default="onemem")
    ui.add_argument("--profile-dir", type=Path)
    ui.add_argument("--session-credentials", action="store_true")
    ui.add_argument("--port", type=int, default=0)
    ui.add_argument("--no-open", action="store_true")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    credentials = MemoryCredentialStore() if args.session_credentials else None
    if args.command == "ui" and args.profile_dir is not None and credentials is None:
        # The generated client entry carries only ``--alias`` and therefore
        # always opens the default profile in stdio mode.  An explicit UI
        # profile cannot safely be handed to that process; keep credentials
        # session-only and let the UI state that persistent configuration is
        # unsupported instead of writing an entry that cannot find them.
        credentials = MemoryCredentialStore()
    try:
        if args.command == "stdio":
            connector = Connector.for_connection(
                args.alias,
                profile_dir=args.profile_dir,
                credential_store=credentials,
            )
            return stdio_bridge(connector)
        if not 0 <= args.port <= 65535:
            raise ValueError("端口必须在 0 至 65535 之间。")
        connector = Connector(
            args.alias,
            profile_dir=args.profile_dir,
            credential_store=credentials,
        )
        from onemem_console.client_connect import serve_client_connect
        return serve_client_connect(
            connector,
            port=args.port,
            open_browser=not args.no_open,
        )
    except ConnectorFailure as failure:
        print("OneMem connector: " + failure.message, file=sys.stderr)
        return 1
    except ValueError as failure:
        print("OneMem connector: " + str(failure), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
