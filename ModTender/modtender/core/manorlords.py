"""Manor Lords checks.

Manor Lords has no official mod support yet. Mods are Unreal Engine 5 .pak files in
ManorLords/Content/Paks/~mods (the folder is made by hand). Newer mods ship as three files with the
same name: mod.pak, mod.utoc and mod.ucas. All three are needed: a set with a piece missing doesn't
load, or crashes the game. Mod names usually end in _P, which makes the game prefer the mod's files
over its own. Script mods (Lua/DLL) need the UE4SS loader in ManorLords/Binaries/Win64."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

PARTS = (".pak", ".utoc", ".ucas")


def game_root(mods_dir: Path) -> Path:
    """ManorLords/ (the folder holding Content and Binaries) from .../ManorLords/Content/Paks/~mods."""
    return mods_dir.parent.parent.parent


def _files(folder: Path) -> list[Path]:
    try:
        return [p for p in folder.iterdir() if p.is_file()]
    except OSError:
        return []


def _incomplete(mods_dir: Path) -> list[tuple[str, list[str], list[str]]]:
    """(name, parts present, parts missing) for every mod whose .pak/.utoc/.ucas set is incomplete."""
    sets: dict[str, dict[str, Path]] = defaultdict(dict)
    for p in _files(mods_dir):
        if p.suffix.lower() in PARTS:
            sets[p.stem.lower()][p.suffix.lower()] = p
    out = []
    for parts in sets.values():
        have = set(parts)
        if have == {".pak"} or have == set(PARTS):
            continue  # a classic single .pak, or a complete UE5 set
        missing = [e for e in PARTS if e not in have]
        name = next(iter(parts.values())).stem
        out.append((name, sorted(have), missing))
    return out


def _ue4ss(root: Path) -> tuple[bool, list[str]]:
    """(is UE4SS installed, script mods waiting for it)."""
    win64 = root / "Binaries" / "Win64"
    installed = any((win64 / p).is_file() for p in ("UE4SS.dll", "ue4ss/UE4SS.dll", "dwmapi.dll"))
    mods = []
    for folder in (win64 / "Mods", win64 / "ue4ss" / "Mods"):
        try:
            mods += [d.name for d in folder.iterdir()
                     if d.is_dir() and d.name not in {"shared", "Keybinds", "BPModLoaderMod", "BPML_GenericFunctions",
                                                      "ConsoleCommandsMod", "ConsoleEnablerMod", "CheatManagerEnablerMod",
                                                      "LineTraceMod", "SplitScreenMod", "ActorDumperMod", "jsbLuaProfilerMod"}]
        except OSError:
            pass
    return installed, mods


def analyze_manorlords(mods: list, mods_dir: Path) -> list[dict]:
    out = []
    for name, have, missing in _incomplete(mods_dir):
        out.append({
            "severity": "critical",
            "title": "Mod is missing some of its files",
            "detail": f"{name} has {', '.join(have)} but no {', '.join(missing)}. Newer Manor Lords mods are three "
                      "files with the same name (.pak, .utoc and .ucas), and the game needs all of them. With a piece "
                      "missing the mod doesn't load, or the game crashes while starting.",
            "fix": "Download the mod again and copy all of its files into ~mods, or turn this one off.",
            "mods": [m.name for m in mods if Path(m.name).stem.lower() == name.lower()],
        })

    paks = [m for m in mods if m.enabled and not m.workshop and m.name.lower().endswith(".pak")]
    no_p = [m for m in paks if not Path(m.name).stem.endswith("_P")]
    if no_p:
        lines = "\n".join(f"  - {m.name}" for m in no_p[:20])
        out.append({
            "severity": "info",
            "title": "Mods without _P at the end of their name",
            "detail": "Unreal Engine prefers a mod's files over the game's own only when the mod's name ends in _P. "
                      f"These might not change anything in game:\n{lines}",
            "fix": "If one of these doesn't seem to work, rename it so the name ends in _P (for example "
                   "MyMod.pak → MyMod_P.pak, and the same for its .utoc and .ucas).",
            "mods": [m.name for m in no_p],
        })

    # A mod dropped straight into Paks instead of ~mods: still loads, but is easy to forget when the game updates.
    loose = [p.name for p in _files(mods_dir.parent) if p.suffix.lower() == ".pak" and p.stem.endswith("_P")]
    if loose:
        out.append({
            "severity": "warning",
            "title": "Mods outside the ~mods folder",
            "detail": "These look like mods but sit in Content\\Paks with the game's own files, so ModTender can't "
                      "manage, back up or turn them off:\n" + "\n".join(f"  - {n}" for n in loose[:20]),
            "fix": "Move them (with their .utoc and .ucas, if they have them) into the ~mods folder.",
            "mods": [],
        })

    installed, script_mods = _ue4ss(game_root(mods_dir))
    if script_mods and not installed:
        out.append({
            "severity": "warning",
            "title": "Script mods without UE4SS",
            "detail": f"{len(script_mods)} script mod(s) are in Binaries\\Win64\\Mods ({', '.join(script_mods[:6])}"
                      f"{'…' if len(script_mods) > 6 else ''}), but the UE4SS mod loader isn't installed, so they "
                      "won't run.",
            "fix": "Install the RE-UE4SS build made for Manor Lords (on Nexus Mods) into ManorLords\\Binaries\\Win64.",
            "mods": [],
        })
    return out
