#!/usr/bin/env python3
"""
Schema Verification Script
Compares DBML schema definition with actual PostgreSQL database schema
and reports any differences.
"""

import os
import re
from collections import defaultdict

import psycopg2
from colorama import Fore, Style, init
from dotenv import load_dotenv
from psycopg2 import sql

# Initialize colorama
init(autoreset=True)

# Load environment variables
load_dotenv()


class DBMLParser:
    """Parse DBML file to extract schema information"""

    def __init__(self, dbml_file):
        self.dbml_file = dbml_file
        self.tables = {}

    def parse(self):
        """Parse DBML file and extract table definitions"""
        with open(self.dbml_file, "r", encoding="utf-8") as f:
            content = f.read()

        # Extract all table definitions
        table_pattern = r"Table\s+(\w+)\s*\{([^}]+)\}"

        for match in re.finditer(table_pattern, content, re.DOTALL):
            table_name = match.group(1)
            table_body = match.group(2)

            columns = self._parse_columns(table_body)
            self.tables[table_name] = columns

        return self.tables

    def _parse_columns(self, table_body):
        """Parse column definitions from table body"""
        columns = {}

        # Split by lines and process each column
        lines = table_body.strip().split("\n")

        for line in lines:
            line = line.strip()

            # Skip empty lines and comments
            if (
                not line
                or line.startswith("/*")
                or line.startswith("*/")
                or line.startswith("//")
            ):
                continue

            # Skip lines that are just closing comments
            if line == "*/":
                continue

            # Parse column definition
            # Format: column_name data_type [constraints]
            col_match = re.match(r"(\w+)\s+([\w\[\]\(\)]+)(\s+\[.*?\])?", line)

            if col_match:
                col_name = col_match.group(1)
                data_type = col_match.group(2)
                constraints_str = col_match.group(3) or ""

                # Parse constraints
                constraints = {
                    "pk": "pk" in constraints_str,
                    "unique": "unique" in constraints_str,
                    "not_null": "not null" in constraints_str,
                    "ref": None,
                }

                # Extract foreign key reference
                ref_match = re.search(r"ref:\s*>?\s*([\w\.]+)", constraints_str)
                if ref_match:
                    constraints["ref"] = ref_match.group(1)

                columns[col_name] = {"type": data_type, "constraints": constraints}

        return columns


