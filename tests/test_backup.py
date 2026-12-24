"""Phase 4 tests: backup format, snapshot/restore with a fake winreg,
and run_once backup integration with every seam mocked.

Nothing here touches a real registry key, the real log, or the real
Voicemeeter8Setup.exe: winreg is faked in memory and files live in
TemporaryDirectory.
"""

from __future__ import annotations

import copy
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

SUB_WOW64 = (
    r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
    r"\VB:Voicemeeter {17359A74-1236-5467}"
)
DATE_OK = "08/01/2026-12:54:56.518"
HASH_OK = "{0001020304050607-08090A0B0C0D0E0F}"


def _vb():
    import voicemeeter_backup

    return voicemeeter_backup


def _sample_backup(vb):
    return vb.RegistryBackup(
        schema=1,
        created_at="2026-12-24T15:30:45.123-03:00",
        origin="test",
        entries=(
            vb.KeySnapshot(
                hive_name="HKLM",
                subkey=SUB_WOW64,
                exists=True,
                values=(
                    vb.ValueSnapshot("vbDateInst", True, 1, DATE_OK),
                    vb.ValueSnapshot("vbCheckInst", True, 1, HASH_OK),
                ),
                uninstall_string=r"C:\Program Files (x86)\VB\Voicemeeter\uninstall.exe",
            ),
        ),
    )


class TestBackupFormat(unittest.TestCase):
    def setUp(self):
        self.vb = _vb()

    def test_roundtrip(self):
        backup = _sample_backup(self.vb)
        self.assertEqual(self.vb.backup_loads(self.vb.backup_dumps(backup)), backup)

    def test_rejection_table(self):
        vb = self.vb
        good = vb.backup_to_dict(_sample_backup(vb))

        def mutated(fn):
            data = copy.deepcopy(good)
            fn(data)
            return data

        cases = {
            "schema 2": mutated(lambda d: d.update(schema=2)),
            "extra top key": mutated(lambda d: d.update(extra=1)),
            "entries empty": mutated(lambda d: d.update(entries=[])),
            "bad created_at": mutated(lambda d: d.update(created_at="não-é-data")),
            "bad hive": mutated(lambda d: d["entries"][0].update(hive_name="HKXX")),
            "control char subkey": mutated(lambda d: d["entries"][0].update(subkey="A\x01B")),
            "duplicate values": mutated(lambda d: d["entries"][0]["values"].append(dict(d["entries"][0]["values"][0]))),
            "missing vbCheckInst": mutated(lambda d: d["entries"][0]["values"].pop()),
            "present with data None": mutated(lambda d: d["entries"][0]["values"][0].update(data=None)),
            "DWORD type": mutated(lambda d: d["entries"][0]["values"][0].update(reg_type=4)),
            "absent with data": mutated(lambda d: d["entries"][0]["values"][0].update(present=False, reg_type=None, data="x")),
            "unknown value name": mutated(lambda d: d["entries"][0]["values"][0].update(name="Run")),
        }
        for label, data in cases.items():
            with self.subTest(label=label):
                with self.assertRaises(ValueError):
                    vb.backup_from_dict(data)

    def test_loads_rejects_non_json(self):
        with self.assertRaises(ValueError):
            self.vb.backup_loads("{not json")

    def test_filename_and_unique(self):
        vb = self.vb
        when = datetime(2026, 12, 24, 15, 30, 45, 123000)
        self.assertEqual(vb.backup_filename(when), "voicemeeter-backup-20261224-153045-123000.json")
        with tempfile.TemporaryDirectory() as td:
            first = vb.unique_backup_path(Path(td), when)
            first.write_text("x", encoding="utf-8")
            second = vb.unique_backup_path(Path(td), when)
            self.assertTrue(second.name.endswith("-2.json"))

    def test_atomic_write_no_overwrite_and_no_leftovers(self):
        vb = self.vb
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "sub" / "b.json"
            vb.atomic_write_text(path, "one", overwrite=False)
            self.assertEqual(path.read_text(encoding="utf-8"), "one")
            with self.assertRaises(FileExistsError):
                vb.atomic_write_text(path, "two", overwrite=False)
            self.assertEqual(path.read_text(encoding="utf-8"), "one")
            vb.atomic_write_text(path, "two", overwrite=True)
            self.assertEqual(path.read_text(encoding="utf-8"), "two")
            self.assertEqual(list(path.parent.glob(".*tmp*")), [])

    def test_write_backup_file_roundtrip_and_prune(self):
        vb = self.vb
        with tempfile.TemporaryDirectory() as td:
            directory = Path(td)
            for i in range(7):
                old = directory / f"voicemeeter-backup-20260101-00000{i}-000000.json"
                old.write_text("{}", encoding="utf-8")
                ts = 1700000000 + i * 100
                os.utime(old, (ts, ts))
            path = vb.write_backup_file(
                _sample_backup(vb), vb.unique_backup_path(directory, datetime(2026, 12, 24, 15, 30, 45))
            )
            remaining = sorted(directory.glob("voicemeeter-backup-*.json"))
            self.assertEqual(len(remaining), 5)
            self.assertIn(path, remaining)
            self.assertEqual(vb.read_backup_file(path), _sample_backup(vb))

    def test_read_backup_file_rejects_reg_unc_and_oversize(self):
        vb = self.vb
        with tempfile.TemporaryDirectory() as td:
            reg = Path(td) / "x.reg"
            reg.write_text("junk", encoding="utf-8")
            with self.assertRaises(ValueError):
                vb.read_backup_file(reg)
            big = Path(td) / "big.json"
            big.write_bytes(b"x" * (vb.MAX_BACKUP_BYTES + 1))
            with self.assertRaises(ValueError):
                vb.read_backup_file(big)
        with self.assertRaises(ValueError):
            vb.read_backup_file(Path(r"\\server\share\backup.json"))


