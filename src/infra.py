"""Generate Unity Catalog bundle resources for the phantom project.

This file is the single source of truth for infra. Edit the CONFIG section
below, run this file, and ONE consolidated YAML per catalog is written into
`infra/<catalog>.yml` with that catalog's schemas, volumes and group grants.
Running in the workspace also creates the missing GROUPS and bootstraps
Default-Storage catalogs (Databricks Free Edition: the UC API cannot create
them, so a SQL-warehouse fallback is used, and such catalogs are kept out of
the bundle YAML). Groups are probed before grants are emitted: on Free
Edition, workspace-local groups cannot hold UC privileges, so ungrantable
groups are skipped (the owner keeps full access by ownership). Switch a
catalog to `"storage": "external"` + storage_root later to have `databricks
bundle deploy` create it instead. Non-catalog
resources (external locations, warehouses) go into platform.yml. Files are
picked up by `include: - infra/*yml`
in databricks.yml and created/updated automatically by `databricks bundle deploy`.

Tables are deliberately NOT defined here: they are created the needful way,
in pipeline/ETL code where the data lands (Auto Loader, MERGE,
CREATE TABLE IF NOT EXISTS, streaming tables), because table schemas evolve
with the pipelines, not with infra.

Run it either way:
  * In a Databricks notebook:  %run ../src/infra.py   (writes via WorkspaceClient)
  * Locally from the repo root: python src/infra.py   (writes files in the repo)
"""

from __future__ import annotations

import json
import os
from pathlib import Path

# ── CONFIG ────────────────────────────────────────────────────────────────
# Add/change resources here only. Keys are resource names; every extra field
# (grants, storage_root, comment, ...) is passed through to the generated
# bundle resource spec as-is:
#   grants:      [{"principal": "<user/group/SP>", "privileges": ["USE_CATALOG", ...]}]
#   permissions: [{"group_name": "<group>", "level": "CAN_MONITOR"}]   (warehouses)

CATALOG = "phantom"

CATALOGS = {
    CATALOG: {
        # "default": Databricks-managed Default Storage (incl. Free Edition) —
        #   bootstrapped by this script, NOT emitted into the bundle YAML.
        # "external": own cloud storage (for later) — set storage_root below and
        #   `bundle deploy` creates the catalog with its grants.
        "storage": "default",
        "comment": "Phantom project catalog",
        # "storage": "external",
        # "storage_root": "s3://my-bucket/phantom/",
        # "grants": [{"principal": "data_engineers", "privileges": ["USE_CATALOG", "USE_SCHEMA"]}],
    },
}

SCHEMAS = {
    "bronze": {"comment": "Raw ingested data"},
    "silver": {"comment": "Cleansed and validated data"},
    "gold": {"comment": "Business-level aggregates"},
    # "silver": {
    #     "comment": "Cleansed and validated data",
    #     "storage_root": "s3://my-bucket/phantom/silver",
    #     "grants": [{"principal": "analysts", "privileges": ["USE_SCHEMA", "SELECT"]}],
    # },
}

VOLUMES = {
    # volume_name: {schema: <schema_name>, comment: ..., grants?: [...], volume_type?: MANAGED|EXTERNAL}
    "landing": {"schema": "bronze", "comment": "Landing area for raw files"},
    "checkpoints": {"schema": "bronze", "comment": "Streaming checkpoints and state"},
}

# External locations need an existing storage credential, e.g.
# EXTERNAL_LOCATIONS = {
#     "phantom_ext": {
#         "url": "abfss://container@account.dfs.core.windows.net",
#         "credential_name": "my_storage_credential",
#         # "grants": [{"principal": "data_engineers", "privileges": ["READ_FILES", "WRITE_FILES"]}],
#     },
# }
EXTERNAL_LOCATIONS: dict[str, dict] = {}

# SQL warehouses created with the infra, e.g.
# WAREHOUSES = {
#     "phantom_wh": {
#         "warehouse_type": "PRO",
#         "cluster_size": "2X-Small",
#         "auto_stop_mins": 5,
#         "enable_serverless_compute": True,
#         "max_num_clusters": 1,
#         # "permissions": [{"group_name": "analysts", "level": "CAN_MONITOR"}],
#         # "tags": {"custom_tags": [{"key": "cost_center", "value": "123"}]},
#     },
# }
WAREHOUSES: dict[str, dict] = {}