class PostgreSQLSchema:
    """Query and extract PostgreSQL database schema"""

    def __init__(self, schema: str = "", db_config: dict | None = None, quiet: bool = False):
        self.connection = None
        self.tables = {}
        self.schema = schema
        self.quiet = quiet
        self.db_config = db_config or {
            "host": os.getenv("DB_HOST", "localhost"),
            "port": os.getenv("DB_PORT", "5432"),
            "database": os.getenv("DB_NAME", "database"),
            "user": os.getenv("DB_USER", "postgres"),
            "password": os.getenv("DB_PASSWORD", "123456"),
        }

    def connect(self):
        """Connect to PostgreSQL database using `self.db_config`"""
        try:
            self.connection = psycopg2.connect(**self.db_config)
            if not self.quiet:
                print(f"{Fore.GREEN}✓ Connected to PostgreSQL database")
            return True
        except Exception as e:
            if not self.quiet:
                print(f"{Fore.RED}✗ Failed to connect to database: {e}")
            return False

    def get_schema(self):
        """Extract complete schema from PostgreSQL"""
        if not self.connection:
            return None

        cursor = self.connection.cursor()

        # Get all user tables (excluding system tables)
        cursor.execute(sql.SQL(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = %s
            AND table_type = 'BASE TABLE'
            ORDER BY table_name
            """
        ), (self.schema,))

        table_names = [row[0] for row in cursor.fetchall()]

        for table_name in table_names:
            self.tables[table_name] = self._get_table_columns(cursor, table_name)

        cursor.close()
        return self.tables

    def _get_table_columns(self, cursor, table_name):
        """Get column information for a specific table"""
        columns = {}

        # Get column information
        cursor.execute(
            sql.SQL(
                """
                SELECT
                    c.column_name,
                    c.data_type,
                    c.character_maximum_length,
                    c.is_nullable,
                    c.column_default,
                    c.udt_name
                FROM information_schema.columns c
                WHERE c.table_schema = %s
                AND c.table_name = %s
                ORDER BY c.ordinal_position
                """
            ),
            (self.schema, table_name),
        )

        for row in cursor.fetchall():
            col_name, data_type, max_length, is_nullable, default, udt_name = row

            # Format data type
            if data_type == "character":
                formatted_type = f"char({max_length})" if max_length else "char"
            elif data_type == "character varying":
                formatted_type = f"varchar({max_length})" if max_length else "varchar"
            elif data_type == "USER-DEFINED":
                formatted_type = udt_name
            else:
                formatted_type = data_type

            columns[col_name] = {
                "type": formatted_type,
                "nullable": is_nullable == "YES",
                "default": default,
                "is_pk": False,
                "is_unique": False,
                "is_fk": False,
                "fk_ref": None,
            }

        # Get primary key information
        cursor.execute(
            sql.SQL(
                """
            SELECT kcu.column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
                ON tc.constraint_name = kcu.constraint_name
                AND tc.table_schema = kcu.table_schema
            WHERE tc.table_schema = %s
            AND tc.table_name = %s
            AND tc.constraint_type = 'PRIMARY KEY'
        """
            ),
            (self.schema, table_name),
        )

        for row in cursor.fetchall():
            col_name = row[0]
            if col_name in columns:
                columns[col_name]["is_pk"] = True

        # Get unique constraints
        cursor.execute(
            sql.SQL(
                """
            SELECT kcu.column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
                ON tc.constraint_name = kcu.constraint_name
                AND tc.table_schema = kcu.table_schema
            WHERE tc.table_schema = %s
            AND tc.table_name = %s
            AND tc.constraint_type = 'UNIQUE'
        """
            ),
            (self.schema, table_name),
        )

        for row in cursor.fetchall():
            col_name = row[0]
            if col_name in columns:
                columns[col_name]["is_unique"] = True

        # Get foreign key information
        cursor.execute(
            sql.SQL(
                """
            SELECT
                kcu.column_name,
                ccu.table_name AS foreign_table_name,
                ccu.column_name AS foreign_column_name
            FROM information_schema.table_constraints AS tc
            JOIN information_schema.key_column_usage AS kcu
                ON tc.constraint_name = kcu.constraint_name
                AND tc.table_schema = kcu.table_schema
            JOIN information_schema.constraint_column_usage AS ccu
                ON ccu.constraint_name = tc.constraint_name
                AND ccu.table_schema = tc.table_schema
            WHERE tc.constraint_type = 'FOREIGN KEY'
            AND tc.table_schema = %s
            AND tc.table_name = %s
        """
            ),
            (self.schema, table_name),
        )

        for row in cursor.fetchall():
            col_name, ref_table, ref_col = row
            if col_name in columns:
                columns[col_name]["is_fk"] = True
                columns[col_name]["fk_ref"] = f"{ref_table}.{ref_col}"

        return columns

    def close(self):
        """Close database connection"""
        if self.connection:
            self.connection.close()


class SchemaComparator:
    """Compare DBML schema with PostgreSQL schema"""

    def __init__(self, dbml_tables, db_tables, quiet: bool = False):
        self.dbml_tables = dbml_tables
        self.db_tables = db_tables
        self.differences = []
        self.quiet = quiet

        # Create case-insensitive mappings
        self.dbml_tables_lower = {k.lower(): k for k in dbml_tables.keys()}
        self.db_tables_lower = {k.lower(): k for k in db_tables.keys()}

    def compare(self):
        """Perform comparison and collect differences"""
        self._compare_tables()
        return self.differences

    def _compare_tables(self):
        """Compare tables between DBML and database (case-insensitive)"""
        dbml_table_names_lower = set(self.dbml_tables_lower.keys())
        db_table_names_lower = set(self.db_tables_lower.keys())

        # Tables in DBML but not in database (case-insensitive)
        missing_in_db = dbml_table_names_lower - db_table_names_lower
        for table_lower in missing_in_db:
            table = self.dbml_tables_lower[table_lower]
            self.differences.append(
                {
                    "type": "missing_table_in_db",
                    "table": table,
                    "message": f"Table {table} defined in DBML but not found in database",
                }
            )

        # Tables in database but not in DBML (case-insensitive)
        missing_in_dbml = db_table_names_lower - dbml_table_names_lower
        for table_lower in missing_in_dbml:
            table = self.db_tables_lower[table_lower]
            self.differences.append(
                {
                    "type": "extra_table_in_db",
                    "table": table,
                    "message": f"Table {table} exists in database but not defined in DBML",
                }
            )

        # Compare common tables (case-insensitive)
        common_tables_lower = dbml_table_names_lower & db_table_names_lower
        for table_lower in common_tables_lower:
            dbml_table_name = self.dbml_tables_lower[table_lower]
            db_table_name = self.db_tables_lower[table_lower]
            self._compare_columns(dbml_table_name, db_table_name)

    def _compare_columns(self, dbml_table_name, db_table_name):
        """Compare columns of a specific table (case-insensitive)"""
        dbml_cols = self.dbml_tables[dbml_table_name]
        db_cols = self.db_tables[db_table_name]

        # Create case-insensitive mappings for columns
        dbml_cols_lower = {k.lower(): k for k in dbml_cols.keys()}
        db_cols_lower = {k.lower(): k for k in db_cols.keys()}

        dbml_cols_names_lower = set(dbml_cols_lower.keys())
        db_cols_names_lower = set(db_cols_lower.keys())

        # Columns in DBML but not in database (case-insensitive)
        missing_in_db = dbml_cols_names_lower - db_cols_names_lower
        for col_lower in missing_in_db:
            col = dbml_cols_lower[col_lower]
            self.differences.append(
                {
                    "type": "missing_column_in_db",
                    "table": dbml_table_name,
                    "column": col,
                    "message": f"Column {dbml_table_name}.{col} defined in DBML but not found in database",
                }
            )

        # Columns in database but not in DBML (case-insensitive)
        missing_in_dbml = db_cols_names_lower - dbml_cols_names_lower
        for col_lower in missing_in_dbml:
            col = db_cols_lower[col_lower]
            self.differences.append(
                {
                    "type": "extra_column_in_db",
                    "table": db_table_name,
                    "column": col,
                    "message": f"Column {db_table_name}.{col} exists in database but not defined in DBML",
                }
            )

        # Compare common columns (case-insensitive)
        common_cols_lower = dbml_cols_names_lower & db_cols_names_lower
        for col_lower in common_cols_lower:
            dbml_col_name = dbml_cols_lower[col_lower]
            db_col_name = db_cols_lower[col_lower]
            self._compare_column_properties(
                dbml_table_name, db_table_name, dbml_col_name, db_col_name
            )

    def _normalize_type(self, type_str):
        """Normalize data type for comparison"""
        type_str = type_str.lower().strip()

        # Handle array types
        if "[]" in type_str:
            base_type = type_str.replace("[]", "").strip()
            return f"{base_type}[]"

        # Common type mappings
        type_mapping = {
            "character": "char",
            "character varying": "varchar",
            "integer": "int",
            "bigint": "bigint",
            "boolean": "bool",
            "timestamp without time zone": "timestamp",
            "timestamp with time zone": "timestamptz",
            "double precision": "float",
        }

        for db_type, normalized in type_mapping.items():
            if type_str.startswith(db_type):
                return type_str.replace(db_type, normalized)

        return type_str

    def _compare_column_properties(
        self, dbml_table_name, db_table_name, dbml_col_name, db_col_name
    ):
        """Compare properties of a specific column"""
        dbml_col = self.dbml_tables[dbml_table_name][dbml_col_name]
        db_col = self.db_tables[db_table_name][db_col_name]

        # Compare data types
        dbml_type = self._normalize_type(dbml_col["type"])
        db_type = self._normalize_type(db_col["type"])

        if dbml_type != db_type:
            self.differences.append(
                {
                    "type": "type_mismatch",
                    "table": dbml_table_name,
                    "column": dbml_col_name,
                    "dbml_value": dbml_col["type"],
                    "db_value": db_col["type"],
                    "message": f'Type mismatch in {dbml_table_name}.{dbml_col_name}: DBML has "{dbml_col["type"]}", DB has "{db_col["type"]}"',
                }
            )

        # Compare NOT NULL constraint
        dbml_not_null = dbml_col["constraints"]["not_null"]
        db_not_null = not db_col["nullable"]

        if dbml_not_null and db_col["nullable"]:
            self.differences.append(
                {
                    "type": "constraint_mismatch",
                    "table": dbml_table_name,
                    "column": dbml_col_name,
                    "constraint": "NOT NULL",
                    "message": f"{dbml_table_name}.{dbml_col_name} is NOT NULL in DBML but nullable in database",
                }
            )

        # Compare PRIMARY KEY constraint
        dbml_pk = dbml_col["constraints"]["pk"]
        db_pk = db_col["is_pk"]

        if dbml_pk != db_pk:
            self.differences.append(
                {
                    "type": "constraint_mismatch",
                    "table": dbml_table_name,
                    "column": dbml_col_name,
                    "constraint": "PRIMARY KEY",
                    "dbml_value": dbml_pk,
                    "db_value": db_pk,
                    "message": f"PRIMARY KEY mismatch in {dbml_table_name}.{dbml_col_name}: DBML has {dbml_pk}, DB has {db_pk}",
                }
            )

        # Compare UNIQUE constraint
        dbml_unique = dbml_col["constraints"]["unique"]
        db_unique = db_col["is_unique"]

        if dbml_unique != db_unique:
            self.differences.append(
                {
                    "type": "constraint_mismatch",
                    "table": dbml_table_name,
                    "column": dbml_col_name,
                    "constraint": "UNIQUE",
                    "dbml_value": dbml_unique,
                    "db_value": db_unique,
                    "message": f"UNIQUE constraint mismatch in {dbml_table_name}.{dbml_col_name}: DBML has {dbml_unique}, DB has {db_unique}",
                }
            )

    def print_report(self):
        """Print a formatted report of all differences"""
        if self.quiet:
            return

        if not self.differences:
            print(f"\n{Fore.GREEN}{'=' * 70}")
            print(f"{Fore.GREEN}✓ Schema verification complete: NO DIFFERENCES FOUND!")
            print(f"{Fore.GREEN}{'=' * 70}\n")
            return

        print(f"\n{Fore.YELLOW}{'=' * 70}")
        print(
            f"{Fore.YELLOW}⚠ Schema verification complete: {len(self.differences)} DIFFERENCE(S) FOUND"
        )
        print(f"{Fore.YELLOW}{'=' * 70}\n")

        # Group differences by type
        grouped = defaultdict(list)
        for diff in self.differences:
            grouped[diff["type"]].append(diff)

        # Print each group
        for diff_type, diffs in grouped.items():
            print(f"\n{Fore.CYAN}{diff_type.upper().replace('_', ' ')} ({len(diffs)}):")
            print(f"{Fore.CYAN}{'-' * 70}")

            for diff in diffs:
                if diff_type == "missing_table_in_db":
                    print(f"{Fore.RED}  ✗ {diff['message']}")
                elif diff_type == "extra_table_in_db":
                    print(f"{Fore.YELLOW}  ⚠ {diff['message']}")
                elif diff_type == "missing_column_in_db":
                    print(f"{Fore.RED}  ✗ {diff['message']}")
                elif diff_type == "extra_column_in_db":
                    print(f"{Fore.YELLOW}  ⚠ {diff['message']}")
                elif diff_type == "type_mismatch":
                    print(f"{Fore.MAGENTA}  ⚠ {diff['message']}")
                elif diff_type == "constraint_mismatch":
                    print(f"{Fore.MAGENTA}  ⚠ {diff['message']}")
                else:
                    print(f"{Fore.WHITE}  • {diff['message']}")

        print(f"\n{Fore.YELLOW}{'=' * 70}\n")


def main(argv=None):
    """Main execution function with CLI.

    CLI options:
      -f/--dbml    : path to DBML file (default: db_diagram.dbml)
      -s/--schema  : database schema name
      --db-config  : optional JSON string to override db connection config
    """
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Database Schema Verification Tool")
    parser.add_argument("-f", "--dbml", default="db_diagram.dbml", help="Path to DBML file")
    parser.add_argument("-s", "--schema", default="", help="Postgres schema name to inspect")
    parser.add_argument(
        "--db-config",
        help="Optional JSON string with DB connection keys: host,port,database,user,password",
    )
    parser.add_argument("--quiet", action="store_true", help="Suppress console output from library")
    parser.add_argument("--json-out", help="Optional path to save JSON summary")
    parser.add_argument("--json-only", action="store_true", help="Only produce JSON output (suppress text report)")

    args = parser.parse_args(argv)

    db_config = None
    if args.db_config:
        try:
            db_config = json.loads(args.db_config)
        except Exception as e:
            print(f"{Fore.RED}✗ Failed to parse --db-config JSON: {e}")
            return

    print(f"\n{Fore.CYAN}{'=' * 70}")
    print(f"{Fore.CYAN}Database Schema Verification Tool")
    print(f"{Fore.CYAN}{'=' * 70}\n")

    result = compare_schemas(
        args.dbml,
        db_schema=args.schema,
        db_config=db_config,
        quiet=args.quiet,
        json_path=args.json_out,
        json_only=args.json_only,
    )
    return result


if __name__ == "__main__":
    main()


# Public API: compare_schemas
def compare_schemas(
    dbml_path: str,
    db_schema: str = "",
    db_config: dict | None = None,
    quiet: bool = False,
    json_path: str | None = None,
    json_only: bool = False,
):
    """Compare DBML file at `dbml_path` with PostgreSQL `db_schema`.

    Returns a dict with keys: `differences`, `dbml_tables_count`, `db_tables_count`, `db_tables`.
    `db_config` can be provided to override connection parameters.
    """
    if not quiet:
        print(f"\n{Fore.CYAN}Parsing DBML file...")
    dbml_parser = DBMLParser(dbml_path)
    dbml_tables = dbml_parser.parse()
    if not quiet:
        print(f"{Fore.GREEN}✓ Parsed {len(dbml_tables)} tables from DBML")

    if not quiet:
        print(f"\n{Fore.CYAN}Connecting to PostgreSQL database (schema={db_schema})...")
    pg_schema = PostgreSQLSchema(schema=db_schema, db_config=db_config, quiet=quiet)

    if not pg_schema.connect():
        raise RuntimeError("Cannot connect to database with provided configuration")

    if not quiet:
        print(f"{Fore.CYAN}Extracting database schema...")
    db_tables = pg_schema.get_schema()
    if not quiet:
        print(f"{Fore.GREEN}✓ Extracted {len(db_tables)} tables from database")

    if not quiet and not json_only:
        print(f"\n{Fore.CYAN}Comparing schemas...")
    comparator = SchemaComparator(dbml_tables, db_tables, quiet=quiet or json_only)
    differences = comparator.compare()

    # Print report unless suppressed
    comparator.print_report()

    summary = {
        "differences": differences,
        "dbml_tables_count": len(dbml_tables),
        "db_tables_count": len(db_tables),
        "db_tables": db_tables,
    }

    pg_schema.close()
    if not quiet:
        print(f"\n{Fore.GREEN}✓ Database connection closed")

    # Optionally save JSON summary
    if json_path:
        try:
            with open(json_path, "w", encoding="utf-8") as fh:
                json.dump(summary, fh, ensure_ascii=False, indent=2)
            if not quiet:
                print(f"Saved JSON summary to {json_path}")
        except Exception as e:
            if not quiet:
                print(f"Failed to save JSON summary: {e}")

    return summary
