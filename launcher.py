# language: Python, file: launcher.py, target: Windows 10/11 32-bit
import ctypes
import msvcrt
import os
import random
import shutil
import sys
import time
import traceback
from pathlib import Path

_CORE_DIR = Path(__file__).resolve().parent / "core"
if _CORE_DIR.is_dir() and str(_CORE_DIR) not in sys.path:
    sys.path.insert(0, str(_CORE_DIR))

import voicemeeter_autostart


def _enable_ansi() -> None:
    if sys.platform != "win32":
        return
    try:
        k32 = ctypes.windll.kernel32
        handle = k32.GetStdHandle(-11)
        mode = ctypes.c_ulong()
        if k32.GetConsoleMode(handle, ctypes.byref(mode)):
            k32.SetConsoleMode(handle, mode.value | 0x0004)
    except Exception:
        pass


def _is_pt() -> bool:
    if sys.platform != "win32":
        return False
    try:
        k32 = ctypes.windll.kernel32
        return (k32.GetUserDefaultUILanguage() & 0xFF) == 0x16 or (k32.GetUserDefaultLCID() & 0xFF) == 0x16
    except Exception:
        return False


IS_PT = _is_pt()

TXT = {
    "subtitle": ">> POTATO EDITION // AUTO-RVA KEYGEN (WIN 10/11) <<",
    "author": "Autor:" if IS_PT else "Author:",
    "repo": "Repo :",
    "s1": "Caçando o Voicemeeter8Setup.exe na máquina..." if IS_PT else "Hunting down Voicemeeter8Setup.exe on your rig...",
    "s2": "Checando dependências e ambiente 32-bit..." if IS_PT else "Checking 32-bit runtime & dependencies...",
    "s3": "Escaneando binário e resolvendo RVAs na força do ódio..." if IS_PT else "Scanning binary & resolving RVAs by pure willpower...",
    "s4": "Gravando a data nova no Registro do Windows..." if IS_PT else "Writing fresh install date to Windows Registry...",
    "err_exe": "Não achei o Voicemeeter8Setup.exe nem em Program Files." if IS_PT else "Could not find Voicemeeter8Setup.exe in Program Files.",
    "ok_status": "ATIVADO COM SUCESSO" if IS_PT else "ACTIVATED SUCCESSFULLY",
    "fail_status": "FALHA AO GRAVAR (RODE COMO ADMIN)" if IS_PT else "WRITE FAILED (RUN AS ADMIN)",
    "lbl_data": "Data   :" if IS_PT else "Date   :",
    "lbl_disco": "Disco  :" if IS_PT else "Disk   :",
    "lbl_backup": "Backup :" if IS_PT else "Backup :",
    "done": "Fecha e abre o Voicemeeter Potato que já era." if IS_PT else "Restart Voicemeeter Potato and you're good to go.",
    "exit": "Pressione Enter para sair..." if IS_PT else "Press Enter to exit...",
}

C_CYAN = "\033[96m"
C_MAG = "\033[95m"
C_GREEN = "\033[92m"
C_YELLOW = "\033[93m"
C_RED = "\033[91m"
C_WHITE = "\033[97m"
C_DIM = "\033[90m"
C_BOLD = "\033[1m"
C_RESET = "\033[0m"

ASCII_ART = [
    r" __     __    _                                _            ",
    r" \ \   / /__ (_) ___ ___ _ __ ___   ___  ___| |_ ___ _ __ ",
    r"  \ \ / / _ \| |/ __/ _ \ '_ ` _ \ / _ \/ _ \ __/ _ \ '__|",
    r"   \ V / (_) | | (_|  __/ | | | | |  __/  __/ ||  __/ |   ",
    r"    \_/ \___/|_|\___\___|_| |_| |_|\___|\___|\__\___|_|   ",
]


def _glitch_line(text: str) -> None:
    chars = "@#$%&*01<>[]/\\~"
    for _ in range(6):
        glitched = "".join(
            random.choice(chars) if random.random() < 0.35 and c != " " else c
            for c in text
        )
        color = random.choice((C_CYAN, C_MAG, C_YELLOW))
        sys.stdout.write(f"\r  {color}{C_BOLD}{glitched}{C_RESET}")
        sys.stdout.flush()
        time.sleep(0.045)
    sys.stdout.write(f"\r  {C_MAG}{C_BOLD}{text}{C_RESET}\n")
    sys.stdout.flush()


def _box_row(left_plain: str, left_colored: str, border_color: str, vbar: str = "│", width: int = 64) -> str:
    pad = max(0, width - len(left_plain))
    return f"  {border_color}{vbar}{C_RESET} {left_colored}{' ' * pad} {border_color}{vbar}{C_RESET}"


def _banner() -> None:
    print()
    for i, line in enumerate(ASCII_ART):
        color = C_CYAN if i < 3 else C_MAG
        print(f"  {color}{C_BOLD}{line}{C_RESET}")
        time.sleep(0.04)
    print()
    _glitch_line(TXT["subtitle"])
    w = 64
    repo_url = "github.com/pedrofoggiato/voicemeeter-potato-desbloqueio"
    print(f"  {C_DIM}┌{'─' * (w + 2)}┐{C_RESET}")
    print(_box_row(f"{TXT['author']} pedrofoggiato", f"{C_WHITE}{TXT['author']}{C_RESET} {C_CYAN}pedrofoggiato{C_RESET}", C_DIM, "│", w))
    print(_box_row(f"{TXT['repo']} {repo_url}", f"{C_WHITE}{TXT['repo']}{C_RESET} {C_DIM}{repo_url}{C_RESET}", C_DIM, "│", w))
    print(f"  {C_DIM}└{'─' * (w + 2)}┘{C_RESET}\n")


