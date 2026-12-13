"""BepInEx checks for Unity games whose mods are BepInEx plugins (Valheim, TCG Card Shop Simulator).

BepInEx itself sits in the game folder: winhttp.dll and doorstop_config.ini next to the game's .exe,
plus BepInEx/core. Without them no plugin loads. Two copies of the same plugin .dll (for example an
old and a new version in different folders) make BepInEx skip one with a duplicate-plugin error."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path


def installed(game_root: Path) -> bool:
    return (game_root / "winhttp.dll").is_file() and (game_root / "BepInEx" / "core").is_dir()


def _dlls(plugins: Path) -> list[Path]:
    try:
        return [p for p in plugins.rglob("*.dll") if p.is_file()]
    except OSError:
        return []


def analyze_bepinex(game_name: str, plugins: Path) -> list[dict]:
    out = []
    root = plugins.parent.parent
    dlls = _dlls(plugins)
    if dlls and not installed(root):
        out.append({
            "severity": "critical",
            "title": "BepInEx isn't installed",
            "detail": f"There are {len(dlls)} plugin(s) in BepInEx\\plugins, but BepInEx itself (winhttp.dll and "
                      f"the BepInEx\\core folder next to the game's .exe) is missing, so {game_name} won't load any "
                      "of them.",
            "fix": "Download the BepInEx pack for this game (see Get mods) and unzip it into the game folder, or "
                   "drop its zip on the Mods page. Then start the game once.",
            "mods": [],
        })
    by_name: dict[str, list[Path]] = defaultdict(list)
    for p in dlls:
        by_name[p.name.lower()].append(p)
    for copies in by_name.values():
        if len(copies) > 1:
            where = "\n".join(f"  - {c.relative_to(plugins)}" for c in copies[:6])
            tops = sorted({c.relative_to(plugins).parts[0] for c in copies})
            out.append({
                "severity": "warning",
                "title": "Same plugin installed twice",
                "detail": f"{copies[0].name} is in BepInEx\\plugins more than once:\n{where}\nBepInEx loads only "
                          "one of them, and it may not be the newest.",
                "fix": "Keep the newest copy and turn off the other mod folder.",
                "mods": tops,
            })
    return out
