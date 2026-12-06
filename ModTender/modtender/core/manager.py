"""Enable/disable mods by moving them in and out of the game's mod folder (always reversible)."""
from __future__ import annotations

import shutil
from pathlib import Path

from . import paths
from .games import Game, companion_files
from .log import log
from .scanner import Mod


class ModActionError(Exception):
    pass


def _move(src: Path, dest_dir: Path, game: Game | None = None) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    extra = companion_files(game.definition, src) if game else []
    for p in [src, *extra]:
        if (dest_dir / p.name).exists():
            raise ModActionError(f"'{p.name}' already exists in {dest_dir}. Remove or rename one of them first.")
    dest = dest_dir / src.name
    shutil.move(str(src), str(dest))
    for p in extra:  # mod.utoc / mod.ucas go wherever mod.pak goes
        shutil.move(str(p), str(dest_dir / p.name))
    return dest


def disable_mod(game: Game, mod: Mod) -> Path:
    if mod.workshop:
        raise ModActionError(f"'{mod.display_name}' comes from the Steam Workshop. Unsubscribe on Steam to remove it.")
    if mod.protected:
        raise ModActionError(f"'{mod.name}' is a base game file and can't be disabled.")
    if not mod.enabled:
        return mod.path
    dest = _move(mod.path, paths.disabled_dir(game.id), game)
    log.info("[%s] Disabled %s", game.id, mod.name)
    return dest


def enable_mod(game: Game, mod: Mod) -> Path:
    if mod.enabled:
        return mod.path
    dest = _move(mod.path, game.mods_dir, game)
    log.info("[%s] Enabled %s", game.id, mod.name)
    return dest