def _progress_step(step: str, msg: str, duration: float = 0.65) -> None:
    spinner = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]
    steps = 16
    for i in range(steps + 1):
        pct = int((i / steps) * 100)
        bar = "█" * i + "░" * (steps - i)
        sp = spinner[i % len(spinner)]
        sys.stdout.write(
            f"\r  {C_YELLOW}{step}{C_RESET} {C_CYAN}{sp}{C_RESET} {msg} "
            f"{C_DIM}[{C_MAG}{bar}{C_DIM}] {pct:3d}%{C_RESET}"
        )
        sys.stdout.flush()
        time.sleep(duration / steps)
    sys.stdout.write(f"\r  {C_GREEN}{step} ✓{C_RESET} {msg} {' ' * 26}\n")
    sys.stdout.flush()


def _cache_exe_path(base_dir: Path) -> Path:
    local = base_dir / "Voicemeeter8Setup.exe"
    if local.exists():
        return local
    cache_root = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("TEMP") or str(base_dir))
    cache_dir = cache_root / "voicemeeter_ativador"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / "Voicemeeter8Setup.exe"


def _ensure_setup_exe(target: Path) -> bool:
    if target.exists():
        return True
    for candidate in (
        Path(r"C:\Program Files (x86)\VB\Voicemeeter\Voicemeeter8Setup.exe"),
        Path(r"C:\Program Files\VB\Voicemeeter\Voicemeeter8Setup.exe"),
    ):
        if candidate.exists():
            shutil.copy2(candidate, target)
            return True
    return False


def _print_result_card(result) -> None:
    date_val = result.date_str or "-"
    hash_val = result.hash_str or "-"
    disk_val = f"{result.hd_label} (0x{result.hd_serial:08X})" if result.hd_label else "-"

    status_plain = TXT["ok_status"] if result.ok else TXT["fail_status"]
    status_col = f"{C_GREEN}{C_BOLD}{status_plain}{C_RESET}" if result.ok else f"{C_RED}{C_BOLD}{status_plain}{C_RESET}"
    w = 64
    print(f"\n  {C_CYAN}╔{'═' * (w + 2)}╗{C_RESET}")
    print(_box_row(f"Status : {status_plain}", f"{C_WHITE}Status :{C_RESET} {status_col}", C_CYAN, "║", w))
    print(_box_row(f"{TXT['lbl_data']} {date_val}", f"{C_WHITE}{TXT['lbl_data']}{C_RESET} {C_YELLOW}{date_val}{C_RESET}", C_CYAN, "║", w))
    print(_box_row(f"Hash   : {hash_val}", f"{C_WHITE}Hash   :{C_RESET} {C_MAG}{hash_val}{C_RESET}", C_CYAN, "║", w))
    print(_box_row(f"{TXT['lbl_disco']} {disk_val}", f"{C_WHITE}{TXT['lbl_disco']}{C_RESET} {C_DIM}{disk_val}{C_RESET}", C_CYAN, "║", w))
    if getattr(result, "backup_path", None):
        bname = Path(result.backup_path).name
        print(_box_row(f"{TXT['lbl_backup']} {bname}", f"{C_WHITE}{TXT['lbl_backup']}{C_RESET} {C_DIM}{bname}{C_RESET}", C_CYAN, "║", w))
    print(f"  {C_CYAN}╚{'═' * (w + 2)}╝{C_RESET}\n")


def _star_loop() -> None:
    msg = (
        "Se te ajudou, deixa uma ★ no repo! (Enter/Ctrl+C para sair)"
        if IS_PT
        else "If this helped, drop a ★ on the repo! (Enter/Ctrl+C to exit)"
    )
    stars = ["★", "☆", "✦", "✧"]
    colors = [C_YELLOW, C_CYAN, C_MAG, C_GREEN]
    idx = 0
    while True:
        if msvcrt.kbhit():
            msvcrt.getwch()
            break
        s = stars[idx % len(stars)]
        c = colors[idx % len(colors)]
        sys.stdout.write(f"\r  {c}{C_BOLD}{s} {msg} {s}{C_RESET}   ")
        sys.stdout.flush()
        time.sleep(0.22)
        idx += 1
    print()


def main() -> int:
    _enable_ansi()
    _banner()
    base_dir = (
        Path(sys.executable).resolve().parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent
    )

    exe_path = _cache_exe_path(base_dir)
    log_path = base_dir / "voicemeeter_autostart.log"

    _progress_step("[1/4]", TXT["s1"], 1.6)
    if not _ensure_setup_exe(exe_path):
        print(f"\n  {C_RED}[ERRO]{C_RESET} {TXT['err_exe']}")
        input(f"\n  {C_DIM}{TXT['exit']}{C_RESET}")
        return 1

    _progress_step("[2/4]", TXT["s2"], 1.4)
    _progress_step("[3/4]", TXT["s3"], 2.0)

    result = voicemeeter_autostart.run_once(
        fresh=True, dry_run=False, exe_path=exe_path, log_path=log_path
    )
    rc = 0 if result.ok else 1

    _progress_step("[4/4]", TXT["s4"], 1.4)
    _print_result_card(result)

    if rc == 0:
        print(f"  {C_GREEN}{TXT['done']}{C_RESET}\n")
    _star_loop()
    return rc


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        input("\nPress Enter to exit...")
        raise SystemExit(1)
