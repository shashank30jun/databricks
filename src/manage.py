"""Multi-utility to list and delete Unity Catalog resources and workspace files.

Uses the Databricks SDK (WorkspaceClient) — works from a notebook (%run) or
locally with workspace authentication configured.

From a notebook cell (after %run ./manage.py, or from another module):
    run("list catalogs")
    run("list schemas --catalog phantom")
    run("list volumes --catalog phantom --schema bronze")
    run("list tables --catalog phantom --schema bronze")
    run("list files --path /Users/me/project/folder")
    run("delete catalog phantom")                      # refuses if not empty, unless --force
    run("delete catalog --all --force")                # every catalog defined in src/infra.py
    run("delete schema phantom.bronze")                  # refuses if not empty, unless --force
    run("delete volume phantom.bronze.landing")
    run("delete tables --catalog phantom --schema bronze --names a,b")   # selected tables
    run("delete tables --catalog phantom --schema bronze --all")          # all tables in schema
    run("delete file /Users/me/project/old_folder --recursive")          # PERMANENT!

Locally:
    python src/manage.py list catalogs
    python src/manage.py delete tables --catalog phantom --schema bronze --all

Safety: every delete prints exactly what will be removed and asks you to type
YES, unless --yes is passed. Catalog/schema deletes are non-cascade by default
and fail if children exist; pass --force to delete recursively.
"""

from __future__ import annotations

import argparse
import sys

from databricks.sdk import WorkspaceClient

_client: WorkspaceClient | None = None


def client() -> WorkspaceClient:
    global _client
    if _client is None:
        _client = WorkspaceClient()
    return _client


# ── list commands ─────────────────────────────────────────────────────────


def list_catalogs(args) -> None:
    for c in client().catalogs.list():
        print(c.name)


def list_schemas(args) -> None:
    for s in client().schemas.list(catalog_name=args.catalog):
        print(f"{args.catalog}.{s.name}")


def list_volumes(args) -> None:
    for v in client().volumes.list(catalog_name=args.catalog, schema_name=args.schema):
        print(v.full_name)


def list_tables(args) -> None:
    for t in client().tables.list(catalog_name=args.catalog, schema_name=args.schema):
        print(t.full_name)


def list_files(args) -> None:
    for obj in client().workspace.list(args.path):
        kind = getattr(obj.object_type, "value", obj.object_type) or "?"
        print(f"{kind:<10} {obj.path}")


# ── delete commands ────────────────────────────────────────────────────────


def confirm(items: list[str], args, note: str = "") -> bool:
    print("Will delete:")
    for item in items:
        print(f"  - {item}")
    if note:
        print(f"NOTE: {note}")
    if getattr(args, "yes", False):
        return True
    try:
        answer = input("Type YES to confirm: ").strip()
    except EOFError:
        print("Not confirmed (no interactive input). Re-run with --yes to skip the prompt.")
        return False
    if answer != "YES":
        print("Aborted, nothing deleted.")
        return False
    return True


def _project_catalogs() -> list[str]:
    """Catalog names defined in src/infra.py CONFIG (CATALOGS) — side-effect free."""
    from pathlib import Path

    src = Path(__file__).with_name("infra.py").read_text()
    ns: dict = {"__name__": "_manage_config"}  # keeps infra.py's main() from running
    exec(compile(src, "infra.py", "exec"), ns)
    return list(ns.get("CATALOGS", {}))


def delete_catalog(args) -> None:
    if args.all:
        names = _project_catalogs()
        if not names:
            print("No catalogs defined in src/infra.py, nothing to do.")
            return
    elif not args.name:
        raise SystemExit("error: pass --name X or --all")
    else:
        names = [args.name]
    note = "--force deletes the catalog AND all its children recursively." if args.force else ""
    if not confirm([f"catalog {n}" for n in names], args, note):
        return
    w = client()
    for name in names:
        try:
            w.catalogs.delete(name, force=args.force or None)
            print(f"deleted catalog {name}")
        except Exception as e:
            print(f"could not delete catalog {name}: {str(e)[:100]}")


def delete_schema(args) -> None:
    note = "--force deletes the schema AND all its children recursively." if args.force else ""
    if not confirm([f"schema {args.name}"], args, note):
        return
    client().schemas.delete(args.name, force=args.force or None)
    print(f"deleted schema {args.name}")


