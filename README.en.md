# Voicemeeter Potato: `vbDateInst` / `vbCheckInst`

[Português](README.md) | **English**

![Windows](https://img.shields.io/badge/Windows-10%20%2F%2011-0078D6?style=flat-square&logo=windows)
![Python](https://img.shields.io/badge/Python-3.12%2B%2032--bit-3776AB?style=flat-square&logo=python&logoColor=white)
![Voicemeeter](https://img.shields.io/badge/Voicemeeter%20Potato-Auto--RVA-orange?style=flat-square)

Generates and refreshes the `vbDateInst` / `vbCheckInst` pair in the Windows Registry for **Voicemeeter Potato**, reproducing the native `Voicemeeter8Setup.exe` hash (`FUN_00402940`) **byte-for-byte**.

> **Conscience check:**
> This project exists to help people who are broke right now and just need to use Voicemeeter Potato without sitting through the 10-second nag screen every time it opens.
> Now, if you can afford it and use this every day for work, streaming, or music production: **stop being cheap and do the bare minimum**. An official license is literally **$10** (the price of a burger) on the [VB-Audio shop](https://shop.vb-audio.com/) and unlocks it forever. Support the devs who built the tool you rely on.

---

## Quick start

1. Install **Python 3.12+ (32-bit)** (e.g. [Python 3.12.3 32-bit](https://www.python.org/ftp/python/3.12.3/python-3.12.3.exe)).
   > `Voicemeeter8Setup.exe` is a 32-bit PE binary, so Python **must** be 32-bit too.
2. Double-click **`setup_e_rodar.bat`**. It requests Admin (UAC) automatically, finds your 32-bit Python, installs `pefile` if missing, copies `Voicemeeter8Setup.exe` from Program Files, and writes the fresh `vbDateInst` / `vbCheckInst` pair to the Registry.
3. Restart Voicemeeter Potato and you're good to go.

---

## Ready-to-run executable (Release)

Don't want to install Python? Grab **`voicemeeter_ativador.exe`** from the [Releases page](https://github.com/pedrofoggiato/voicemeeter-potato-desbloqueio/releases): download, run it (it asks for Admin automatically), and restart Voicemeeter Potato.

> Automatic **PT-BR** or **EN** interface based on your Windows language.

Want to build from source? Python 3.12 32-bit:

```powershell
py -3.12-32 -m pip install pyinstaller pefile
py -3.12-32 -m PyInstaller --onefile --uac-admin --icon assets\app.ico --paths core --name voicemeeter_ativador launcher.py
```

Output lands in `dist\voicemeeter_ativador.exe`.

---

## Version compatibility

`core/voicemeeter_hash_native.py` has **auto-RVA detection** (`_resolve_rvas`) so it doesn't break on new updates:

- If the default offsets don't match your installed `Voicemeeter8Setup.exe` (verified up to **`3.1.3.0`**, e.g. `3.1.2.2` and `3.1.3.0`), it scans the PE for the `FUN_00402940` signature and resolves the global variable addresses automatically. Builds from **`3.1.3.4`** onward are still under investigation as VB-Audio changed the internal hash routine.

---

## Manual commands

Use your 32-bit `python.exe` (or `py -3.12-32`):

| Command | Description |
|---|---|
| `python.exe voicemeeter_genius.py extract` | Reads `vbDateInst`, `vbCheckInst`, and `UninstallString` from Registry |
| `python.exe voicemeeter_genius.py backup` | Saves the current pair to a JSON backup in `backups\` |
| `python.exe voicemeeter_genius.py restore backups\<file>.json --yes` | Restores a backup (as Admin; without `--yes` it only previews) |
| `python.exe voicemeeter_genius.py diagnose --dump dump.txt` | Saves a redacted `diagnose` dump ready to paste into an issue |
| `python.exe voicemeeter_genius.py validate --from-registry` | Verifies our generator reproduces the Registry hash byte-for-byte |
| `python.exe voicemeeter_genius.py now` | Generates and prints a fresh pair for the current time |
| `python.exe voicemeeter_genius.py diagnose` | Full diagnostics (Python, disk, EXE, Registry, and log) |
| `python.exe voicemeeter_autostart.py --fresh` | Writes the current date/hash directly to the Registry *(requires Admin)* |

---

## Auto-refresh on logon (optional)

- **Enable:** run `install_autostart.bat` **as Administrator** (registers `VoicemeeterAutogen` in Task Scheduler running as `SYSTEM` on every logon).
- **Disable:** run `uninstall_autostart.bat` **as Administrator**.
- **Log:** saved to `voicemeeter_autostart.log` in the same folder.
- **Backup:** before writing a new pair, autostart saves the current one to `backups\`. To roll back: `voicemeeter_genius.py restore <file> --yes` as Administrator.

---

## Project structure

```text
.
├── launcher.py                    # release executable (UI + activation)
├── voicemeeter_genius.py          # main CLI
├── voicemeeter_autostart.py       # registry writer + log
├── setup_e_rodar.bat              # full setup + registry write
├── install_autostart.bat          # registers Task Scheduler job
├── uninstall_autostart.bat        # removes Task Scheduler job
├── assets/
│   └── app.ico                    # executable icon
├── core/                          # internal modules (RVA, payload, backup, disk)
└── tests/                         # automated tests
```

---

## Preview

<table>
  <tr>
    <td><img src="assets/preview_progress.png" alt="Running"></td>
    <td><img src="assets/preview_done.png" alt="Activated"></td>
  </tr>
</table>

---

## Troubleshooting

- **Still seeing the countdown on startup:** close Voicemeeter completely (including the system tray icon) and reopen it after running `setup_e_rodar.bat`.
- **`WinError 193`:** you ran it with 64-bit Python. Install **32-bit** Python and try again.
- **Registry permission error:** run `setup_e_rodar.bat` or `voicemeeter_autostart.py --fresh` as Administrator.