# Groups referenced by the generated grants. Running this file in the
# workspace also CREATES any of these groups that don't exist yet, and they
# get the privileges below on the catalog and every schema (DABs cannot
# define groups as bundle resources, so the generator bootstraps them):
GROUPS: dict[str, dict[str, list[str]]] = {
    "phantom_admins": {
        "catalog": ["ALL_PRIVILEGES"],
        "schema": ["ALL_PRIVILEGES"],
    },
    "phantom_engineers": {
        "catalog": ["USE_CATALOG"],
        "schema": ["USE_SCHEMA", "CREATE_TABLE", "CREATE_VOLUME", "READ_VOLUME", "WRITE_VOLUME"],
    },
    "phantom_analysts": {
        "catalog": ["USE_CATALOG"],
        "schema": ["USE_SCHEMA", "SELECT"],
    },
}

# ── CONFIG END ─────────────────────────────────────────────────────────────

IN_WORKSPACE = os.environ.get("DATABRICKS_RUNTIME_VERSION") is not None
WORKSPACE_BUNDLE_ROOT = "/Users/shashank.30jun@gmail.com/dbx/phantom"

try:
    LOCAL_BUNDLE_ROOT = Path(__file__).resolve().parent.parent
except NameError:
    LOCAL_BUNDLE_ROOT = Path(WORKSPACE_BUNDLE_ROOT)


def iter_resources():
    """Yield (resource_type, key, spec) tuples from the CONFIG above."""
    for name, extra in CATALOGS.items():
        yield "catalogs", name, {"name": name, **extra}

    for name, extra in SCHEMAS.items():
        yield "schemas", name, {"name": name, "catalog_name": CATALOG, **extra}

    for name, extra in VOLUMES.items():
        yield "volumes", name, {
            "name": name,
            "catalog_name": CATALOG,
            "schema_name": extra["schema"],
            "volume_type": extra.get("volume_type", "MANAGED"),
            **{k: v for k, v in extra.items() if k not in ("schema", "volume_type")},
        }

    for name, extra in EXTERNAL_LOCATIONS.items():
        yield "external_locations", name, {"name": name, **extra}

    for name, extra in WAREHOUSES.items():
        yield "sql_warehouses", name, {"name": name, **extra}


