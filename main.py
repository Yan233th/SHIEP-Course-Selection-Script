import argparse
import asyncio
import sys

from shiep import cli


def main(argv):
    parser = argparse.ArgumentParser(description="Course selection and inquiry", allow_abbrev=False)
    commands = parser.add_mutually_exclusive_group(required=True)
    commands.add_argument("--web", action="store_true", help="Serve the Web UI on 127.0.0.1")
    commands.add_argument("--start", action="store_true", help="Select courses for all configured users")
    commands.add_argument("--inquire", action="store_true", help="Find courses and export CSV")
    commands.add_argument("--validate", action="store_true", help="Check account cookies")
    commands.add_argument("--check", action="store_true", help="Check course availability")
    parser.add_argument("--port", type=int, help="Loopback port for --web (default 8765)")
    parser.add_argument(
        "--endless", action="store_true", help="With --start, retry full courses and temporary errors indefinitely"
    )
    if not argv:
        parser.print_help()
        return
    args = parser.parse_args(argv)
    if not args.web and args.port is not None:
        parser.error("--port requires --web")
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    if args.endless and not args.start:
        parser.error("--endless requires --start")

    if args.web:
        from shiep.webui.app import serve

        serve(port=args.port or 8765)
    elif args.start:
        asyncio.run(cli.start(endless=args.endless))
    elif args.inquire:
        asyncio.run(cli.inquire())
    elif args.validate:
        asyncio.run(cli.validate())
    elif args.check:
        asyncio.run(cli.check())


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except KeyboardInterrupt:
        print("\nProgram interrupted by user.")