@unittest.skipUnless(sys.platform == "win32", "winreg fake needs Windows constants")
class TestSnapshotRestoreFakeWinreg(unittest.TestCase):
    def setUp(self):
        import winreg as real_winreg

        self.vb = _vb()
        self.real = real_winreg
        self.hklm = real_winreg.HKEY_LOCAL_MACHINE
        self.store = {}
        self.calls = []
        self.fail_on = None
        fake = self

        class Handle:
            def __init__(self, key):
                self.key = key

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def Close(self):
                pass

        def open_key(hive, sub, reserved, access):
            fake.calls.append(("open", hive, sub, access))
            key = (hive, sub)
            if key not in fake.store:
                raise FileNotFoundError(2, "key not found")
            return Handle(key)

        def query(handle, name):
            fake.calls.append(("query", name))
            try:
                return fake.store[handle.key][name]
            except KeyError:
                raise FileNotFoundError(2, "value not found") from None

        def set_value(handle, name, reserved, reg_type, data):
            fake.calls.append(("set", name, reg_type, data))
            if fake.fail_on == name:
                raise OSError("falha injetada")
            fake.store[handle.key][name] = (data, reg_type)

        def delete_value(handle, name):
            fake.calls.append(("delete", name))
            if name not in fake.store[handle.key]:
                raise FileNotFoundError(2, "value not found")
            del fake.store[handle.key][name]

        self.fake_ns = SimpleNamespace(
            HKEY_LOCAL_MACHINE=real_winreg.HKEY_LOCAL_MACHINE,
            HKEY_CURRENT_USER=real_winreg.HKEY_CURRENT_USER,
            KEY_READ=real_winreg.KEY_READ,
            KEY_SET_VALUE=real_winreg.KEY_SET_VALUE,
            KEY_WOW64_64KEY=real_winreg.KEY_WOW64_64KEY,
            REG_SZ=real_winreg.REG_SZ,
            REG_EXPAND_SZ=real_winreg.REG_EXPAND_SZ,
            REG_DWORD=real_winreg.REG_DWORD,
            OpenKey=open_key,
            QueryValueEx=query,
            SetValueEx=set_value,
            DeleteValue=delete_value,
        )
        patcher = mock.patch.object(self.vb, "winreg", self.fake_ns)
        patcher.start()
        self.addCleanup(patcher.stop)
        # default store: the uninstall key with an old pair + fingerprint
        self.store[(self.hklm, SUB_WOW64)] = {
            "vbDateInst": ("01/01/2020-00:00:00.000", real_winreg.REG_SZ),
            "vbCheckInst": ("{AAAAAAAAAAAAAAAA-BBBBBBBBBBBBBBBB}", real_winreg.REG_SZ),
            "UninstallString": (r"C:\Program Files (x86)\VB\Voicemeeter\uninstall.exe", real_winreg.REG_SZ),
        }

    def _backup(self, date=DATE_OK, hash_=HASH_OK, uninstall=r"C:\Program Files (x86)\VB\Voicemeeter\uninstall.exe"):
        vb = self.vb
        return vb.RegistryBackup(
            schema=1,
            created_at="2026-12-24T15:30:45.123-03:00",
            origin="test",
            entries=(
                vb.KeySnapshot(
                    hive_name="HKLM",
                    subkey=SUB_WOW64,
                    exists=True,
                    values=(
                        vb.ValueSnapshot("vbDateInst", True, 1, date),
                        vb.ValueSnapshot("vbCheckInst", True, 1, hash_),
                    ),
                    uninstall_string=uninstall,
                ),
            ),
        )

    def _mutations(self):
        return [c for c in self.calls if c[0] in ("set", "delete")]

    def test_snapshot_present_absent_empty_and_wow64(self):
        vb = self.vb
        snap = vb.snapshot_key(self.hklm, SUB_WOW64)
        self.assertTrue(snap.exists)
        self.assertEqual(snap.value("vbDateInst").data, "01/01/2020-00:00:00.000")
        # warm: remove check -> absent; set date empty -> present-empty
        del self.store[(self.hklm, SUB_WOW64)]["vbCheckInst"]
        self.store[(self.hklm, SUB_WOW64)]["vbDateInst"] = ("", self.real.REG_SZ)
        snap2 = vb.snapshot_key(self.hklm, SUB_WOW64)
        self.assertFalse(snap2.value("vbCheckInst").present)
        self.assertTrue(snap2.value("vbDateInst").present)
        self.assertEqual(snap2.value("vbDateInst").data, "")
        missing = vb.snapshot_key(self.hklm, r"SOFTWARE\Nope")
        self.assertFalse(missing.exists)
        for kind, *rest in self.calls:
            if kind == "open":
                self.assertTrue(rest[2] & self.real.KEY_WOW64_64KEY)

    def test_snapshot_rejects_dword_value(self):
        self.store[(self.hklm, SUB_WOW64)]["vbDateInst"] = (123, self.real.REG_DWORD)
        with self.assertRaises(ValueError):
            self.vb.snapshot_key(self.hklm, SUB_WOW64)

    def test_restore_applies_check_before_date_and_makes_meta_backup(self):
        vb = self.vb
        with tempfile.TemporaryDirectory() as td:
            result = vb.restore_backup(self._backup(), backup_dir=Path(td))
            meta = vb.read_backup_file(result.pre_restore_path)
        store = self.store[(self.hklm, SUB_WOW64)]
        self.assertEqual(store["vbDateInst"], (DATE_OK, self.real.REG_SZ))
        self.assertEqual(store["vbCheckInst"], (HASH_OK, self.real.REG_SZ))
        mut_names = [c[1] for c in self._mutations()]
        self.assertEqual(mut_names, ["vbCheckInst", "vbDateInst"])  # check first, date = commit
        self.assertIsNotNone(result.pre_restore_path)
        self.assertEqual(meta.origin, "pre-restore")
        self.assertEqual(meta.entries[0].value("vbDateInst").data, "01/01/2020-00:00:00.000")

    def test_restore_absent_deletes_and_is_idempotent(self):
        vb = self.vb
        backup = vb.RegistryBackup(
            schema=1,
            created_at="2026-12-24T15:30:45.123-03:00",
            origin="test",
            entries=(
                vb.KeySnapshot(
                    hive_name="HKLM",
                    subkey=SUB_WOW64,
                    exists=True,
                    values=(
                        vb.ValueSnapshot("vbDateInst", True, 1, DATE_OK),
                        vb.ValueSnapshot("vbCheckInst", False, None, None),
                    ),
                    uninstall_string=r"C:\Program Files (x86)\VB\Voicemeeter\uninstall.exe",
                ),
            ),
        )
        with tempfile.TemporaryDirectory() as td:
            vb.restore_backup(backup, backup_dir=Path(td))
            vb.restore_backup(backup, backup_dir=Path(td))  # second run: no-op deletes tolerated
        store = self.store[(self.hklm, SUB_WOW64)]
        self.assertNotIn("vbCheckInst", store)
        self.assertEqual(store["vbDateInst"][0], DATE_OK)

    def test_restore_skips_nonexistent_entry_and_missing_key(self):
        vb = self.vb
        ghost = vb.KeySnapshot(
            hive_name="HKLM",
            subkey=SUB_WOW64,
            exists=False,
            values=(
                vb.ValueSnapshot("vbDateInst", False, None, None),
                vb.ValueSnapshot("vbCheckInst", False, None, None),
            ),
            uninstall_string=None,
        )
        backup = vb.RegistryBackup(1, "2026-12-24T15:30:45.123-03:00", "test", (ghost,))
        with tempfile.TemporaryDirectory() as td:
            result = vb.restore_backup(backup, backup_dir=Path(td))
            self.assertEqual(len(result.skipped_locations), 1)
            self.assertEqual(list(Path(td).glob("*.json")), [])
        self.assertIn("vbDateInst", self.store[(self.hklm, SUB_WOW64)])
        # key deleted after backup -> skipped, nothing created
        del self.store[(self.hklm, SUB_WOW64)]
        with tempfile.TemporaryDirectory() as td:
            result = vb.restore_backup(self._backup(), backup_dir=Path(td))
            self.assertEqual(len(result.skipped_locations), 1)
        self.assertNotIn((self.hklm, SUB_WOW64), self.store)

    def test_restore_fingerprint_mismatch_aborts_zero_mutations(self):
        vb = self.vb
        before = copy.deepcopy(self.store)
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(vb.RestoreError) as ctx:
                vb.restore_backup(
                    self._backup(uninstall=r"C:\Other\uninstall.exe"), backup_dir=Path(td)
                )
            self.assertEqual(ctx.exception.stage, "fingerprint")
            self.assertEqual(list(Path(td).glob("*.json")), [])
        self.assertEqual(self.store, before)
        self.assertEqual(self._mutations(), [])

    def test_restore_rejects_disallowed_target_and_bad_hash_before_mutating(self):
        vb = self.vb
        evil = vb.KeySnapshot(
            hive_name="HKLM",
            subkey=r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run",
            exists=True,
            values=(
                vb.ValueSnapshot("vbDateInst", True, 1, DATE_OK),
                vb.ValueSnapshot("vbCheckInst", True, 1, HASH_OK),
            ),
            uninstall_string=None,
        )
        bad_target = vb.RegistryBackup(1, "2026-12-24T15:30:45.123-03:00", "test", (evil,))
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                vb.restore_backup(bad_target, backup_dir=Path(td))
            with self.assertRaises(ValueError):
                vb.restore_backup(self._backup(hash_="not-a-hash"), backup_dir=Path(td))
        self.assertEqual(self._mutations(), [])

    def test_restore_partial_failure_then_rerun_succeeds(self):
        vb = self.vb
        self.fail_on = "vbDateInst"  # second applied (date is the commit)
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(vb.RestoreError) as ctx:
                vb.restore_backup(self._backup(), backup_dir=Path(td))
            self.assertEqual(ctx.exception.stage, "vbDateInst")
            self.assertIsNotNone(ctx.exception.pre_restore_path)
            self.assertTrue(ctx.exception.pre_restore_path.exists())
            store_mid = self.store[(self.hklm, SUB_WOW64)]
            self.assertEqual(store_mid["vbCheckInst"][0], HASH_OK)  # already applied (non-atomic, pinned)
            self.assertEqual(store_mid["vbDateInst"][0], "01/01/2020-00:00:00.000")
            self.fail_on = None
            vb.restore_backup(self._backup(), backup_dir=Path(td))
        store = self.store[(self.hklm, SUB_WOW64)]
        self.assertEqual(store["vbDateInst"][0], DATE_OK)
        self.assertEqual(store["vbCheckInst"][0], HASH_OK)

    def test_restore_dry_run_mutates_nothing_and_writes_no_backup(self):
        vb = self.vb
        before = copy.deepcopy(self.store)
        with tempfile.TemporaryDirectory() as td:
            result = vb.restore_backup(self._backup(), dry_run=True, backup_dir=Path(td))
            self.assertEqual(list(Path(td).glob("*.json")), [])
        self.assertTrue(result.dry_run)
        self.assertEqual(self.store, before)
        self.assertEqual(self._mutations(), [])