def _scalar(value) -> str:
    """Render a scalar as plain YAML (unquoted) whenever it is safe to."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value)
    unsafe = (
        not text
        or text != text.strip()
        or any(c in text for c in ":#{}[]'\"&*!|>%@`,")
        or text[0] in "-?,"
        or text.lower() in ("true", "false", "null", "yes", "no", "on", "off", "~")
    )
    return json.dumps(text) if unsafe else text


def dump_yaml(data: dict) -> str:
    """Minimal YAML emitter for mappings/sequences of scalars (no PyYAML needed).

    Lists render as block sequences at the same indent as their key, matching
    the style of hand-written bundle resource files (grants:, privileges:...).
    """

    def render(value, indent: int) -> list[str]:
        pad = "  " * indent
        if isinstance(value, dict):
            lines = []
            for key, val in value.items():
                if isinstance(val, (dict, list)):
                    lines.append(f"{pad}{key}:")
                    lines.extend(render(val, indent + (1 if isinstance(val, dict) else 0)))
                else:
                    lines.append(f"{pad}{key}: {_scalar(val)}")
            return lines
        if isinstance(value, list):
            lines = []
            for item in value:
                if isinstance(item, dict):
                    inner = render(item, indent + 1)
                    lines.append(f"{pad}- {inner[0].lstrip()}")
                    lines.extend(inner[1:])
                else:
                    lines.append(f"{pad}- {_scalar(item)}")
            return lines
        return [f"{pad}{_scalar(value)}"]

    return "\n".join(render(data, 0)) + "\n"


def make_writer():
    """Return write(filename, content) that writes into the bundle's infra/ folder.

    Uses the WorkspaceClient when running inside Databricks, plain files locally.
    """
    if IN_WORKSPACE:
        import io

        from databricks.sdk import WorkspaceClient
        from databricks.sdk.service.workspace import ImportFormat

        client = WorkspaceClient()

        def write(filename: str, content: str):
            path = f"{WORKSPACE_BUNDLE_ROOT}/infra/{filename}"
            client.workspace.upload(
                path, io.BytesIO(content.encode()), format=ImportFormat.AUTO, overwrite=True
            )

    else:

        def write(filename: str, content: str):
            path = LOCAL_BUNDLE_ROOT / "infra" / filename
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)

    return write


def grants_for(level: str) -> list[dict]:
    """Grants entries derived from GROUPS for 'catalog' or 'schema' level."""
    return [
        {"principal": name, "privileges": privs[level]}
        for name, privs in GROUPS.items()
        if privs.get(level)
    ]


_VISIBLE_GROUPS: set[str] = set()  # groups that can hold UC privileges


def schema_grants() -> list[dict]:
    """GROUPS-derived schema grants, filtered to groups that are UC principals."""
    visible = _VISIBLE_GROUPS if IN_WORKSPACE else set(GROUPS)
    return [e for e in grants_for("schema") if e["principal"] in visible]


def ensure_groups():
    """Best-effort: create the GROUPS above so grants resolve at deploy time."""
    if not GROUPS:
        return
    if not IN_WORKSPACE:
        print("local run: create these groups (if missing) before deploy:", ", ".join(GROUPS))
        return
    from databricks.sdk import WorkspaceClient

    w = WorkspaceClient()
    existing = {g.display_name for g in w.groups.list()}
    for name in GROUPS:
        if name in existing:
            print(f"group {name}: exists")
            continue
        try:
            w.groups.create(display_name=name)
            print(f"group {name}: created")
        except Exception as e:
            print(f"group {name}: could not create ({str(e)[:120]}) — create it in the admin console before deploy")


def _rest(w, method: str, path: str, body: dict | None = None) -> dict:
    """Raw Databricks REST call using the SDK's own credentials."""
    import json as _json
    import urllib.request

    host = w.config.host.rstrip("/")
    req = urllib.request.Request(
        f"{host}{path}",
        data=_json.dumps(body).encode() if body is not None else None,
        headers={**w.config.authenticate(), "Content-Type": "application/json"},
        method=method,
    )
    with urllib.request.urlopen(req) as resp:
        return _json.loads(resp.read().decode() or "{}")


def _run_sql(w, sql: str) -> bool:
    """Run SQL on the first available warehouse — the SQL-editor channel.

    On Databricks Free Edition the Unity Catalog REST API refuses catalog
    creation (Default Storage), but the warehouse statement path succeeds.
    """
    for wh in w.warehouses.list():
        try:
            resp = _rest(w, "POST", "/api/2.0/sql/statements", {
                "warehouse_id": wh.id,
                "statement": sql,
                "wait_timeout": "50s",
            })
        except Exception as e:
            print(f"    SQL on {wh.name}: request failed ({str(e)[:80]})")
            continue
        state = resp.get("status", {}).get("state", "?")
        if state == "SUCCEEDED":
            return True
        print(f"    SQL on {wh.name}: {state}")
    return False


