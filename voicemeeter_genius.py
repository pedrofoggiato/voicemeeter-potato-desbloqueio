"""
voicemeeter_genius.py — build a consistent (vbDateInst, vbCheckInst) pair instead
of chasing a single "golden" hash. Pieces involved:

  1. Byte-accurate XOR buffer construction (xor_payload.build_fe70_xor_body),
     with fixes for quirks we saw in the original:
       - the KEY is 39 ASCII bytes only (sprintf overwrites the null terminator);
       - XOR uses signed arithmetic right shift (sar), not logical shift (shr).
  2. The real FUN_00402940 from Voicemeeter8Setup.exe itself, via
     voicemeeter_hash_native.NativeFe70HashSession, so the digest matches the
     installer bit for bit — no need to reimplement the hash in Python.

PREFIX (important):
  In native FUN_0040fe70 the buffer you hash is `this` (ECX). In the installer
  that is the full path to Voicemeeter8Setup.exe under Program Files, e.g.
  "C:\\Program Files (x86)\\VB\\Voicemeeter\\Voicemeeter8Setup.exe".
  The KEY, date string, and HD chunk are appended to that, then XOR + hash.
  So vbCheckInst depends on install path: same date and disk, different path
  → different hash on two machines.

  We read the prefix from the ARP Uninstall key as UninstallString. If that
  is missing, pass --prefix or fall back to the default path under Program
  Files (x86).

CLI:
  gen       generate a pair for (date, label, serial, prefix)
  now       same as gen but time = now and system label/serial
  extract   read whatever is already in the registry (if installed)
  backup    snapshot the current pair to a JSON backup file
  restore   write a backup file's pair back to the registry
  validate  given (date, hash) [and optional label, serial, prefix], check we match
  selftest  quick sanity check for buffer layout and XOR seed

Native hash needs 32-bit Python (the setup EXE is 32-bit PE):
  py -3.12-32 voicemeeter_genius.py now
  py -3.12-32 voicemeeter_genius.py validate --from-registry
"""
from __future__ import annotations

import argparse
import contextlib
import ctypes
import io
import re
import struct
import sys
import winreg
from datetime import datetime, timezone
from pathlib import Path

_CORE_DIR = Path(__file__).resolve().parent / "core"
if _CORE_DIR.is_dir() and str(_CORE_DIR) not in sys.path:
    sys.path.insert(0, str(_CORE_DIR))

from date_seed import fun_00410760
from xor_payload import _format_braced_upper as _format_braced
from xor_payload import build_fe70_xor_body, parse_vb_check_inst_braced
from voicemeeter_hash_native import (
    DEFAULT_EXE,
    KNOWN_GOOD_EXE_VERSIONS,
    NativeFe70HashSession,
    _is_32bit_process,
    _py32_launcher_tag,
    _pip_install_hint,
    get_exe_version,
)
from voicemeeter_backup import (
    RestoreError,
    atomic_write_text,
    default_backup_dir,
    read_backup_file,
    restore_backup,
    snapshot_locations,
    unique_backup_path,
    write_backup_file,
)
from voicemeeter_query_local870 import query_voicemeeter_hd_inputs, system_boot_drive_letter


# --- helpers ------------------------------------------------------------------


def parse_date_arg(s: str) -> datetime:
    """Accepts installer-style '08/01/2026-12:54:56.518' or ISO."""
    s = s.strip()
    m = re.fullmatch(r"([0-9]{2})/([0-9]{2})/([0-9]{4})-([0-9]{2}):([0-9]{2}):([0-9]{2})\.([0-9]{1,3})", s)
    if m:
        day, month, year, hh, mm, ss = map(int, m.groups()[:6])
        # fraction, not integer milliseconds: ".5" is 500 ms, ".05" is 50 ms
        msec = int(m.group(7).ljust(3, "0"))
        return datetime(year, month, day, hh, mm, ss, msec * 1000)
    return datetime.fromisoformat(s)


