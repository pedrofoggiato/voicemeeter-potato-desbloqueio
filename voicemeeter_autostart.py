"""
Background helper that refreshes vbCheckInst at logon (and vbDateInst only when needed).

Scheduled by install_autostart.bat via Task Scheduler. One pass:

  1. Read vbDateInst from registry when present (rehash that timestamp); otherwise use now.
  2. Auto-detect hd_label / hd_serial for the %SystemRoot% drive (not always C:).
  3. Read the hash prefix from UninstallString on the Voicemeeter ARP key.
  4. Digest via native FUN_00402940.
  5. Write vbDateInst + vbCheckInst (skipped if disk query failed — see log).

Log: voicemeeter_autostart.log next to this script.

Manual flags:
  --fresh     always use current time for vbDateInst
  --dry-run   compute and log only, do not write the registry
"""
from __future__ import annotations

import argparse
import ctypes
import getpass
import msvcrt
import os
import sys
import traceback
import winreg
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

_CORE_DIR = Path(__file__).resolve().parent / "core"
if _CORE_DIR.is_dir() and str(_CORE_DIR) not in sys.path:
    sys.path.insert(0, str(_CORE_DIR))

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

from voicemeeter_genius import (  # noqa: E402
    _REG_LOCATIONS,
    _check_native_environment,
    _format_braced,
    compute_hash,
    detect_install_prefix,
    fmt_date_arg,
    parse_date_arg,
)
from voicemeeter_backup import (  # noqa: E402
    RegistryBackup,
    apply_values,
    default_backup_dir,
    find_first_uninstall_key,
    pair_matches,
    snapshot_key,
    unique_backup_path,
    write_backup_file,
)
from voicemeeter_hash_native import _py32_launcher_tag  # noqa: E402
from voicemeeter_query_local870 import (  # noqa: E402
    query_voicemeeter_hd_inputs,
    system_boot_drive_letter,
)


_LOG = _HERE / "voicemeeter_autostart.log"
_EXE = _HERE / "Voicemeeter8Setup.exe"


@dataclass(frozen=True)
class RunResult:
    ok: bool
    date_str: str = ""
    hash_str: str = ""
    hd_label: str = ""
    hd_serial: int = 0
    dry_run: bool = False
    backup_path: Path | None = None
    changed: bool = False
    error: str = ""


def _write_log(msg: str, log_path: Path) -> None:
    line = f"[{datetime.now().isoformat(timespec='milliseconds')}] {msg}"
    try:
        with log_path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def log(msg: str) -> None:
    _write_log(msg, _LOG)


def find_target_key() -> tuple[int | None, str | None]:
    """Return (hive, subkey) for the Voicemeeter uninstall entry, or (None, None).

    PermissionError propagates on purpose (existing-but-unreadable is not
    the same as absent); callers decide how to report it.
    """
    return find_first_uninstall_key(_REG_LOCATIONS)


def write_pair(hive: int, sub: str, date_str: str, hash_str: str) -> None:
    with winreg.OpenKey(
        hive, sub, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY
    ) as k:
        winreg.SetValueEx(k, "vbDateInst", 0, winreg.REG_SZ, date_str)
        winreg.SetValueEx(k, "vbCheckInst", 0, winreg.REG_SZ, hash_str)


