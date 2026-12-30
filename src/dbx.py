"""dbx — a drop-in replacement for the `databricks` CLI with project extras.

Every command passes straight through to `databricks` (catalogs, jobs,
pipelines, auth, bundle, ...), so dbx does anything the CLI does. On top of
that it adds project-aware extras:

  dbx destroy ...          shorthand for `databricks bundle destroy ...`,
                            then deletes every project catalog defined in
                            src/infra.py (cascade). Free-Edition catalogs are
                            bootstrapped OUTSIDE the bundle, so the plain CLI
                            never removes them — dbx closes that gap.
  dbx bundle destroy ...   same passthrough + catalog cleanup afterwards.

Escape hatch: DBX_SKIP_CATALOGS=1 dbx destroy ...   (bundle resources only)

Lifecycle: dbx destroy  ->  %run ./src/infra.py (notebook) re-creates the
catalogs  ->  dbx deploy --target dev re-creates schemas/volumes.

Install it as a first-class CLI (from the repo root):
  uv sync && uv run dbx deploy --target dev
  pip install -e . && dbx deploy --target dev
or run directly, without installing:  python3 src/dbx.py deploy --target dev
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parent


def project_catalogs() -> list[str]:
    """All catalogs from src/infra.py CONFIG (CATALOGS) — nothing hardcoded."""
    ns: dict = {"__name__": "_dbx_config"}  # keeps infra.py's main() from running
    exec(compile((_SRC / "infra.py").read_text(), "infra.py", "exec"), ns)
    return list(ns.get("CATALOGS", {}))


def _cli(args: list[str]) -> int:
    if shutil.which("databricks") is None:
        print("dbx: the `databricks` CLI is not on PATH — install it first")
        return 127
    return subprocess.call(["databricks", *args])


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)

    destroy = False
    if args and args[0] == "destroy":  # shorthand: dbx destroy ... -> bundle destroy
        destroy = True
        args = ["bundle", "destroy", *args[1:]]
    elif args[:2] == ["bundle", "destroy"]:
        destroy = True

    rc = _cli(args)
    if not destroy:
        sys.exit(rc)

    if rc != 0:
        print(f"dbx: bundle destroy exited with {rc} — continuing with catalog cleanup anyway")
    if os.environ.get("DBX_SKIP_CATALOGS", "") == "1":
        print("dbx: DBX_SKIP_CATALOGS=1 — leaving project catalogs in place")
        sys.exit(rc)

    for catalog in project_catalogs():
        print(f"dbx: deleting catalog {catalog} (cascade) ...")
        if _cli(["catalogs", "delete", catalog, "--force"]) != 0:
            print(f"dbx: could not delete catalog {catalog} (already gone?)")
    print("dbx: teardown complete — bundle resources and project catalogs deleted.")
    sys.exit(rc)


if __name__ == "__main__":
    main()