def ensure_catalogs():
    """Default-Storage mode: ensure catalogs exist and apply catalog grants.

    storage "default" (Default Storage / Databricks Free Edition): the UC REST
    API cannot create such catalogs, so this script bootstraps them — API
    create first (standard accounts), then a SQL warehouse (the channel the
    SQL editor uses). Such catalogs are NOT emitted into the bundle YAML;
    their comment and catalog-level group grants are applied here directly.

    storage "external" (later): set `storage_root` and the catalog IS emitted
    into the YAML, so `databricks bundle deploy` creates it with its grants.
    """
    if not IN_WORKSPACE:
        print("local run: run this file in the workspace to bootstrap Default-Storage catalogs")
        return
    from databricks.sdk import WorkspaceClient

    w = WorkspaceClient()
    for name, extra in CATALOGS.items():
        external = extra.get("storage_root") is not None or extra.get("storage") == "external"
        try:
            w.catalogs.get(name)
            exists = True
            print(f"catalog {name}: exists")
        except Exception:
            exists = False

        if not exists and external:
            print(f"catalog {name}: MISSING — `bundle deploy` will create it with its storage_root")
            continue
        if not exists:
            try:
                w.catalogs.create(name=name, comment=extra.get("comment"))
                exists = True
                print(f"catalog {name}: created via UC API")
            except Exception as e:
                print(f"catalog {name}: UC API create blocked ({str(e)[:70]})")
                if _run_sql(w, f"CREATE CATALOG IF NOT EXISTS `{name}`"):
                    exists = True
                    print(f"catalog {name}: created with Default Storage via SQL warehouse")
            if not exists:
                print(
                    f"catalog {name}: MISSING — create it ONCE in Catalog Explorer (UI); "
                    "after that `databricks bundle deploy` manages schemas/volumes/grants."
                )
                continue

        if external:
            continue  # external catalogs carry their grants in the bundle YAML

        if extra.get("comment"):
            try:
                w.catalogs.update(name=name, comment=extra["comment"])
            except Exception:
                pass
        for entry in grants_for("catalog"):
            principal = entry["principal"]
            privileges = ", ".join(entry["privileges"])
            if _run_sql(w, f"GRANT {privileges} ON CATALOG `{name}` TO `{principal}`"):
                _VISIBLE_GROUPS.add(principal)
                print(f"granted on catalog {name}: {principal} -> {privileges}")
            else:
                print(
                    f"group {principal}: not grantable on this account (Free Edition: "
                    "workspace-local groups cannot hold Unity Catalog privileges) — "
                    "its schema grants are skipped in the YAML"
                )


def main():
    write = make_writer()

    # Bootstrap first: groups, then catalogs (which probes group grantability
    # and records which groups can receive the schema grants in the YAML).
    ensure_groups()
    ensure_catalogs()

    # One consolidated file per catalog. Default-Storage catalogs (e.g. Free
    # Edition) are NOT emitted — ensure_catalogs() bootstraps them — while
    # external-storage catalogs are, so `bundle deploy` creates them.
    for catalog, extra in CATALOGS.items():
        external = extra.get("storage_root") is not None or extra.get("storage") == "external"

        resources: dict = {}
        if external:
            spec = {"name": catalog, **{k: v for k, v in extra.items() if k not in ("storage",)}}
            if GROUPS:
                spec["grants"] = [*extra.get("grants", []), *grants_for("catalog")]
            resources["catalogs"] = {catalog: spec}

        if catalog == CATALOG:  # schemas and volumes live in the main catalog
            schemas: dict = {}
            for name, sx in SCHEMAS.items():
                spec = {"name": name, "catalog_name": CATALOG, **sx}
                derived = schema_grants()
                if derived:
                    spec["grants"] = [*sx.get("grants", []), *derived]
                schemas[name] = spec
            resources["schemas"] = schemas

            volumes: dict = {}
            for name, vx in VOLUMES.items():
                volumes[name] = {
                    "name": name,
                    "catalog_name": CATALOG,
                    "schema_name": vx["schema"],
                    "volume_type": vx.get("volume_type", "MANAGED"),
                    **{k: v for k, v in vx.items() if k not in ("schema", "volume_type")},
                }
            resources["volumes"] = volumes

        write(f"{catalog}.yml", dump_yaml({"resources": resources}))
        print(f"wrote infra/{catalog}.yml (schemas + volumes" + (" + catalog" if external else "") + ")")

    # Platform-level resources (not catalog-specific): second file, only if used.
    if EXTERNAL_LOCATIONS or WAREHOUSES:
        resources = {}
        if EXTERNAL_LOCATIONS:
            resources["external_locations"] = {n: {"name": n, **x} for n, x in EXTERNAL_LOCATIONS.items()}
        if WAREHOUSES:
            resources["sql_warehouses"] = {n: {"name": n, **x} for n, x in WAREHOUSES.items()}
        write("platform.yml", dump_yaml({"resources": resources}))
        print("wrote infra/platform.yml (external locations / warehouses)")

    print("\nNext steps from the project root:")
    print("  databricks bundle validate --strict --target dev")
    print("  databricks bundle deploy --target dev")


if __name__ == "__main__":
    main()
