"""Registry backup/restore for the vbDateInst/vbCheckInst pair.

Leaf module: imports only stdlib + winreg, never voicemeeter_genius or
voicemeeter_autostart (they import this module; that would be a cycle).

A backup is a JSON file (schema v1) holding one snapshot per registry key:
raw values verbatim (present/absent, REG_* type, string data), no date
reformatting. Restore only ever writes the pair, only to the two known
HKLM Uninstall keys, and only after validating the whole file.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import winreg
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1
PAIR_VALUES = ("vbDateInst", "vbCheckInst")
BACKUP_DIRNAME = "backups"
MAX_BACKUP_BYTES = 64 * 1024
MAX_VALUE_CHARS = 128
KEEP_BACKUPS = 5

_HIVE_NAMES = {winreg.HKEY_LOCAL_MACHINE: "HKLM", winreg.HKEY_CURRENT_USER: "HKCU"}
_HIVE_BY_NAME = {name: hive for hive, name in _HIVE_NAMES.items()}

_UNINSTALL_GUID = r"VB:Voicemeeter {17359A74-1236-5467}"
ALLOWED_RESTORE_TARGETS = frozenset(
    {
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\{_UNINSTALL_GUID}"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{_UNINSTALL_GUID}"),
    }
)

_ALLOWED_TYPES = {winreg.REG_SZ, winreg.REG_EXPAND_SZ}
_DATE_FMT = "%d/%m/%Y-%H:%M:%S.%f"
_HASH_RE = re.compile(r"\{[0-9A-Fa-f]{16}-[0-9A-Fa-f]{16}\}")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


class RestoreError(Exception):
    """Restore/apply failure. ``stage`` says where it stopped; mutations
    already applied stay applied (callers should surface pre_restore_path
    so the user can roll back)."""

    def __init__(self, message, *, stage=None, pre_restore_path=None):
        super().__init__(message)
        self.stage = stage
        self.pre_restore_path = pre_restore_path


@dataclass(frozen=True)
class ValueSnapshot:
    name: str
    present: bool
    reg_type: int | None
    data: str | None


@dataclass(frozen=True)
class KeySnapshot:
    hive_name: str
    subkey: str
    exists: bool
    values: tuple[ValueSnapshot, ...]
    uninstall_string: str | None = None

    def value(self, name: str) -> ValueSnapshot:
        for v in self.values:
            if v.name == name:
                return v
        raise KeyError(name)

    def as_dict(self) -> dict[str, ValueSnapshot]:
        return {v.name: v for v in self.values}


@dataclass(frozen=True)
class RegistryBackup:
    schema: int
    created_at: str
    origin: str
    entries: tuple[KeySnapshot, ...]


@dataclass(frozen=True)
class RestoreResult:
    dry_run: bool
    written_locations: tuple[str, ...]
    deleted_values: int
    skipped_locations: tuple[str, ...]
    pre_restore_path: Path | None = None


def hive_name(hive: int) -> str:
    try:
        return _HIVE_NAMES[hive]
    except KeyError:
        raise ValueError(f"unknown hive: {hive!r}") from None


def hive_from_name(name: str) -> int:
    try:
        return _HIVE_BY_NAME[name]
    except KeyError:
        raise ValueError(f"unknown hive name: {name!r}") from None


def _absent(name: str) -> ValueSnapshot:
    return ValueSnapshot(name=name, present=False, reg_type=None, data=None)


def snapshot_key(hive: int, subkey: str) -> KeySnapshot:
    """Read the pair (raw) from one key.

    Missing key -> exists=False, values absent. Missing value -> absent.
    Present value with unsupported type or non-str data -> ValueError
    (fail closed: a backup we cannot faithfully restore must not be taken).
    Other OSError (permission etc.) propagates.
    """
    name = hive_name(hive)
    try:
        handle = winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
    except FileNotFoundError:
        return KeySnapshot(
            hive_name=name,
            subkey=subkey,
            exists=False,
            values=tuple(_absent(v) for v in PAIR_VALUES),
            uninstall_string=None,
        )
    values: list[ValueSnapshot] = []
    with handle:
        for vname in PAIR_VALUES:
            try:
                data, reg_type = winreg.QueryValueEx(handle, vname)
            except FileNotFoundError:
                values.append(_absent(vname))
                continue
            if reg_type not in _ALLOWED_TYPES or not isinstance(data, str):
                raise ValueError(
                    f"value {vname!r} has unsupported type/data "
                    f"(type={reg_type!r}, data={type(data).__name__})"
                )
            values.append(ValueSnapshot(name=vname, present=True, reg_type=reg_type, data=data))
        try:
            raw_uninstall, _t = winreg.QueryValueEx(handle, "UninstallString")
            uninstall_string = raw_uninstall if isinstance(raw_uninstall, str) else None
        except OSError:
            uninstall_string = None
    return KeySnapshot(
        hive_name=name,
        subkey=subkey,
        exists=True,
        values=tuple(values),
        uninstall_string=uninstall_string,
    )


def snapshot_locations(locations, *, origin: str) -> RegistryBackup:
    entries = tuple(snapshot_key(hive, sub) for hive, sub in locations)
    return RegistryBackup(
        schema=SCHEMA_VERSION,
        created_at=datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds"),
        origin=origin,
        entries=entries,
    )


def find_first_uninstall_key(locations) -> tuple[int | None, str | None]:
    """First Uninstall location whose key opens. FileNotFound skips;
    PermissionError propagates (existing-but-unreadable is not absent)."""
    for hive, sub in locations:
        if "Uninstall" not in sub:
            continue
        try:
            handle = winreg.OpenKey(hive, sub, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
        except FileNotFoundError:
            continue
        handle.Close()
        return hive, sub
    return None, None


def _norm_hash(text: str) -> str:
    return text.strip().strip("{}").replace("-", "").replace(" ", "").upper()


def pair_matches(snapshot: KeySnapshot, date_str: str, hash_str: str) -> bool:
    """Semantic no-op check: same instant, same digest bytes, both REG_SZ."""
    if not snapshot.exists:
        return False
    date_v = snapshot.value("vbDateInst")
    check_v = snapshot.value("vbCheckInst")
    if not (date_v.present and check_v.present):
        return False
    if date_v.reg_type != winreg.REG_SZ or check_v.reg_type != winreg.REG_SZ:
        return False
    assert date_v.data is not None and check_v.data is not None
    if _norm_hash(check_v.data) != _norm_hash(hash_str):
        return False
    try:
        return datetime.strptime(date_v.data, _DATE_FMT) == datetime.strptime(date_str, _DATE_FMT)
    except ValueError:
        return date_v.data == date_str


# --- serialization -----------------------------------------------------------


def _value_to_dict(v: ValueSnapshot) -> dict:
    return {"name": v.name, "present": v.present, "reg_type": v.reg_type, "data": v.data}


def _entry_to_dict(e: KeySnapshot) -> dict:
    return {
        "hive_name": e.hive_name,
        "subkey": e.subkey,
        "exists": e.exists,
        "uninstall_string": e.uninstall_string,
        "values": [_value_to_dict(v) for v in e.values],
    }


def backup_to_dict(backup: RegistryBackup) -> dict:
    return {
        "schema": backup.schema,
        "created_at": backup.created_at,
        "origin": backup.origin,
        "entries": [_entry_to_dict(e) for e in backup.entries],
    }


def _check_str(value, *, what: str, max_len: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{what} must be str, got {type(value).__name__}")
    if len(value) > max_len or _CONTROL_RE.search(value):
        raise ValueError(f"{what} has invalid length or control characters")
    return value


def _value_from_dict(item) -> ValueSnapshot:
    if not isinstance(item, dict) or set(item) != {"name", "present", "reg_type", "data"}:
        raise ValueError(f"value entry must have exactly name/present/reg_type/data: {item!r}")
    name = item["name"]
    if name not in PAIR_VALUES:
        raise ValueError(f"unknown value name: {name!r}")
    present = item["present"]
    if not isinstance(present, bool):
        raise ValueError("present must be bool")
    reg_type = item["reg_type"]
    data = item["data"]
    if present:
        if reg_type not in _ALLOWED_TYPES:
            raise ValueError(f"unsupported reg_type for {name}: {reg_type!r}")
        _check_str(data, what=f"{name}.data", max_len=MAX_VALUE_CHARS)
    else:
        if reg_type is not None or data is not None:
            raise ValueError(f"absent value {name} must have reg_type=None and data=None")
    return ValueSnapshot(name=name, present=present, reg_type=reg_type, data=data)


def _entry_from_dict(item) -> KeySnapshot:
    if not isinstance(item, dict) or set(item) != {
        "hive_name", "subkey", "exists", "uninstall_string", "values"
    }:
        raise ValueError(f"entry must have exactly hive_name/subkey/exists/uninstall_string/values: {item!r}")
    hive = hive_from_name(item["hive_name"])  # raises ValueError on unknown
    subkey = _check_str(item["subkey"], what="subkey", max_len=512)
    if not subkey:
        raise ValueError("subkey must not be empty")
    exists = item["exists"]
    if not isinstance(exists, bool):
        raise ValueError("exists must be bool")
    uninstall = item["uninstall_string"]
    if uninstall is not None:
        _check_str(uninstall, what="uninstall_string", max_len=1024)
    raw_values = item["values"]
    if not isinstance(raw_values, list):
        raise ValueError("values must be a list")
    parsed = [_value_from_dict(v) for v in raw_values]
    by_name = {v.name: v for v in parsed}
    if set(by_name) != set(PAIR_VALUES) or len(parsed) != len(PAIR_VALUES):
        raise ValueError(f"values must be exactly {PAIR_VALUES}, got {sorted(by_name)}")
    return KeySnapshot(
        hive_name=hive_name(hive),
        subkey=subkey,
        exists=exists,
        values=tuple(by_name[n] for n in PAIR_VALUES),
        uninstall_string=uninstall,
    )


def backup_from_dict(data) -> RegistryBackup:
    if not isinstance(data, dict) or set(data) != {"schema", "created_at", "origin", "entries"}:
        raise ValueError("backup must have exactly schema/created_at/origin/entries")
    if data["schema"] != SCHEMA_VERSION:
        raise ValueError(f"unsupported backup schema: {data['schema']!r} (expected {SCHEMA_VERSION})")
    created_at = _check_str(data["created_at"], what="created_at", max_len=64)
    try:
        datetime.fromisoformat(created_at)
    except ValueError:
        raise ValueError(f"created_at is not ISO-8601: {created_at!r}") from None
    origin = _check_str(data["origin"], what="origin", max_len=128)
    raw_entries = data["entries"]
    if not isinstance(raw_entries, list) or not raw_entries or len(raw_entries) > 10:
        raise ValueError("entries must be a non-empty list (max 10)")
    return RegistryBackup(
        schema=SCHEMA_VERSION,
        created_at=created_at,
        origin=origin,
        entries=tuple(_entry_from_dict(e) for e in raw_entries),
    )


def backup_dumps(backup: RegistryBackup) -> str:
    return json.dumps(backup_to_dict(backup), indent=2, ensure_ascii=False) + "\n"


def backup_loads(text: str) -> RegistryBackup:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"invalid JSON: {e}") from None
    return backup_from_dict(data)


# --- files -------------------------------------------------------------------


def backup_filename(when: datetime) -> str:
    return when.strftime("voicemeeter-backup-%Y%m%d-%H%M%S-%f") + ".json"


def unique_backup_path(directory: Path, when: datetime) -> Path:
    path = directory / backup_filename(when)
    base_stem = path.stem
    n = 2
    while path.exists():
        path = directory / f"{base_stem}-{n}{path.suffix}"
        n += 1
    return path


def default_backup_dir(base: Path) -> Path:
    return base / BACKUP_DIRNAME


def atomic_write_text(path: Path, text: str, *, overwrite: bool) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not overwrite and path.exists():
        raise FileExistsError(f"file already exists: {path}")
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}-{secrets.token_hex(3)}")
    try:
        with open(tmp, "x", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        if overwrite:
            os.replace(tmp, path)
        else:
            try:
                os.link(tmp, path)
            except FileExistsError:
                raise
            tmp.unlink()
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return path


def _prune_backups(directory: Path, keep: int = KEEP_BACKUPS) -> None:
    try:
        files = [
            p
            for p in directory.glob("voicemeeter-backup-*.json")
            if p.is_file() and not p.is_symlink()
        ]
    except OSError:
        return
    files.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
    for old in files[keep:]:
        try:
            old.unlink()
        except OSError:
            pass


def write_backup_file(backup: RegistryBackup, path: Path) -> Path:
    """Write atomically, then re-read and verify it round-trips exactly."""
    atomic_write_text(path, backup_dumps(backup), overwrite=False)
    reread = read_backup_file(path)
    if reread != backup:
        raise ValueError(f"backup re-read mismatch: {path}")
    _prune_backups(path.parent)
    return path


def read_backup_file(path: Path) -> RegistryBackup:
    raw = str(path)
    if raw.startswith("\\\\"):
        raise ValueError(f"UNC paths are not accepted for backups: {path}")
    if path.suffix.lower() != ".json":
        raise ValueError(f"backup file must be .json (got {path.suffix!r})")
    if path.is_symlink():
        raise ValueError(f"backup path must not be a symlink: {path}")
    if path.stat().st_size > MAX_BACKUP_BYTES:
        raise ValueError(f"backup file too large (> {MAX_BACKUP_BYTES} bytes): {path}")
    return backup_loads(path.read_text(encoding="utf-8"))


# --- apply / restore ---------------------------------------------------------


def _validate_pair_formats(entry: KeySnapshot) -> None:
    for v in entry.values:
        if not v.present:
            continue
        assert v.data is not None
        if v.name == "vbDateInst":
            try:
                datetime.strptime(v.data, _DATE_FMT)
            except ValueError:
                raise ValueError(f"vbDateInst has invalid format: {v.data!r}") from None
        elif v.name == "vbCheckInst":
            if not _HASH_RE.fullmatch(v.data):
                raise ValueError(f"vbCheckInst has invalid format: {v.data!r}")


def apply_values(hive: int, subkey: str, values: tuple[ValueSnapshot, ...]) -> None:
    """Write/delete value snapshots on one already-validated target.

    Order: vbCheckInst first, vbDateInst last (commit-like). Not atomic:
    a failure mid-way raises RestoreError and already-applied values stay.
    """
    by_name = {v.name: v for v in values}
    ordered = [by_name[n] for n in reversed(PAIR_VALUES)]
    with winreg.OpenKey(
        hive, subkey, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY
    ) as handle:
        for v in ordered:
            try:
                if v.present:
                    winreg.SetValueEx(handle, v.name, 0, v.reg_type, v.data)
                else:
                    try:
                        winreg.DeleteValue(handle, v.name)
                    except FileNotFoundError:
                        pass
            except OSError as e:
                raise RestoreError(
                    f"failed applying {v.name} on [{hive_name(hive)}\\{subkey}]: {e!r}",
                    stage=v.name,
                ) from e


def restore_backup(
    backup: RegistryBackup,
    *,
    dry_run: bool = False,
    force: bool = False,
    backup_dir: Path | None = None,
) -> RestoreResult:
    # Phase A: validate everything before any mutation.
    for entry in backup.entries:
        target = (hive_from_name(entry.hive_name), entry.subkey)
        if target not in ALLOWED_RESTORE_TARGETS:
            raise ValueError(
                f"restore target not allowed: {entry.hive_name}\\{entry.subkey}"
            )
        _validate_pair_formats(entry)

    applicable: list[KeySnapshot] = []
    skipped: list[str] = []
    current_by_target: dict[tuple[int, str], KeySnapshot] = {}
    for entry in backup.entries:
        loc = f"{entry.hive_name}\\{entry.subkey}"
        if not entry.exists:
            skipped.append(loc)
            continue
        hive = hive_from_name(entry.hive_name)
        current = snapshot_key(hive, entry.subkey)
        if not current.exists:
            skipped.append(loc)
            continue
        if (
            entry.uninstall_string is not None
            and not force
            and current.uninstall_string != entry.uninstall_string
        ):
            raise RestoreError(
                f"UninstallString mismatch for [{loc}]; "
                "refusing to restore onto a different install (use --force to override)",
                stage="fingerprint",
            )
        current_by_target[(hive, entry.subkey)] = current
        applicable.append(entry)

    pre_path: Path | None = None
    if applicable and not dry_run:
        if backup_dir is None:
            raise ValueError("backup_dir is required to restore (meta-backup)")
        meta = RegistryBackup(
            schema=SCHEMA_VERSION,
            created_at=datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds"),
            origin="pre-restore",
            entries=tuple(
                current_by_target[(hive_from_name(e.hive_name), e.subkey)] for e in applicable
            ),
        )
        pre_path = write_backup_file(
            meta, unique_backup_path(backup_dir, datetime.now(timezone.utc))
        )

    # Phase B: apply.
    written: list[str] = []
    deleted = 0
    for entry in applicable:
        hive = hive_from_name(entry.hive_name)
        loc = f"{entry.hive_name}\\{entry.subkey}"
        current = current_by_target[(hive, entry.subkey)]
        for v in entry.values:
            if v.present:
                pass
            elif current.value(v.name).present:
                deleted += 1
        if dry_run:
            if any(v.present for v in entry.values):
                written.append(loc)
            continue
        try:
            apply_values(hive, entry.subkey, entry.values)
        except RestoreError as e:
            e.pre_restore_path = pre_path
            raise
        verify = snapshot_key(hive, entry.subkey)
        if not verify.exists or verify.values != entry.values:
            raise RestoreError(
                f"verify after restore failed for [{loc}]",
                stage="verify",
                pre_restore_path=pre_path,
            )
        if any(v.present for v in entry.values):
            written.append(loc)

    return RestoreResult(
        dry_run=dry_run,
        written_locations=tuple(written),
        deleted_values=deleted,
        skipped_locations=tuple(skipped),
        pre_restore_path=pre_path,
    )