@unittest.skipUnless(sys.platform == "win32", "voicemeeter_autostart imports winreg")
class TestRunOnceBackupIntegration(unittest.TestCase):
    """run_once backup integration with every seam mocked (fake pair state)."""

    def _run(self, *, initial, fresh, existing_dt, backup_fail=False, write_fail=False):
        import tempfile

        import voicemeeter_autostart as auto
        from voicemeeter_backup import KeySnapshot, ValueSnapshot

        state = dict(initial)
        order = []

        def fake_snapshot(hive, sub):
            return KeySnapshot(
                hive_name="HKLM",
                subkey=sub,
                exists=True,
                values=(
                    ValueSnapshot("vbDateInst", True, 1, state["date"]),
                    ValueSnapshot("vbCheckInst", True, 1, state["hash"]),
                ),
                uninstall_string="C:\\Voicemeeter\\uninstall.exe",
            )

        def fake_backup_obj(backup_obj, path):
            order.append("backup")
            if backup_fail:
                raise OSError("disco cheio injetado")
            return Path(path)

        def fake_write(hive, sub, date_str, hash_str):
            order.append("write")
            if write_fail:
                raise OSError("escrita injetada")
            state["date"], state["hash"] = date_str, hash_str

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            exe = base / "Voicemeeter8Setup.exe"
            exe.write_bytes(b"fake")
            log_path = base / "run.log"
            with (
                mock.patch.object(auto, "_check_native_environment", return_value=None),
                mock.patch.object(auto, "find_target_key", return_value=(1, "SUB")),
                mock.patch.object(auto, "read_registry_date", return_value=existing_dt),
                mock.patch.object(auto, "system_boot_drive_letter", return_value="C"),
                mock.patch.object(auto, "query_voicemeeter_hd_inputs", return_value=("LBL", 0xABCD)),
                mock.patch.object(auto, "detect_install_prefix", return_value=str(exe)),
                mock.patch.object(auto, "snapshot_key", side_effect=fake_snapshot),
                mock.patch.object(auto, "write_backup_file", side_effect=fake_backup_obj) as backup_mock,
                mock.patch.object(auto, "apply_values") as apply_mock,
                mock.patch.object(
                    auto, "compute_hash", return_value=(b"body", bytes(range(16)), 0x123)
                ),
                mock.patch.object(auto, "write_pair", side_effect=fake_write),
            ):
                result = auto.run_once(
                    fresh=fresh, dry_run=False, exe_path=exe, log_path=log_path
                )
                log_text = log_path.read_text(encoding="utf-8")
            return result, log_text, order, backup_mock.call_count, apply_mock

    def test_nochange_skips_backup_and_write(self):
        result, log_text, order, backups, _apply = self._run(
            initial={"date": DATE_OK, "hash": HASH_OK},
            fresh=False,
            existing_dt=datetime(2026, 1, 8, 12, 54, 56, 518000),
        )
        self.assertTrue(result.ok)
        self.assertFalse(result.changed)
        self.assertIsNone(result.backup_path)
        self.assertEqual(order, [])
        self.assertEqual(backups, 0)
        self.assertIn("NOCHANGE", log_text)

    def test_backup_failure_aborts_before_write(self):
        result, log_text, order, backups, _apply = self._run(
            initial={"date": "01/01/2020-00:00:00.000", "hash": "{AAAAAAAAAAAAAAAA-BBBBBBBBBBBBBBBB}"},
            fresh=True,
            existing_dt=None,
            backup_fail=True,
        )
        self.assertFalse(result.ok)
        self.assertIn("backup", result.error)
        self.assertEqual(order, ["backup"])  # write never attempted
        self.assertIn("FAIL: backup", log_text)

    def test_write_failure_rolls_back_from_snapshot(self):
        result, log_text, order, backups, apply_mock = self._run(
            initial={"date": "01/01/2020-00:00:00.000", "hash": "{AAAAAAAAAAAAAAAA-BBBBBBBBBBBBBBBB}"},
            fresh=True,
            existing_dt=None,
            write_fail=True,
        )
        self.assertFalse(result.ok)
        self.assertIsNotNone(result.backup_path)
        self.assertEqual(order, ["backup", "write"])
        self.assertEqual(apply_mock.call_count, 1)
        self.assertIn("ROLLBACK ok", log_text)

    def test_lock_contention_returns_not_ok(self):
        import msvcrt
        import tempfile

        import voicemeeter_autostart as auto

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            log_path = base / "run.log"
            lock_path = base / "run.lock"
            holder = open(lock_path, "a+b")
            try:
                msvcrt.locking(holder.fileno(), msvcrt.LK_NBLCK, 1)
                result = auto.run_once(
                    fresh=True, dry_run=True, exe_path=base / "x.exe", log_path=log_path
                )
            finally:
                try:
                    holder.seek(0)
                    msvcrt.locking(holder.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
                holder.close()
        self.assertFalse(result.ok)
        self.assertIn("lock", result.error)


@unittest.skipUnless(sys.platform == "win32", "voicemeeter_genius imports winreg")
class TestGeniusBackupRestoreCli(unittest.TestCase):
    def _args(self, **kw):
        import argparse

        return argparse.Namespace(**kw)

    def test_backup_writes_file_to_out(self):
        import voicemeeter_genius as genius

        vb = _vb()
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "meu-backup.json"
            with mock.patch.object(genius, "snapshot_locations", return_value=_sample_backup(vb)):
                rc = genius.cmd_backup(self._args(out=out))
            self.assertEqual(rc, 0)
            self.assertEqual(vb.read_backup_file(out), _sample_backup(vb))

    def test_backup_no_install_writes_nothing(self):
        import voicemeeter_genius as genius

        vb = _vb()
        ghost = vb.RegistryBackup(
            schema=1,
            created_at="2026-12-24T15:30:45.123-03:00",
            origin="genius backup",
            entries=(
                vb.KeySnapshot(
                    hive_name="HKLM",
                    subkey=SUB_WOW64,
                    exists=False,
                    values=(
                        vb.ValueSnapshot("vbDateInst", False, None, None),
                        vb.ValueSnapshot("vbCheckInst", False, None, None),
                    ),
                ),
            ),
        )
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "x.json"
            with mock.patch.object(genius, "snapshot_locations", return_value=ghost):
                rc = genius.cmd_backup(self._args(out=out))
            self.assertEqual(rc, 1)
            self.assertFalse(out.exists())

    def _write_sample(self, td):
        vb = _vb()
        path = Path(td) / "backup.json"
        vb.write_backup_file(_sample_backup(vb), path)
        return path

    def test_restore_dry_run_calls_restore_dry(self):
        import voicemeeter_genius as genius
        from voicemeeter_backup import RestoreResult

        with tempfile.TemporaryDirectory() as td:
            path = self._write_sample(td)
            fake = mock.Mock(
                return_value=RestoreResult(
                    dry_run=True, written_locations=("HKLM\\X",), deleted_values=0,
                    skipped_locations=(),
                )
            )
            with mock.patch.object(genius, "restore_backup", fake):
                rc = genius.cmd_restore(
                    self._args(file=path, dry_run=True, yes=False, force=False, backup_dir=None)
                )
            self.assertEqual(rc, 0)
            self.assertTrue(fake.call_args.kwargs.get("dry_run"))

    def test_restore_without_yes_never_calls_restore(self):
        import voicemeeter_genius as genius

        with tempfile.TemporaryDirectory() as td:
            path = self._write_sample(td)
            with mock.patch.object(genius, "restore_backup") as fake:
                rc = genius.cmd_restore(
                    self._args(file=path, dry_run=False, yes=False, force=False, backup_dir=None)
                )
            self.assertEqual(rc, 2)
            fake.assert_not_called()

    def test_restore_yes_requires_elevation(self):
        import voicemeeter_genius as genius

        with tempfile.TemporaryDirectory() as td:
            path = self._write_sample(td)
            with (
                mock.patch.object(genius, "_is_elevated", return_value=False),
                mock.patch.object(genius, "restore_backup") as fake,
            ):
                rc = genius.cmd_restore(
                    self._args(file=path, dry_run=False, yes=True, force=False, backup_dir=Path(td))
                )
            self.assertEqual(rc, 2)
            fake.assert_not_called()

    def test_restore_yes_elevated_applies(self):
        import voicemeeter_genius as genius
        from voicemeeter_backup import RestoreResult

        with tempfile.TemporaryDirectory() as td:
            path = self._write_sample(td)
            fake = mock.Mock(
                return_value=RestoreResult(
                    dry_run=False, written_locations=("HKLM\\X",), deleted_values=1,
                    skipped_locations=(), pre_restore_path=Path(td) / "pre.json",
                )
            )
            with (
                mock.patch.object(genius, "_is_elevated", return_value=True),
                mock.patch.object(genius, "restore_backup", fake),
            ):
                rc = genius.cmd_restore(
                    self._args(file=path, dry_run=False, yes=True, force=False, backup_dir=Path(td))
                )
            self.assertEqual(rc, 0)
            self.assertFalse(fake.call_args.kwargs.get("dry_run", False))

    def test_restore_missing_and_invalid_files(self):
        import voicemeeter_genius as genius

        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "nope.json"
            rc = genius.cmd_restore(
                self._args(file=missing, dry_run=False, yes=True, force=False, backup_dir=None)
            )
            self.assertEqual(rc, 1)
            bad = Path(td) / "bad.json"
            bad.write_text("{oops", encoding="utf-8")
            rc = genius.cmd_restore(
                self._args(file=bad, dry_run=False, yes=True, force=False, backup_dir=None)
            )
            self.assertEqual(rc, 2)


@unittest.skipUnless(sys.platform == "win32", "voicemeeter_genius imports winreg")
class TestDiagnoseDumpRedact(unittest.TestCase):
    SAMPLE = (
        "Windows user: 'pedro.silva'\n"
        "SystemRoot: 'C:\\Windows'\n"
        "HD label (local_870): 'KINGSTON SA400S37240G'\n"
        "HD serial (local_3834): 0xBEC8AD56\n"
        "HD string: HD:KINGSTON SA400S37240G(0xBEC8AD56)\n"
        "Hash prefix (install path): 'C:\\Users\\pedro.silva\\Downloads\\setup.exe'\n"
        "  vbDateInst  = '24/12/2026-12:44:12.199'\n"
        "  vbCheckInst = '{CB0AFB99536630B3-231C52FD5885D594}'\n"
        "  Match registry hash: YES\n"
        "[2026-12-24T09:15:00.123] START user='pedro.silva' label='KINGSTON SA400S37240G' serial=0xBEC8AD56\n"
    )

    def test_redact_masks_fingerprint_but_keeps_verdict(self):
        import voicemeeter_genius as genius

        out = genius.redact_text(self.SAMPLE)
        for secret in ("BEC8AD56", "pedro.silva", "KINGSTON", "CB0AFB99536630B3", "12:44:12.199"):
            self.assertNotIn(secret, out)
        self.assertIn("0x********", out)
        self.assertIn("{<redacted>}", out)
        self.assertIn("<USER>", out)
        self.assertIn("24/12/2026-<time>", out)
        self.assertIn("Match registry hash: YES", out)

    def _run_main(self, extra_argv, dump_path):
        import contextlib
        import io

        import voicemeeter_genius as genius

        def fake_diagnose(args):
            print(self.SAMPLE, end="")
            return 0

        argv = ["voicemeeter_genius.py", "diagnose", "--dump", str(dump_path), *extra_argv]
        with (
            mock.patch.object(genius, "cmd_diagnose", fake_diagnose),
            mock.patch.object(genius, "_check_native_environment", return_value=None),
            mock.patch.object(sys, "argv", argv),
            contextlib.redirect_stdout(io.StringIO()) as captured,
        ):
            rc = genius.main()
        return rc, captured.getvalue()

    def test_dump_is_redacted_by_default(self):
        with tempfile.TemporaryDirectory() as td:
            dump = Path(td) / "dump.txt"
            rc, stdout = self._run_main([], dump)
            self.assertEqual(rc, 0)
            self.assertIn("diagnose dump written:", stdout)
            content = dump.read_text(encoding="utf-8")
            self.assertNotIn("BEC8AD56", content)
            self.assertIn("0x********", content)
            self.assertIn("revise mesmo assim", content)  # warning header inside the file

    def test_dump_show_sensitive_keeps_data_with_warning(self):
        with tempfile.TemporaryDirectory() as td:
            dump = Path(td) / "dump.txt"
            rc, _stdout = self._run_main(["--show-sensitive"], dump)
            self.assertEqual(rc, 0)
            content = dump.read_text(encoding="utf-8")
            self.assertIn("BEC8AD56", content)
            self.assertIn("NAO cole em issue publica", content)

    def test_dump_write_failure_returns_1(self):
        with tempfile.TemporaryDirectory() as td:
            blocker = Path(td) / "blocker"
            blocker.write_text("x", encoding="utf-8")
            dump = blocker / "dump.txt"  # parent is a file: mkdir must fail
            rc, _stdout = self._run_main([], dump)
            self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
