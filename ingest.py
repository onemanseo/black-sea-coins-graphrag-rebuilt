"""Import a local catalogue export into the configured private Neo4j database."""
from __future__ import annotations

import argparse
import collections
import sys

from graph_store import create_driver, import_coins, load_numista_json
from settings import load_settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("json_path", nargs="?", default="data/coins.json")
    parser.add_argument("--dry-run", action="store_true", help="validate and summarize only; do not connect to Neo4j")
    parser.add_argument("--confirm-private-personal-use", action="store_true", help="confirm this import is for your private personal project and is not public redistribution")
    parser.add_argument("--batch-size", type=int, default=50)
    args = parser.parse_args(argv)

    try:
        coins = load_numista_json(args.json_path)
    except (OSError, ValueError) as exc:
        print(f"Cannot load catalogue: {exc}", file=sys.stderr)
        return 2
    if not coins:
        print("Catalogue is empty; nothing to import.", file=sys.stderr)
        return 2
    issuers = collections.Counter(c["issuer_name"] or "Unknown" for c in coins)
    print(f"Validated {len(coins)} unique coin records.")
    print("Issuers: " + ", ".join(f"{name} ({count})" for name, count in sorted(issuers.items())))
    if args.dry_run:
        print("Dry run complete; Neo4j was not contacted.")
        return 0
    if not args.confirm_private_personal_use:
        print("Refusing database writes without --confirm-private-personal-use.", file=sys.stderr)
        return 2
    if args.batch_size < 1 or args.batch_size > 500:
        print("--batch-size must be between 1 and 500.", file=sys.stderr)
        return 2

    settings = load_settings()
    if not settings.graph_ready:
        print("Missing Neo4j settings: " + ", ".join(settings.missing_graph), file=sys.stderr)
        return 2
    driver = None
    try:
        driver = create_driver(settings.neo4j_uri, settings.neo4j_username, settings.neo4j_password)
        total = import_coins(driver, coins, settings.neo4j_database, batch_size=args.batch_size)
        print(f"Imported/updated {total} records in database '{settings.neo4j_database}'.")
        return 0
    except Exception as exc:
        print(f"Neo4j import failed ({type(exc).__name__}). Check URI, user, database, network access, and Aura status; credentials were not printed.", file=sys.stderr)
        return 1
    finally:
        if driver is not None:
            driver.close()


if __name__ == "__main__":
    raise SystemExit(main())