def delete_volume(args) -> None:
    if not confirm([f"volume {args.name}"], args):
        return
    client().volumes.delete(args.name)
    print(f"deleted volume {args.name}")


def delete_tables(args) -> None:
    if not args.all and not args.names:
        raise SystemExit("error: specify --names a,b,c or --all")
    w = client()
    if args.all:
        targets = [t.full_name for t in w.tables.list(catalog_name=args.catalog, schema_name=args.schema)]
    else:
        targets = [f"{args.catalog}.{args.schema}.{n.strip()}" for n in args.names.split(",") if n.strip()]
    if not targets:
        print("No matching tables, nothing to do.")
        return
    if not confirm(targets, args):
        return
    for name in targets:
        w.tables.delete(name)
        print(f"deleted {name}")


def delete_file(args) -> None:
    note = "Workspace file deletes are PERMANENT (no Trash); archive first if unsure."
    recursive_note = " --recursive deletes the whole folder tree." if args.recursive else ""
    if not confirm([f"{args.path}{'/ (recursive)' if args.recursive else ''}"], args, note + recursive_note):
        return
    client().workspace.delete(args.path, recursive=args.recursive or None)
    print(f"permanently deleted {args.path}")


# ── CLI wiring ─────────────────────────────────────────────────────────────


def _add_yes(parser) -> None:
    parser.add_argument("--yes", action="store_true", help="skip the typed confirmation")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="manage", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)

    # list <what>
    p_list = sub.add_parser("list", help="list catalogs, schemas, volumes, tables, files")
    list_sub = p_list.add_subparsers(dest="what", required=True)

    p = list_sub.add_parser("catalogs", help="list all catalogs")
    p.set_defaults(func=list_catalogs)

    p = list_sub.add_parser("schemas", help="list schemas in a catalog")
    p.add_argument("--catalog", required=True)
    p.set_defaults(func=list_schemas)

    p = list_sub.add_parser("volumes", help="list volumes in a schema")
    p.add_argument("--catalog", required=True)
    p.add_argument("--schema", required=True)
    p.set_defaults(func=list_volumes)

    p = list_sub.add_parser("tables", help="list tables in a schema")
    p.add_argument("--catalog", required=True)
    p.add_argument("--schema", required=True)
    p.set_defaults(func=list_tables)

    p = list_sub.add_parser("files", help="list objects in a workspace folder")
    p.add_argument("--path", required=True)
    p.set_defaults(func=list_files)

    # delete <what>
    p_del = sub.add_parser("delete", help="delete catalog, schema, volume, tables, file")
    del_sub = p_del.add_subparsers(dest="what", required=True)

    p = del_sub.add_parser("catalog", help="delete a catalog (or --all for every catalog in src/infra.py)")
    p.add_argument("--name", default="", help="catalog name")
    p.add_argument("--all", action="store_true", help="every catalog defined in src/infra.py")
    p.add_argument("--force", action="store_true", help="cascade: delete children too")
    _add_yes(p)
    p.set_defaults(func=delete_catalog)

    p = del_sub.add_parser("schema", help="delete a schema (catalog.schema)")
    p.add_argument("--name", required=True)
    p.add_argument("--force", action="store_true", help="cascade: delete children too")
    _add_yes(p)
    p.set_defaults(func=delete_schema)

    p = del_sub.add_parser("volume", help="delete a volume (catalog.schema.volume)")
    p.add_argument("--name", required=True)
    _add_yes(p)
    p.set_defaults(func=delete_volume)

    p = del_sub.add_parser("tables", help="delete selected or all tables in a schema")
    p.add_argument("--catalog", required=True)
    p.add_argument("--schema", required=True)
    p.add_argument("--names", default="", help="comma-separated table names")
    p.add_argument("--all", action="store_true", help="delete every table in the schema")
    _add_yes(p)
    p.set_defaults(func=delete_tables)

    p = del_sub.add_parser("file", help="PERMANENTLY delete a workspace file/folder")
    p.add_argument("--path", required=True)
    p.add_argument("--recursive", action="store_true", help="delete a folder and all contents")
    _add_yes(p)
    p.set_defaults(func=delete_file)

    return parser


def run(command: str) -> None:
    """Run a manage command from a notebook or code, e.g. run("list catalogs")."""
    args = build_parser().parse_args(command.split())
    args.func(args)


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main(sys.argv[1:])
