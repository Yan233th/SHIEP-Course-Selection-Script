import argparse
import asyncio
import sys

from check_course import check_course
from config_loader import add_courses_directly
from inquire_course_info import inquire_course_info
from main_select_courses import main_select_courses
from verify_cookie_validity import verify_cookie_validity


def main(argv):
    parser = argparse.ArgumentParser(description="Course selection and inquiry", allow_abbrev=False)
    commands = parser.add_mutually_exclusive_group(required=True)
    commands.add_argument("--web", action="store_true", help="Serve the Web UI on 127.0.0.1")
    commands.add_argument("--start", action="store_true", help="Select courses for all configured users")
    commands.add_argument("--inquire", action="store_true", help="Find courses and export CSV")
    commands.add_argument("--add", action="store_true", help="Add known course IDs to config.toml")
    commands.add_argument("--validate", action="store_true", help="Check account cookies")
    commands.add_argument("--check", action="store_true", help="Check course availability")
    parser.add_argument("--demo", action="store_true", help="Use an isolated local registrar with --web")
    parser.add_argument("--port", type=int, help="Loopback port for --web (default 8765)")
    parser.add_argument(
        "--endless", action="store_true", help="Wait for opening and retry full courses with --start"
    )
    if not argv:
        parser.print_help()
        return
    args = parser.parse_args(argv)
    if not args.web and (args.demo or args.port is not None):
        parser.error("--demo and --port require --web")
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    if args.endless and not args.start:
        parser.error("--endless requires --start")

    if args.web:
        from webui import serve

        serve(demo=args.demo, port=args.port or 8765)
    elif args.start:
        asyncio.run(main_select_courses(endless=args.endless))
    elif args.inquire:
        asyncio.run(inquire_course_info())
    elif args.add:
        add_courses_directly()
    elif args.validate:
        asyncio.run(verify_cookie_validity())
    elif args.check:
        asyncio.run(check_course())


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except KeyboardInterrupt:
        print("\nProgram interrupted by user.")