def read_registry_date(hive: int, sub: str) -> datetime | None:
    try:
        with winreg.OpenKey(hive, sub, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            raw, _ = winreg.QueryValueEx(k, "vbDateInst")
            if raw:
                return parse_date_arg(str(raw))
    except (OSError, ValueError):
        pass
    return None


def run_once(
    *,
    fresh: bool = False,
    dry_run: bool = False,
    exe_path: Path | None = None,
    log_path: Path | None = None,
    backup: bool = True,
) -> RunResult:
    """Single-instance wrapper: the logon task, the launcher and a manual
    restore must never interleave their registry writes."""
    resolved_log = log_path or _LOG
    lock_path = resolved_log.parent / "run.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_file = open(lock_path, "a+b")
    try:
        try:
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            _write_log("FAIL: outra instancia rodando (lock run.lock)", resolved_log)
            return RunResult(ok=False, error="outra instancia rodando (run.lock ocupado)")
        return _run_once_inner(
            fresh=fresh, dry_run=dry_run, exe_path=exe_path, log_path=log_path, backup=backup
        )
    finally:
        try:
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        lock_file.close()


def _run_once_inner(
    *,
    fresh: bool = False,
    dry_run: bool = False,
    exe_path: Path | None = None,
    log_path: Path | None = None,
    backup: bool = True,
) -> RunResult:
    exe_path = exe_path or _EXE
    log_path = log_path or _LOG

    def log(msg: str) -> None:
        _write_log(msg, log_path)

    user = getpass.getuser()
    log(
        f"START user={user!r} SystemRoot={os.environ.get('SystemRoot', '?')!r} "
        f"fresh={fresh} dry_run={dry_run}"
    )

    if not exe_path.is_file():
        log(f"FAIL: Voicemeeter8Setup.exe missing next to script ({exe_path})")
        return RunResult(ok=False)

    env_problem = _check_native_environment()
    if env_problem:
        log(f"FAIL: environment not usable for native hashing: {env_problem}")
        return RunResult(ok=False)

    try:
        hive, sub = find_target_key()
    except PermissionError as e:
        log(f"FAIL: permissao negada ao abrir a chave Uninstall: {e!r}")
        return RunResult(ok=False, error=f"permissao negada na chave Uninstall: {e!r}")
    if hive is None or sub is None:
        log("FAIL: Voicemeeter uninstall key not found in registry")
        return RunResult(ok=False, error="chave Uninstall nao encontrada")

    existing = read_registry_date(hive, sub)
    if fresh or existing is None:
        when = datetime.now()
        log("MODE fresh: vbDateInst from current clock")
    else:
        when = existing
        log(f"MODE rehash: keeping vbDateInst={fmt_date_arg(when)!r}")

    drive = system_boot_drive_letter()
    label = ""
    serial = 0
    try:
        label, serial = query_voicemeeter_hd_inputs(drive)
    except OSError as e:
        err = ctypes.get_last_error()
        log(
            f"FAIL: disk query on drive {drive}: {e!r} winerr={err}. "
            f"Registry not updated. Run: py {_py32_launcher_tag()} voicemeeter_genius.py diagnose"
        )
        return RunResult(ok=False)
    except Exception as e:
        log(f"FAIL: disk query unexpected error: {e!r}")
        return RunResult(ok=False)

    if not label:
        log(
            f"WARN: SPDRP_FRIENDLYNAME empty for boot drive {drive}: — "
            "hash may still work if the installer also saw an empty name"
        )

    prefix = detect_install_prefix()
    if not os.path.isfile(prefix):
        log(f"WARN: prefix path does not exist on disk: {prefix!r}")

    body, digest, seed = compute_hash(when, label, serial, str(exe_path), prefix)
    date_str = fmt_date_arg(when)
    hash_str = _format_braced(digest)
    log(
        f"COMPUTED drive={drive} date={date_str} hash={hash_str} "
        f"label={label!r} serial=0x{serial:08X} prefix={prefix!r} seed=0x{seed:08X}"
    )

    # Snapshot the pair as it is right now (raw). Needed to tell whether
    # anything would change; unreadable snapshot aborts fail-closed.
    try:
        before = snapshot_key(hive, sub)
    except (OSError, ValueError) as e:
        log(f"FAIL: snapshot do registro falhou: {e!r}. Registry not updated.")
        return RunResult(ok=False, error=f"snapshot: {e!r}")
    changed = not pair_matches(before, date_str, hash_str)
    fields = dict(date_str=date_str, hash_str=hash_str, hd_label=label, hd_serial=serial)

    if dry_run:
        log(f"DRY-RUN: registry left unchanged (would_write={changed})")
        return RunResult(ok=True, dry_run=True, changed=changed, **fields)

    if not changed:
        log("NOCHANGE pair already matches registry; skipping write and backup")
        return RunResult(ok=True, changed=False, **fields)

    backup_path: Path | None = None
    if backup:
        backup_obj = RegistryBackup(
            schema=1,
            created_at=datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds"),
            origin="autostart.run_once",
            entries=(before,),
        )
        backup_dir = default_backup_dir(log_path.parent)
        try:
            backup_path = write_backup_file(
                backup_obj, unique_backup_path(backup_dir, datetime.now(timezone.utc))
            )
        except (OSError, ValueError) as e:
            log(f"FAIL: backup em {backup_dir} falhou: {e!r}. Registry not updated.")
            return RunResult(ok=False, error=f"backup: {e!r}", changed=True, **fields)
    else:
        log("WARN: writing without backup (--no-backup)")

    # Re-read and compare: somebody else may have touched the pair while
    # we were hashing. Abort instead of overwriting their newer state.
    try:
        again = snapshot_key(hive, sub)
    except (OSError, ValueError) as e:
        log(f"FAIL: re-snapshot falhou: {e!r}. Registry not updated. backup={backup_path}")
        return RunResult(ok=False, error=f"re-snapshot: {e!r}", backup_path=backup_path, changed=True, **fields)
    if again != before:
        log(f"FAIL: registro mudou durante o calculo; abortando. backup={backup_path}")
        return RunResult(
            ok=False, error="registro mudou durante o calculo (TOCTOU)",
            backup_path=backup_path, changed=True, **fields,
        )

    try:
        write_pair(hive, sub, date_str, hash_str)
    except OSError as e:
        log(
            f"FAIL: registry write to [{sub}] failed: {e!r}. backup={backup_path}. "
            "Run install_autostart.bat elevated so the task uses /ru SYSTEM."
        )
        # The pair is not atomic: first value may already be new. Best-effort
        # rollback to the snapshot so we do not leave a torn pair behind.
        try:
            apply_values(hive, sub, before.values)
            log(f"ROLLBACK ok: par restaurado do snapshot (backup={backup_path})")
        except Exception as rb:
            log(f"ROLLBACK FALHOU: {rb!r} (backup={backup_path})")
        return RunResult(
            ok=False, error=f"write: {e!r}", backup_path=backup_path, changed=True, **fields
        )

    try:
        after = snapshot_key(hive, sub)
        verified = pair_matches(after, date_str, hash_str)
    except (OSError, ValueError):
        verified = False
    if not verified:
        log(f"FAIL: verify pos-escrita divergiu. backup={backup_path}")
        return RunResult(
            ok=False, error="verify pos-escrita falhou",
            backup_path=backup_path, changed=True, **fields,
        )

    log(f"OK wrote {date_str} -> {hash_str} backup={backup_path}")
    return RunResult(ok=True, backup_path=backup_path, changed=True, **fields)


def main() -> int:
    ap = argparse.ArgumentParser(description="Voicemeeter registry pair autostart helper")
    ap.add_argument("--fresh", action="store_true", help="Set vbDateInst to now instead of reusing registry")
    ap.add_argument("--dry-run", action="store_true", help="Log only, do not write registry")
    ap.add_argument("--no-backup", action="store_true", help="Write without a pre-write backup (escape hatch)")
    args = ap.parse_args()
    try:
        result = run_once(fresh=args.fresh, dry_run=args.dry_run, backup=not args.no_backup)
        return 0 if result.ok else 1
    except SystemExit:
        raise
    except BaseException as e:
        log("EXC: " + repr(e) + "\n" + traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main())
