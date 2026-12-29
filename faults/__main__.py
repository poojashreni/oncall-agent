"""uv run python -m faults list | status | break NAME | restore"""

import argparse
import sys

from faults.cases import CASES
from faults.cluster import is_healthy, probe
from faults.runner import FaultError, break_shop, restore_shop


def main() -> int:
    parser = argparse.ArgumentParser(prog="faults", description="Break and restore the demo shop.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="show the faults")
    commands.add_parser("status", help="look at the shop as a customer")
    commands.add_parser("break", help="plant one fault").add_argument("name", choices=CASES)
    commands.add_parser("restore", help="repair everything")
    args = parser.parse_args()
    try:
        if args.command == "list":
            for case in CASES.values():
                print(f"{case.name:16} {case.service:9} {case.cause}")
        elif args.command == "status":
            print("healthy" if is_healthy() else "NOT healthy", probe())
        elif args.command == "break":
            print("customers now see:", break_shop(CASES[args.name]))
        else:
            restore_shop()
            print("the shop is healthy again")
    except (FaultError, RuntimeError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
