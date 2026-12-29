"""Exact scoped, read-only stock installation check. No row/value printed."""
import json
import re
import subprocess

ID_PATTERN = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"

class GateError(RuntimeError):
    pass

def fail(reason):
    raise GateError(reason)

def query(install_id):
    if not isinstance(install_id, str) or not re.fullmatch(ID_PATTERN, install_id):
        fail("invalid-install-id")
    # Exact synthetic admin installation only; UUID validated before interpolation.
    # Stock psql14 prints only the final command result for a multi-query -c.
    # One session, three individual -c requests keeps the SELECT and read-only transaction.
    return ("BEGIN READ ONLY", "SELECT json_build_object("
            "'id',id,'tenant_id',tenant_id,'plugin_id',plugin_id,'state',state,"
            "'config',config_public,'keys',secret_keys) FROM plugin_installations "
            "WHERE id='" + install_id + "' AND tenant_id='' AND plugin_id='tuya-local'", "COMMIT")

def check(raw, install_id, public, expected_keys, forbidden):
    # No actual database content is printed. Ensure raw output contains no value even
    # if malformed, duplicate or unexpected row. All values are generated synthetic.
    if any(v and v in raw for v in forbidden):
        fail("forbidden-value")
    lines = [line for line in raw.splitlines() if line.strip()]
    if len(lines) != 1:
        fail("row-count")
    try:
        row = json.loads(lines[0])
    except (ValueError, TypeError):
        fail("row-json")
    if not isinstance(row, dict) or set(row) != {"id", "tenant_id", "plugin_id", "state", "config", "keys"}:
        fail("row-shape")
    # Check decoded text too, not only the escaped PostgreSQL JSON representation.
    if any(v and v in json.dumps(row, ensure_ascii=False) for v in forbidden):
        fail("forbidden-value")
    if (row["id"], row["tenant_id"], row["plugin_id"], row["state"]) != (install_id, "", "tuya-local", "enabled"):
        fail("row-identity")
    if not isinstance(row["config"], str) or not isinstance(row["keys"], str):
        fail("text-json-shape")
    try:
        config, keys = json.loads(row["config"]), json.loads(row["keys"])
    except (ValueError, TypeError):
        fail("text-json-parse")
    if any(v and v in json.dumps([config, keys], ensure_ascii=False) for v in forbidden):
        fail("forbidden-value")
    if (not isinstance(keys, list) or not all(isinstance(k, str) for k in keys) or
            len(keys) != len(expected_keys) or set(keys) != set(expected_keys)):
        fail("key-set")
    if not isinstance(config, dict) or config != public:
        fail("public-config")

def read(install_id, public, expected_keys, forbidden, proc=subprocess.run):
    begin, select, commit = query(install_id)
    try:
        result = proc(["docker", "compose", "exec", "-T", "postgres", "sh", "-ec",
                       'PGPASSWORD="$POSTGRES_PASSWORD" exec psql -X -qAt -w -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 "$@"',
                       "psql", "-c", begin, "-c", select, "-c", commit], capture_output=True, text=True, timeout=35)
    except (OSError, subprocess.SubprocessError):
        fail("query-transport")
    # stdout/stderr kept solely inside the process and never emitted.
    if result.returncode:
        if any(v and (v in result.stdout or v in result.stderr) for v in forbidden):
            fail("forbidden-value")
        err = result.stderr.lower()
        if "relation" in err and "does not exist" in err:
            fail("query-relation")
        if "column" in err and "does not exist" in err:
            fail("query-column")
        if "permission denied" in err or "password authentication failed" in err:
            fail("query-auth")
        fail("query-exit")
    check(result.stdout, install_id, public, expected_keys, forbidden)
