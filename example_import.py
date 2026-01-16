"""Example showing how to import and use compare_schemas from verify_schema.py

Run: python example_import.py
"""

from verify_schema import compare_schemas
from dotenv import load_dotenv
import os
import argparse
import json
from pathlib import Path


def _build_db_config_from_env():
    load_dotenv()
    cfg = {
        "host": os.getenv("DB_HOST"),
        "port": os.getenv("DB_PORT"),
        "database": os.getenv("DB_NAME"),
        "user": os.getenv("DB_USER"),
        "password": os.getenv("DB_PASSWORD"),
    }
    return {k: v for k, v in cfg.items() if v is not None}


def _pretty_print_summary(summary: dict):
    try:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    except Exception:
        # Fallback to repr
        print(repr(summary))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Example: import and run compare_schemas")
    parser.add_argument("-f", "--dbml", default="db_diagram.dbml", help="Path to DBML file")
    parser.add_argument("-s", "--schema", default="s0001_cnpj", help="Postgres schema name")
    parser.add_argument("-o", "--out", help="Optional output file path to save JSON summary")
    args = parser.parse_args()

    try:
        db_config = _build_db_config_from_env()

        # Library handles printing/reporting. Keep example minimal and non-verbose.
        _ = compare_schemas(args.dbml, db_schema=args.schema, db_config=db_config)

    except Exception as e:
        print(f"Error running compare_schemas: {e}")