def fmt_date_arg(when: datetime) -> str:
    return (
        f"{when.day:02d}/{when.month:02d}/{when.year:04d}-"
        f"{when.hour:02d}:{when.minute:02d}:{when.second:02d}.{when.microsecond // 1000:03d}"
    )


def parse_int_arg(s: str) -> int:
    s = s.strip()
    if s.lower().startswith("0x"):
        return int(s, 16)
    return int(s, 0)


# --- registry I/O -------------------------------------------------------------


# Voicemeeter8Setup.exe stashes vbDateInst / vbCheckInst in the ARP Uninstall
# key next to DisplayName and UninstallString. Unusual, but that is what the
# installer writes and what the app reads back at runtime.
_REG_LOCATIONS: list[tuple[int, str]] = [
    # Primary location (found empirically).
    (winreg.HKEY_LOCAL_MACHINE,
     r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
     r"\VB:Voicemeeter {17359A74-1236-5467}"),
    (winreg.HKEY_LOCAL_MACHINE,
     r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
     r"\VB:Voicemeeter {17359A74-1236-5467}"),
    # Fallback: classic VB-Audio paths.
    (winreg.HKEY_CURRENT_USER, r"Software\VB-Audio\Voicemeeter"),
    (winreg.HKEY_LOCAL_MACHINE, r"Software\VB-Audio\Voicemeeter"),
    (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\VB-Audio\Voicemeeter"),
]


def _hive_name(hive: int) -> str:
    return {
        winreg.HKEY_CURRENT_USER: "HKCU",
        winreg.HKEY_LOCAL_MACHINE: "HKLM",
    }.get(hive, str(hive))


def read_registry_pair() -> list[tuple[str, str | None, str | None, str | None]]:
    """
    Return rows: (location, vbDateInst, vbCheckInst, install_exe_path).

    install_exe_path comes from UninstallString on the same key — that path is
    the hash prefix. Keys that do not exist are skipped.
    """
    out: list[tuple[str, str | None, str | None, str | None]] = []
    for hive, sub in _REG_LOCATIONS:
        try:
            with winreg.OpenKey(hive, sub, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                date_v = check_v = uninst_v = None
                try:
                    date_v, _ = winreg.QueryValueEx(k, "vbDateInst")
                except OSError:
                    pass
                try:
                    check_v, _ = winreg.QueryValueEx(k, "vbCheckInst")
                except OSError:
                    pass
                try:
                    uninst_v, _ = winreg.QueryValueEx(k, "UninstallString")
                except OSError:
                    pass
                if date_v or check_v:
                    out.append(
                        (f"{_hive_name(hive)}\\{sub}", date_v, check_v, _strip_uninstall_quotes(uninst_v))
                    )
        except OSError:
            continue
    return out


def _strip_uninstall_quotes(s: str | None) -> str | None:
    """
    Parse UninstallString into the bare .exe path.

    Typical shapes:
      "C:\\X\\Y.exe" /uninstall
      C:\\X\\Y.exe /uninstall   (path may contain spaces)
      C:\\X\\Y.exe

    Splitting on the first space is wrong for paths with spaces; we trim at .exe.
    """
    if not s:
        return s
    s = s.strip()
    if s.startswith('"'):
        end = s.find('"', 1)
        if end > 0:
            return s[1:end]
    low = s.lower()
    idx = low.find(".exe")
    if idx > 0:
        return s[: idx + 4]
    return s


_DEFAULT_INSTALL_PREFIX = (
    r"C:\Program Files (x86)\VB\Voicemeeter\Voicemeeter8Setup.exe"
)


def detect_install_prefix() -> str:
    """Read UninstallString from Voicemeeter's ARP key — that string is the hash prefix."""
    for hive, sub in _REG_LOCATIONS:
        if "Uninstall" not in sub:
            continue
        try:
            with winreg.OpenKey(hive, sub, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                uninst_v, _ = winreg.QueryValueEx(k, "UninstallString")
                stripped = _strip_uninstall_quotes(uninst_v)
                if stripped:
                    return stripped
        except OSError:
            continue
    return _DEFAULT_INSTALL_PREFIX


# --- core generator -----------------------------------------------------------


def compute_hash(
    when: datetime,
    label: str,
    serial: int,
    exe_path: str,
    prefix: str,
) -> tuple[bytes, bytes, int]:
    """
    Return (body, digest16, xor_seed).

    body is the post-XOR blob passed into FUN_00402940; digest16 is 16 bytes.

    prefix is the install path to Voicemeeter8Setup.exe — the same buffer the
    installer treats as `this` before KEY + date + HD are appended.
    """
    if not _is_32bit_process():
        raise RuntimeError(
            f"Native hash needs a 32-bit Python process (Voicemeeter8Setup.exe is a "
            f"32-bit PE). Currently running {struct.calcsize('P') * 8}-bit Python "
            f"{sys.version_info.major}.{sys.version_info.minor}. Install the 32-bit build "
            f"of that version and run with: py {_py32_launcher_tag()} ..."
        )
    prefix_bytes = prefix.encode("ascii", errors="replace")
    body = build_fe70_xor_body(prefix_bytes, when, hd_label=label, hd_id=serial)
    seed = fun_00410760(when.year, when.day, when.month)
    with NativeFe70HashSession(exe_path) as sess:
        digest = sess.digest(body)
    return body, digest, seed & 0xFFFFFFFF


# --- commands -----------------------------------------------------------------


def _resolve_prefix(args: argparse.Namespace) -> str:
    """Use --prefix if set, else registry, else built-in default."""
    if getattr(args, "prefix", None):
        return args.prefix
    return detect_install_prefix()


def cmd_gen(args: argparse.Namespace) -> int:
    when = parse_date_arg(args.date)
    if args.auto:
        label, serial = query_voicemeeter_hd_inputs(args.drive)
        print(f"# auto on {args.drive}: label={label!r} serial=0x{serial:08X}")
    else:
        label = args.label
        serial = parse_int_arg(args.serial) if args.serial else 0
    prefix = _resolve_prefix(args)

    body, digest, seed = compute_hash(when, label, serial, args.exe, prefix)
    print(f"vbDateInst   : {fmt_date_arg(when)}")
    print(f"vbCheckInst  : {_format_braced(digest)}")
    print(f"# prefix      : {prefix!r}")
    print(f"# inputs      : label={label!r} serial=0x{serial:08X} seed=0x{seed:08X}")
    print(f"# body        : {len(body)} bytes")
    return 0


def cmd_now(args: argparse.Namespace) -> int:
    when = datetime.now()
    label, serial = query_voicemeeter_hd_inputs(args.drive)
    prefix = _resolve_prefix(args)
    body, digest, seed = compute_hash(when, label, serial, args.exe, prefix)
    print(f"vbDateInst   : {fmt_date_arg(when)}")
    print(f"vbCheckInst  : {_format_braced(digest)}")
    print(f"# prefix      : {prefix!r}")
    print(f"# inputs      : label={label!r} serial=0x{serial:08X} seed=0x{seed:08X}")
    return 0


def cmd_extract(args: argparse.Namespace) -> int:
    """Print vbDateInst, vbCheckInst, and UninstallString from the registry."""
    found = read_registry_pair()
    if not found:
        print("Voicemeeter not installed (no matching registry keys).", file=sys.stderr)
        return 1
    for loc, d, c, prefix in found:
        print(f"[{loc}]")
        print(f"  vbDateInst      = {d!r}")
        print(f"  vbCheckInst     = {c!r}")
        print(f"  UninstallString = {prefix!r}")
    return 0


def _backup_locations() -> list[tuple[int, str]]:
    # Only the HKLM Uninstall keys: those are the only ones autostart writes,
    # and the only ones restore is allowed to touch.
    return [
        (hive, sub)
        for hive, sub in _REG_LOCATIONS
        if hive == winreg.HKEY_LOCAL_MACHINE and "Uninstall" in sub
    ]


def cmd_backup(args: argparse.Namespace) -> int:
    """Snapshot the current pair to a JSON backup file."""
    try:
        backup = snapshot_locations(_backup_locations(), origin="genius backup")
    except (OSError, ValueError) as e:
        print(f"ERROR: cannot read registry for backup: {e!r}", file=sys.stderr)
        return 1
    if not any(entry.exists for entry in backup.entries):
        print("Voicemeeter not installed (no matching registry keys); no backup written.", file=sys.stderr)
        return 1
    out = args.out or unique_backup_path(
        default_backup_dir(Path(__file__).resolve().parent), datetime.now(timezone.utc)
    )
    try:
        path = write_backup_file(backup, out)
    except (OSError, ValueError) as e:
        print(f"ERROR: cannot write backup to {out}: {e!r}", file=sys.stderr)
        return 1
    print(f"Backup written: {path}")
    for entry in backup.entries:
        print(f"[{entry.hive_name}\\{entry.subkey}]")
        if not entry.exists:
            print("  (key not found)")
            continue
        for v in entry.values:
            print(f"  {v.name} = {v.data!r}" if v.present else f"  {v.name} = <absent>")
    return 0


def _is_elevated() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _print_restore_plan(backup, source: Path) -> None:
    print(f"Restore from {source} (created {backup.created_at}, origin {backup.origin})")
    for entry in backup.entries:
        print(f"[{entry.hive_name}\\{entry.subkey}]")
        if not entry.exists:
            print("  skipped (key not in backup)")
            continue
        for v in entry.values:
            print(f"  {v.name} = {v.data!r}" if v.present else f"  {v.name} = <delete value>")


def cmd_restore(args: argparse.Namespace) -> int:
    """Write a backup file's pair back to the registry.

    Dry-run (and the no---yes preview) never mutate anything. A real
    restore first writes a pre-restore backup of the live state.
    """
    path: Path = args.file
    try:
        backup = read_backup_file(path)
    except FileNotFoundError:
        print(f"ERROR: backup file not found: {path}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as e:
        print(f"ERROR: invalid backup file {path}: {e}", file=sys.stderr)
        return 2

    if args.dry_run:
        _print_restore_plan(backup, path)
        try:
            result = restore_backup(backup, dry_run=True)
        except (OSError, ValueError, RestoreError) as e:
            print(f"ERROR: dry-run failed: {e!r}", file=sys.stderr)
            return 1
        print("DRY-RUN: registry left unchanged")
        print(
            f"Plan: {len(result.written_locations)} location(s) written, "
            f"{result.deleted_values} value(s) deleted, {len(result.skipped_locations)} skipped."
        )
        return 0

    if not args.yes:
        _print_restore_plan(backup, path)
        print("Nothing written. Re-run with --yes to apply (needs Administrator).")
        return 2

    if not _is_elevated():
        print("ERROR: restore needs an elevated (Administrator) terminal.", file=sys.stderr)
        return 2

    backup_dir = args.backup_dir or default_backup_dir(Path(__file__).resolve().parent)
    try:
        result = restore_backup(backup, force=args.force, backup_dir=backup_dir)
    except RestoreError as e:
        print(
            f"ERROR: restore failed at stage {e.stage!r}: {e}. "
            "Entries already applied were NOT rolled back; re-run restore "
            "or restore the pre-restore backup.",
            file=sys.stderr,
        )
        if e.pre_restore_path:
            print(f"Pre-restore backup: {e.pre_restore_path}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as e:
        print(f"ERROR: restore failed: {e!r}", file=sys.stderr)
        return 1

    print(
        f"Restore complete: {len(result.written_locations)} location(s) written, "
        f"{result.deleted_values} value(s) deleted, {len(result.skipped_locations)} skipped."
    )
    if result.pre_restore_path:
        print(f"Pre-restore backup: {result.pre_restore_path}")
    if not result.written_locations and result.deleted_values == 0:
        print("WARN: nothing was restored (all entries skipped).", file=sys.stderr)
        return 1
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    """
    Main correctness check: reproduce (date, hash) with our pipeline.

    If label, serial, or prefix are omitted, we pull defaults from this machine.
    """
    reg_prefix: str | None = None
    if args.from_registry:
        found = read_registry_pair()
        if not found:
            print("Registry has no vbDateInst / vbCheckInst.", file=sys.stderr)
            return 2
        loc, d, c, reg_prefix = found[0]
        if not (d and c):
            print(f"At {loc} only part of the pair is present: date={d!r} check={c!r}", file=sys.stderr)
            return 2
        print(f"# ground-truth from registry [{loc}]")
        gt_date_str, gt_hash_str = d, c
    else:
        if not (args.date and args.hash):
            print("Pass --date and --hash, or use --from-registry.", file=sys.stderr)
            return 2
        gt_date_str, gt_hash_str = args.date, args.hash

    print(f"# ground-truth: date={gt_date_str!r} hash={gt_hash_str!r}")
    when = parse_date_arg(gt_date_str)
    target = parse_vb_check_inst_braced(gt_hash_str)

    if args.label is not None:
        label = args.label
    else:
        label, _auto_serial = query_voicemeeter_hd_inputs(args.drive)
    if args.serial is not None:
        serial = parse_int_arg(args.serial)
    else:
        _auto_label, serial = query_voicemeeter_hd_inputs(args.drive)

    if args.prefix:
        prefix = args.prefix
    elif reg_prefix:
        prefix = reg_prefix
    else:
        prefix = detect_install_prefix()

    print(f"# inputs (used in compute): label={label!r} serial=0x{serial:08X}")
    print(f"# prefix : {prefix!r}")

    body, digest, seed = compute_hash(when, label, serial, args.exe, prefix)
    got = _format_braced(digest)
    print(f"# computed: {got}")
    if digest == target:
        print("OK -- our generator reproduces ground-truth hash byte-for-byte")
        return 0
    print("MISMATCH — computed hash does not match ground truth.", file=sys.stderr)
    print(f"  expected = {gt_hash_str}")
    print(f"  got      = {got}")
    print(f"  diff bytes = {[i for i,(a,b) in enumerate(zip(target,digest)) if a!=b]}")
    return 1


def redact_text(text: str) -> str:
    """Mask machine/user-identifying bits in a diagnose dump.

    Best-effort regex pass over the whole text (covers embedded log lines
    and tracebacks that no field-by-field redaction would reach). The
    YES/NO verdict lines are untouched on purpose.
    """
    out = text
    out = re.sub(r"[A-Za-z]:\\Users\\[^\\\r\n]+", "<USER>", out)
    out = re.sub(r"(Windows user:\s*)'[^']*'", r"\1'<redacted>'", out)
    out = re.sub(r"user='[^']*'", "user='<redacted>'", out)
    out = re.sub(r'(HD label \(local_870\):\s*)\'[^\']*\'', r"\1'<redacted>'", out)
    out = re.sub(r"(HD string:\s*HD:)[^\r\n(]*", r"\1<redacted>", out)
    out = re.sub(r"label='[^']*'", "label='<redacted>'", out)
    out = re.sub(r"(SystemRoot:\s*)'[^']*'", r"\1'<redacted>'", out)
    out = re.sub(r"\{[0-9A-Fa-f]{16}-[0-9A-Fa-f]{16}\}", "{<redacted>}", out)
    out = re.sub(r"0x[0-9A-Fa-f]{8}", "0x********", out)
    out = re.sub(r"(\d{2}/\d{2}/\d{4})-\d{2}:\d{2}:\d{2}\.\d+", r"\1-<time>", out)
    out = re.sub(r"\[(\d{4}-\d{2}-\d{2})T\d{2}:\d{2}:\d{2}(?:\.\d+)?", r"[\1T<time>", out)
    return out


def cmd_diagnose(args: argparse.Namespace) -> int:
    """
    Print everything that affects the hash on this PC — use on machines where
    autostart writes a pair Voicemeeter rejects.
    """
    import getpass
    import os

    print("=== voicemeeter_genius diagnose ===")
    print(f"Python: {sys.version.split()[0]} ({struct.calcsize('P') * 8}-bit process)")
    if not _is_32bit_process():
        print("WARN: not 32-bit Python — native hash / autostart will fail or use wrong interpreter")
    print(f"Windows user: {getpass.getuser()!r}")
    print(f"SystemRoot: {os.environ.get('SystemRoot', '?')!r}")

    drive = args.drive or system_boot_drive_letter()
    print(f"Boot drive letter: {drive!r}")

    try:
        label, serial = query_voicemeeter_hd_inputs(drive)
        print(f"HD label (local_870): {label!r}")
        print(f"HD serial (local_3834): 0x{serial:08X}")
        print(f"HD string: HD:{label}(0x{serial:08X})")
    except OSError as e:
        print(f"FAIL disk query: {e!r}")
        label, serial = "", 0

    prefix = args.prefix or detect_install_prefix()
    print(f"Hash prefix (install path): {prefix!r}")
    print(f"Prefix file exists: {os.path.isfile(prefix)}")
    print(f"Native EXE: {args.exe!r} exists={os.path.isfile(args.exe)}")
    exe_version = get_exe_version(args.exe) if os.path.isfile(args.exe) else None
    print(
        f"Native EXE version: {exe_version or 'unknown'} "
        f"(verified: {', '.join(sorted(KNOWN_GOOD_EXE_VERSIONS))})"
    )

    found = read_registry_pair()
    if not found:
        print("\nRegistry: no Voicemeeter uninstall key with vbDateInst/vbCheckInst")
    else:
        for loc, d, c, uninst in found:
            print(f"\nRegistry [{loc}]")
            print(f"  vbDateInst  = {d!r}")
            print(f"  vbCheckInst = {c!r}")
            print(f"  UninstallString = {uninst!r}")
            if not (d and c):
                continue
            try:
                when = parse_date_arg(d)
                target = parse_vb_check_inst_braced(c)
                body, digest, seed = compute_hash(when, label, serial, args.exe, prefix)
                got = _format_braced(digest)
                ok = digest == target
                print(f"  Recompute for registry date: {got}")
                print(f"  Match registry hash: {'YES' if ok else 'NO'}")
                if not ok:
                    print("  -> Wrong label, serial, prefix, or Voicemeeter8Setup.exe build on this PC.")
            except Exception as e:
                print(f"  Recompute failed: {e!r}")

    when_now = datetime.now()
    try:
        _, digest_now, _ = compute_hash(when_now, label, serial, args.exe, prefix)
        print(f"\nIf autostart used --fresh (now): { _format_braced(digest_now) }")
        print(f"  vbDateInst would be: {fmt_date_arg(when_now)!r}")
    except Exception as e:
        print(f"\nCannot compute 'now' pair: {e!r}")

    log_path = Path(args.exe).resolve().parent / "voicemeeter_autostart.log"
    if log_path.is_file():
        print(f"\nLast lines of {log_path}:")
        try:
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            for line in lines[-15:]:
                print(f"  {line}")
        except OSError:
            pass
    else:
        print(f"\nNo autostart log at {log_path}")

    return 0


def cmd_selftest(args: argparse.Namespace) -> int:
    when = datetime(2026, 1, 8, 12, 54, 56, 518_000)
    prefix = _resolve_prefix(args)
    body = build_fe70_xor_body(prefix.encode("ascii", "replace"), when, hd_label="", hd_id=0x12345678)
    expected_len = len(prefix) + 39 + 23 + len("HD:(0x12345678)")
    print(f"body length: {len(body)} (expected {expected_len})")
    if len(body) != expected_len:
        print("FAIL: buffer length mismatch.", file=sys.stderr)
        return 1
    if body[len(prefix) + 39] == 0:
        print("FAIL: null at KEY boundary (the KEY null must be overwritten by the date).", file=sys.stderr)
        return 1
    seed = fun_00410760(when.year, when.day, when.month)
    print(f"xor seed (FUN_00410760): {seed} (0x{seed & 0xFFFFFFFF:08X})")
    if args.exe and _is_32bit_process():
        with NativeFe70HashSession(args.exe) as s:
            d = s.digest(body)
        print(f"native digest: {_format_braced(d)}")
    return 0


# --- argparse -----------------------------------------------------------------


def _add_exe(p: argparse.ArgumentParser) -> None:
    p.add_argument("--exe", default=DEFAULT_EXE, help="Path to Voicemeeter8Setup.exe (for native hash).")


def _add_prefix(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--prefix",
        default=None,
        help=(
            "Install path to the setup EXE — this is the hash prefix (FUN_0040fe70 `this` buffer). "
            "Defaults to UninstallString under the ARP key; if missing, "
            "C:\\Program Files (x86)\\VB\\Voicemeeter\\Voicemeeter8Setup.exe."
        ),
    )


# --- environment sanity check ---------------------------------------------------

# Commands that fall over without a usable native-hash environment (32-bit Python
# + pefile). These fail fast with a clear message instead of a raw traceback.
_HARD_NATIVE_CMDS = {"gen", "now", "validate"}
# Commands that already degrade gracefully (selftest skips the native part;
# diagnose reports failures per-item) — for these we only warn, then continue.
_SOFT_NATIVE_CMDS = {"selftest", "diagnose"}


def _check_native_environment() -> str | None:
    """Return a human-readable problem description, or None if the environment looks fine."""
    if not _is_32bit_process():
        return (
            f"Running {struct.calcsize('P') * 8}-bit Python {sys.version_info.major}."
            f"{sys.version_info.minor}, but Voicemeeter8Setup.exe is a 32-bit PE and can only "
            f"be loaded from a 32-bit interpreter.\n"
            f"  Install the 32-bit build of Python {sys.version_info.major}.{sys.version_info.minor} "
            f"and run with:\n"
            f"    py {_py32_launcher_tag()} voicemeeter_genius.py ..."
        )
    try:
        import pefile  # noqa: F401
    except ImportError:
        return (
            f"Module 'pefile' is not installed for this interpreter ({sys.executable}).\n"
            f"  Install it with:\n"
            f"    {_pip_install_hint('pefile')}"
        )
    return None


def main() -> int:
    p = argparse.ArgumentParser(description="Voicemeeter vbCheckInst / vbDateInst pair generator")
    sp = p.add_subparsers(dest="cmd", required=True)

    g = sp.add_parser("gen", help="Generate a (vbDateInst, vbCheckInst) pair")
    g.add_argument("--date", required=True, help='Installer-style "DD/MM/YYYY-HH:MM:SS.mmm" or ISO')
    g.add_argument("--label", default="", help="local_870 (SPDRP_FRIENDLYNAME)")
    g.add_argument("--serial", default="0", help="local_3834 (volume serial, uint32)")
    g.add_argument("--auto", action="store_true", help="Auto-detect label and serial for this PC")
    g.add_argument("--drive", default="C")
    _add_prefix(g)
    _add_exe(g)
    g.set_defaults(func=cmd_gen)

    n = sp.add_parser("now", help="Generate a pair for the current time and this machine")
    n.add_argument("--drive", default="C")
    _add_prefix(n)
    _add_exe(n)
    n.set_defaults(func=cmd_now)

    e = sp.add_parser("extract", help="Read values from the registry (if Voicemeeter is installed)")
    e.set_defaults(func=cmd_extract)

    b = sp.add_parser("backup", help="Snapshot the current pair to a JSON backup file")
    b.add_argument("--out", type=Path, default=None, help="Backup file path (default: backups/ next to this script)")
    b.set_defaults(func=cmd_backup)

    r = sp.add_parser("restore", help="Write a backup file's pair back to the registry")
    r.add_argument("file", type=Path, help="Backup .json produced by `backup` or autostart")
    r.add_argument("--dry-run", action="store_true", help="Print the plan, change nothing")
    r.add_argument("--yes", action="store_true", help="Actually apply (needs Administrator)")
    r.add_argument("--force", action="store_true", help="Ignore UninstallString fingerprint mismatch")
    r.add_argument("--backup-dir", type=Path, default=None, help="Where the pre-restore backup goes")
    r.set_defaults(func=cmd_restore)

    v = sp.add_parser("validate", help="Check that we reproduce a known-good (date, hash) pair")
    v.add_argument("--date", help="Ground-truth date (when not using --from-registry)")
    v.add_argument("--hash", help='Ground-truth hash "{....-....}"')
    v.add_argument("--from-registry", action="store_true",
                   help="Load date/hash from the registry (installed Voicemeeter)")
    v.add_argument("--label", default=None,
                   help="Override friendly name (default: detect on this machine)")
    v.add_argument("--serial", default=None,
                   help="Override volume serial (default: detect on this machine)")
    v.add_argument("--drive", default="C")
    _add_prefix(v)
    _add_exe(v)
    v.set_defaults(func=cmd_validate)

    s = sp.add_parser("selftest", help="Quick sanity check: buffer layout and XOR seed")
    _add_prefix(s)
    _add_exe(s)
    s.set_defaults(func=cmd_selftest)

    d = sp.add_parser("diagnose", help="Why autostart / hash may fail on this PC")
    d.add_argument("--drive", default=None, help="Boot drive letter (default: from %%SystemRoot%%)")
    d.add_argument("--dump", type=Path, default=None, metavar="PATH",
                   help="Also write the diagnose output to a file (redacted by default)")
    d.add_argument("--show-sensitive", action="store_true",
                   help="Dump unredacted (local debugging only, never paste publicly)")
    _add_prefix(d)
    _add_exe(d)
    d.set_defaults(func=cmd_diagnose)

    args = p.parse_args()

    problem = _check_native_environment()
    if problem:
        if args.cmd in _HARD_NATIVE_CMDS:
            print(f"ERROR: cannot compute the native hash on this interpreter.\n\n{problem}", file=sys.stderr)
            return 2
        if args.cmd in _SOFT_NATIVE_CMDS:
            print(f"WARN: {problem}\n", file=sys.stderr)

    dump: Path | None = getattr(args, "dump", None) if args.cmd == "diagnose" else None
    if dump is not None:
        buf = io.StringIO()
        if problem:
            buf.write(f"WARN: {problem}\n\n")
        with contextlib.redirect_stdout(buf):
            rc = args.func(args)
        text = buf.getvalue()
        sys.stdout.write(text)
        if args.show_sensitive:
            print("WARN: dump SEM redacao (--show-sensitive); nao cole em issue publica.", file=sys.stderr)
            header = (
                "# diagnostico do voicemeeter potato (SEM redacao - --show-sensitive)\n"
                "# contem serial do disco, usuario do windows e caminhos locais.\n"
                "# NAO cole em issue publica.\n\n"
            )
            out_text = text
        else:
            header = (
                "# diagnostico do voicemeeter potato (versao redigida)\n"
                "# serial do disco, hash, usuario e caminhos foram mascarados.\n"
                "# revise mesmo assim antes de colar em issue publica.\n\n"
            )
            out_text = redact_text(text)
        try:
            atomic_write_text(dump, header + out_text + "\nfim do diagnostico\n", overwrite=True)
        except OSError as e:
            print(f"ERROR: cannot write diagnose dump to {dump}: {e!r}", file=sys.stderr)
            return 1
        print(f"diagnose dump written: {dump}")
        return rc

    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
