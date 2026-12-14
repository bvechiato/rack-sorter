"""Check (or regenerate) client/src/types/api.d.ts against FastAPI's OpenAPI schema.

Exports app.openapi() directly from server/main.py (no running server, no DB, no
ML model warming) and runs client's installed openapi-typescript CLI against it.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SERVER_DIR = REPO_ROOT / "server"
CLIENT_DIR = REPO_ROOT / "client"
API_TYPES_PATH = CLIENT_DIR / "src" / "types" / "api.d.ts"


def export_openapi_schema() -> dict:
    server_str = str(SERVER_DIR)
    if server_str not in sys.path:
        sys.path.insert(0, server_str)

    from main import app

    return app.openapi()


def find_openapi_typescript() -> Path:
    bin_dir = CLIENT_DIR / "node_modules" / ".bin"
    candidates = (
        ["openapi-typescript.cmd", "openapi-typescript"]
        if os.name == "nt"
        else ["openapi-typescript"]
    )
    for name in candidates:
        candidate = bin_dir / name
        if candidate.is_file():
            return candidate

    raise FileNotFoundError(
        f"openapi-typescript not found in {bin_dir}. Run `cd client && npm ci` first."
    )


def generate_api_types(schema: dict) -> str:
    openapi_ts = find_openapi_typescript()
    with tempfile.TemporaryDirectory(prefix="rack-sorter-openapi-") as tmp_dir:
        tmp_path = Path(tmp_dir)
        schema_path = tmp_path / "openapi.json"
        output_path = tmp_path / "api.d.ts"

        schema_path.write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")

        result = subprocess.run(
            [str(openapi_ts), str(schema_path), "-o", str(output_path)],
            cwd=CLIENT_DIR,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"openapi-typescript failed:\n{result.stdout}\n{result.stderr}".strip()
            )

        return output_path.read_text(encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify or regenerate client/src/types/api.d.ts from FastAPI's OpenAPI schema."
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Regenerate client/src/types/api.d.ts in place instead of checking.",
    )
    args = parser.parse_args(argv)

    schema = export_openapi_schema()
    generated = generate_api_types(schema)

    if args.write:
        API_TYPES_PATH.parent.mkdir(parents=True, exist_ok=True)
        API_TYPES_PATH.write_text(generated, encoding="utf-8")
        print(f"Updated {API_TYPES_PATH.relative_to(REPO_ROOT)}")
        return 0

    if not API_TYPES_PATH.is_file():
        print(
            f"ERROR: {API_TYPES_PATH.relative_to(REPO_ROOT)} does not exist.\n"
            "Regenerate it with:\n"
            "  server/.venv/bin/python scripts/check_api_types.py --write\n"
            "or (with the server running):\n"
            "  cd client && npm run generate-types",
            file=sys.stderr,
        )
        return 1

    committed = API_TYPES_PATH.read_text(encoding="utf-8")
    if committed == generated:
        print(f"OK: {API_TYPES_PATH.relative_to(REPO_ROOT)} is up to date.")
        return 0

    diff = "".join(
        difflib.unified_diff(
            committed.splitlines(keepends=True),
            generated.splitlines(keepends=True),
            fromfile="client/src/types/api.d.ts (committed)",
            tofile="client/src/types/api.d.ts (generated from app.openapi())",
        )
    )
    print(diff, file=sys.stderr)
    print(
        "ERROR: client/src/types/api.d.ts is out of date with FastAPI's OpenAPI schema.\n"
        "Regenerate it with:\n"
        "  server/.venv/bin/python scripts/check_api_types.py --write\n"
        "or (with the server running):\n"
        "  cd client && npm run generate-types",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    if shutil.which("node") is None:
        print("ERROR: node is required to run openapi-typescript.", file=sys.stderr)
        sys.exit(1)
    sys.exit(main())
