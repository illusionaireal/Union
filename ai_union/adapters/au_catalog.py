"""Validate a catalog locator, then choose the stored AU's supported profile."""
import json
import sqlite3
from contextlib import closing, contextmanager, ExitStack
from pathlib import Path

from ..domain.creation import validate_charter, validate_resources
from ..domain.primitives import identifier
from ..errors import CoreError, Rejected, require
from .core_au_store import CoreAUStore


INCOMPATIBLE = "组织存储不完整或不兼容；请保留原记录并在宿主核对"
LEGACY_TABLES = {
    "state": {"id", "data"},
    "meta": {"key", "value"},
    "charters": {"version", "data", "board", "reason", "adopted_at"},
    "events": {"id", "kind", "data", "created_at", "consumed"},
    "decisions": {"id", "actor", "data", "status", "reason", "created_at"},
    "runs": {"id", "kind", "work_id", "executor", "status", "package", "result", "usage", "started_at", "ended_at"},
}


def _check_legacy_state(cx, organization_id, state):
    tables = {row[0] for row in cx.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    require(LEGACY_TABLES.keys() <= tables, INCOMPATIBLE)
    schemas = LEGACY_TABLES | ({"commands": {"id", "payload", "receipt"}} if "commands" in tables else {})
    for table, columns in schemas.items():
        actual = {row[1] for row in cx.execute(f"PRAGMA table_info({table})")}
        require(columns <= actual, INCOMPATIBLE)
    require(state.get("id") == organization_id, "组织标识与登记目录不一致；请保留原记录并在宿主核对")
    require(state.get("runtime_profile", "legacy_v0") == "legacy_v0", INCOMPATIBLE)
    # Existing legacy state has no schema marker. Do not infer support for a
    # future schema from a familiar AU ID or from the rest of its fields.
    require("schema_version" not in state, INCOMPATIBLE)
    for name in ("name", "goal", "phase"):
        require(isinstance(state.get(name), str) and bool(state[name]), INCOMPATIBLE)
    for name, minimum in (("version", 0), ("charter_version", 1), ("policy_version", 0)):
        require(type(state.get(name)) is int and state[name] >= minimum, INCOMPATIBLE)
    for name in ("members", "positions", "assignments", "policy", "work", "artifacts", "resources"):
        require(isinstance(state.get(name), dict), INCOMPATIBLE)
    for name in ("memory", "strategy", "wakeups"):
        require(isinstance(state.get(name), list), INCOMPATIBLE)
    charter = cx.execute("SELECT data FROM charters WHERE version=?", (state["charter_version"],)).fetchone()
    require(charter is not None, INCOMPATIBLE)
    try:
        validate_charter(json.loads(charter[0]))
        validate_resources(state["resources"])
    except Rejected as error:
        raise Rejected(INCOMPATIBLE) from error
    authority = dict(cx.execute("SELECT key,value FROM meta WHERE key IN ('board_name','board_salt','board_hash')"))
    require(set(authority) == {"board_name", "board_salt", "board_hash"}
            and all(isinstance(value, str) and value for value in authority.values()), INCOMPATIBLE)


def check_legacy_runtime(cx, expected_id=None):
    """Recheck a retained Engine at its actual read/write/authority boundary."""
    try:
        row = cx.execute("SELECT data FROM state WHERE id=1").fetchone()
        require(row is not None, INCOMPATIBLE)
        state = json.loads(row[0])
        require(isinstance(state, dict), INCOMPATIBLE)
        au_id = identifier(state.get("id"))
        require(expected_id is None or expected_id == au_id, INCOMPATIBLE)
        if state.get("runtime_profile") == "core_v1":
            CoreAUStore.read_in(cx, au_id, state=state)
            raise CoreError("unsupported_capability")
        _check_legacy_state(cx, au_id, state)
        return au_id
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise Rejected(INCOMPATIBLE) from error
    except sqlite3.DatabaseError as error:
        if getattr(error, "sqlite_errorcode", None) in (
                sqlite3.SQLITE_ERROR, sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_SCHEMA):
            raise Rejected(INCOMPATIBLE) from error
        raise


def allocated_directory(root, folder):
    root = Path(root).resolve()
    directory = root / folder
    try:
        require(directory.is_relative_to(root / "organizations") and directory != root / "organizations"
                and directory.resolve() == directory, "分配目录含链接或超出服务范围；请保留原请求核对")
    except (ValueError, RuntimeError) as error:
        raise Rejected(INCOMPATIBLE) from error
    return directory


@contextmanager
def read_au(root, entry, *, creation=None, history=False, verify=False):
    root = Path(root).resolve()
    identifier(entry["id"])
    require(isinstance(entry["folder"], str) and bool(entry["folder"]), INCOMPATIBLE)
    try:
        directory = (root / entry["folder"]).resolve()
    except (ValueError, RuntimeError) as error:
        raise Rejected(INCOMPATIBLE) from error
    require(directory != root / "organizations" and directory.is_relative_to(root / "organizations"),
            "组织目录超出服务范围；请保留原记录并在宿主核对")
    database = directory / "state.sqlite3"
    require(directory.is_dir() and database.is_file(), INCOMPATIBLE)
    require(database.resolve() == database, INCOMPATIBLE)
    with ExitStack() as stack:
        try:
            cx = stack.enter_context(closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=10)))
            cx.execute("PRAGMA query_only=ON")
            cx.execute("BEGIN")
            row = cx.execute("SELECT data FROM state WHERE id=1").fetchone()
            require(row is not None, INCOMPATIBLE)
            state = json.loads(row[0])
            require(isinstance(state, dict), INCOMPATIBLE)
            profile = state.get("runtime_profile", "legacy_v0")
            require(profile == entry.get("profile", "legacy_v0"), INCOMPATIBLE)
            if profile == "core_v1":
                value = CoreAUStore.read_in(cx, entry["id"], state=state, creation=creation,
                                            history=history, verify=verify)
            else:
                require(profile == "legacy_v0", INCOMPATIBLE)
                _check_legacy_state(cx, entry["id"], state)
                value = None
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise Rejected(INCOMPATIBLE) from error
        except sqlite3.DatabaseError as error:
            if getattr(error, "sqlite_errorcode", None) in (
                    sqlite3.SQLITE_ERROR, sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_SCHEMA):
                raise Rejected(INCOMPATIBLE) from error
            # Busy/I/O failures remain storage failures, not an invented identity verdict.
            raise
        yield cx, directory, profile, value


def resolve_directory(root, entry, *, creation=None, verify=False):
    with read_au(root, entry, creation=creation, verify=verify) as (_, directory, profile, _):
        return directory, profile


def legacy_directory(root, entry):
    directory, profile = resolve_directory(root, entry)
    if profile != "legacy_v0":
        raise CoreError("unsupported_capability")
    return directory
