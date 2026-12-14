"""Install downloaded mod files into a game's mods folder.

ModTender works out what the download is and where its parts belong:
  - a file the game uses directly (.jar, .zip for Farming Simulator, .package, .pak...) is copied in,
  - a .zip is unpacked when the game wants folders (Stardew, RimWorld, Witcher 3) or loose files
    (Skyrim/Fallout Data, Valheim plugins, a Minecraft .jar inside a zip),
  - Cyberpunk downloads that mirror the game's folders (archive/, bin/, r6/...) go to the game folder,
  - Thunderstore packages (Valheim) put their plugins folder into BepInEx/plugins/<mod>.
Anything already there with the same name is moved to ModTender's quarantine first, never overwritten."""
from __future__ import annotations

import re
import shutil
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .log import log

CYBERPUNK_ROOTS = {"archive", "bin", "r6", "red4ext", "mods", "engine"}
UNSUPPORTED_ARCHIVES = {".rar": "RAR", ".7z": "7-Zip"}


class InstallError(Exception):
    pass


@dataclass
class InstallResult:
    installed: list[str] = field(default_factory=list)  # what ended up in the game, in plain words
    replaced: list[str] = field(default_factory=list)  # older copies moved to quarantine
    problems: list[str] = field(default_factory=list)  # files that weren't installed, and why
    scanned: str = ""  # which antivirus checked the files, or why they couldn't be checked


def install(game, files: list[Path], scan: bool = True) -> InstallResult:
    result = InstallResult()
    if getattr(game, "workshop_only", False):
        result.problems.append(f"{game.name} only uses Steam Workshop mods. Subscribe to mods on Steam instead.")
        return result
    game.mods_dir.mkdir(parents=True, exist_ok=True)
    for src in files:
        if scan and Path(src).is_file():
            from . import virusscan
            verdict = virusscan.scan_file(Path(src))
            if verdict.flagged:
                result.problems.append(f"{Path(src).name}: {verdict.engine or 'your antivirus'} flagged it as "
                                       f"{verdict.threat or 'harmful'}, so it was NOT installed. Delete it from "
                                       "your Downloads.")
                log.warning("[%s] Blocked install of %s: %s", game.id, src, verdict.threat)
                continue
            if verdict.status == virusscan.CLEAN:
                result.scanned = f"Checked with {verdict.engine}: no threats found."
                import hashlib
                try:
                    virusscan.remember(hashlib.sha1(Path(src).read_bytes()).hexdigest(), verdict)
                except OSError:
                    pass
            elif not result.scanned:
                result.scanned = f"Couldn't check for viruses: {verdict.detail or 'no antivirus answered'}."
        try:
            _install_one(game, Path(src), result)
        except InstallError as exc:
            result.problems.append(f"{Path(src).name}: {exc}")
        except (OSError, zipfile.BadZipFile) as exc:
            result.problems.append(f"{Path(src).name}: couldn't install it ({exc})")
    log.info("[%s] Installed %d item(s), replaced %d, %d problem(s)", game.id, len(result.installed),
             len(result.replaced), len(result.problems))
    return result


# ---------------------------------------------------------------- deciding what to do

def _install_one(game, src: Path, result: InstallResult) -> None:
    gdef = game.definition
    exts = {e.lower() for e in gdef.extensions}
    ext = src.suffix.lower()
    if not src.is_file():
        if src.is_dir() and gdef.allow_folders:
            name = src.name if src.name.startswith(gdef.folder_prefix) else gdef.folder_prefix + src.name
            _place_tree(game, src, game.mods_dir / name, result)
            result.installed.append(f"{name} (folder)")
            return
        raise InstallError("drop the downloaded file, not a folder" if src.is_dir() else "file not found")
    if ext in UNSUPPORTED_ARCHIVES:
        raise InstallError(f"ModTender can't open {UNSUPPORTED_ARCHIVES[ext]} files yet. Extract it with "
                           "7-Zip or WinRAR, then drop what's inside.")
    if ext in exts or (not exts and ext != ".zip"):
        _copy(game, src, game.mods_dir / src.name, result)
        result.installed.append(src.name)
        return
    if ext != ".zip":
        raise InstallError(f"{game.name} doesn't use {ext or 'this kind of'} files.")
    with zipfile.ZipFile(src) as zf:
        members = _safe_members(zf)
        if not members:
            raise InstallError("the zip is empty")
        lower = [m.lower() for m in members]
        if any(m.endswith("fomod/moduleconfig.xml") for m in lower):
            raise InstallError("this mod has an installer with options (FOMOD). Install it with Vortex or "
                               "Mod Organizer 2 so you can pick the options.")
        if gdef.id == "cyberpunk":
            return _cyberpunk(game, src, zf, members, result)
        if gdef.id in ("skyrimse", "fallout4"):
            return _bethesda(game, src, zf, members, result)
        if gdef.id in ("valheim", "tcgshop"):
            return _bepinex(game, src, zf, members, result)
        if gdef.id == "manorlords":
            return _manorlords(game, src, zf, members, result)
        if gdef.allow_folders:
            return _folders(game, src, zf, members, result)
        # Loose files the game uses directly, packed in a zip (e.g. a Minecraft .jar or Sims .package).
        usable = [m for m in members if PurePosixPath(m).suffix.lower() in exts]
        if not usable:
            raise InstallError(f"nothing inside this zip is a file {game.name} uses.")
        main = [m for m in usable if not re.match(r"^.+_\d{3}\.vpk$", PurePosixPath(m).name, re.I)]
        for m in usable:
            hint = src.stem if len(main) == 1 else ""  # one mod in the zip: name it after the download
            _extract(game, zf, m, game.mods_dir / PurePosixPath(m).name, result, hint=hint)
            result.installed.append(f"{src.stem} ({PurePosixPath(m).name})" if hint else PurePosixPath(m).name)


def _manorlords(game, src, zf, members, result) -> None:
    """Pak mods (.pak + .utoc + .ucas) go flat into ~mods. A zip laid out from the game folder
    (ManorLords/Content/..., ManorLords/Binaries/...) is unpacked there. UE4SS script mods
    (Mods/<Name>/Scripts/main.lua) go to Binaries/Win64's Mods folder."""
    from .manorlords import game_root
    root = game_root(game.mods_dir)
    lower = [m.lower() for m in members]
    if any(m.startswith("manorlords/") for m in lower):
        for m in members:
            if m.lower().startswith("manorlords/"):
                _extract(game, zf, m, root.parent / m, result)
        result.installed.append(f"{src.stem} (into the game folder)")
        return
    # UE4SS script mods: Mods/<Name>/Scripts/main.lua (or dlls/main.dll). Take the whole Mods/<Name> folder.
    names = sorted({re.search(r"(?:^|/)mods/([^/]+)/(?:scripts|dlls)/", l).group(1)
                    for l in lower if re.search(r"(?:^|/)mods/[^/]+/(?:scripts|dlls)/", l)})
    scripts = []
    if names:
        win64 = root / "Binaries" / "Win64"
        mods_home = win64 / "ue4ss" / "Mods" if (win64 / "ue4ss").is_dir() else win64 / "Mods"
        for m, l in zip(members, lower):
            hit = re.search(r"(?:^|/)mods/([^/]+)/", l)
            if hit and hit.group(1) in names and not l.endswith((".pak", ".utoc", ".ucas")):
                rel = m[hit.start(1):]
                _extract(game, zf, m, mods_home / rel, result)
                scripts.append(m)
        for low in names:
            folder = next((p for p in mods_home.iterdir() if p.name.lower() == low), None)
            if folder and not (folder / "enabled.txt").exists():
                (folder / "enabled.txt").write_text("", encoding="utf-8")  # UE4SS only runs mods marked enabled
            result.installed.append(f"{folder.name if folder else low} (UE4SS script mod)")
    paks = [m for m in members if PurePosixPath(m).suffix.lower() in (".pak", ".utoc", ".ucas")]
    for m in paks:
        _extract(game, zf, m, game.mods_dir / PurePosixPath(m).name, result)
    stems = sorted({PurePosixPath(m).stem for m in paks})
    result.installed += [f"{s} ({', '.join(sorted(PurePosixPath(m).suffix for m in paks if PurePosixPath(m).stem == s))})"
                         for s in stems]
    if not paks and not scripts:
        raise InstallError("couldn't find a .pak or a script mod in this zip. Check the mod's install instructions.")


def _cyberpunk(game, src, zf, members, result) -> None:
    root = game.mods_dir.parents[2] if len(game.mods_dir.parents) > 2 else None
    tops = {PurePosixPath(m).parts[0].lower() for m in members}
    if root and tops & CYBERPUNK_ROOTS:
        for m in members:
            _extract(game, zf, m, root / m, result)
        result.installed.append(f"{src.stem} ({len(members)} files into the game folder)")
        return
    archives = [m for m in members if m.lower().endswith((".archive", ".xl"))]
    if not archives:
        raise InstallError("couldn't tell where this mod's files go. Check its install instructions.")
    for m in archives:
        _extract(game, zf, m, game.mods_dir / PurePosixPath(m).name, result)
        result.installed.append(PurePosixPath(m).name)


def _bethesda(game, src, zf, members, result) -> None:
    prefix = _common_prefix(members, "data")
    count = 0
    for m in members:
        rel = m[len(prefix):] if prefix else m
        if rel and not rel.lower().startswith(("readme", "fomod/")):
            _extract(game, zf, m, game.mods_dir / rel, result)
            count += 1
    result.installed.append(f"{src.stem} ({count} files into Data)")


# BepInEx's own loader files, which sit next to the game's .exe (some packs ship version.dll as well).
LOADER_FILES = ("winhttp.dll", "version.dll", "doorstop_config.ini", ".doorstop_version")


def _bepinex(game, src, zf, members, result) -> None:
    # Laid out from inside BepInEx (plugins/..., patchers/..., config/...): unpack into BepInEx as-is.
    tops = {m.split("/", 1)[0].lower() for m in members}
    if tops <= {"plugins", "patchers", "config"}:
        bep = game.mods_dir.parent
        for m in members:
            _extract(game, zf, m, bep / m, result)
        result.installed.append(f"{src.stem} (into the game's BepInEx folder)")
        return
    def plugin_rel(m: str) -> str | None:
        parts = PurePosixPath(m).parts
        low = [p.lower() for p in parts]
        return "/".join(parts[low.index("plugins") + 1:]) if "plugins" in low[:-1] else None

    # A zip laid out from the game folder (BepInEx/plugins/..., BepInEx/patchers/..., BepInEx/config/...):
    # unpack it into the game folder the way its author laid it out. Card packs rely on this: they add
    # files to another mod's folder (BepInEx/plugins/TextureReplacer/objects_textures/...).
    low = [m.lower() for m in members]
    starts = [l.find("bepinex/") for l in low]
    if any(i >= 0 for i in starts):
        root = game.mods_dir.parent.parent  # .../<game>/BepInEx/plugins -> .../<game>
        bad = [m for m, i in zip(members, starts) if i < 0 and not m.lower().endswith(
            ("readme.md", "readme.txt", "changelog.md", "manifest.json", "icon.png"))]
        if bad and all(PurePosixPath(m).name.lower() in LOADER_FILES + ("changelog.txt",) for m in bad):
            bad = []  # BepInEx itself: its loader files sit next to the game's .exe
        if not bad:
            for m, i in zip(members, starts):
                if i >= 0:
                    _extract(game, zf, m, root / m[i:], result)
                elif PurePosixPath(m).name.lower() in LOADER_FILES:
                    _extract(game, zf, m, root / PurePosixPath(m).name, result)
            result.installed.append(f"{src.stem} (into the game's BepInEx folder)")
            return
    folder = game.mods_dir / src.stem
    plugin_files = [(m, plugin_rel(m)) for m in members if plugin_rel(m)]
    if plugin_files:  # Thunderstore package: manifest.json, icon.png, plugins/...
        _move_aside(game, folder, result)
        for m, rel in plugin_files:
            _extract(game, zf, m, folder / rel, result, aside=False)
        result.installed.append(f"{src.stem} (plugin folder)")
        return
    if not any(m.lower().endswith(".dll") for m in members):
        raise InstallError("there's no plugin (.dll) inside this zip.")
    prefix = _common_prefix(members)
    extras = ("manifest.json", "icon.png", "readme.md", "changelog.md")
    if prefix.strip("/") and "/" not in prefix.strip("/"):
        folder = game.mods_dir / prefix.strip("/")  # the zip holds one folder: keep its name (TextureReplacer)
    _move_aside(game, folder, result)
    for m in members:
        rel = m[len(prefix):]
        if rel.lower() not in extras:
            _extract(game, zf, m, folder / rel, result, aside=False)
    result.installed.append(f"{folder.name} (plugin folder)")


def _folders(game, src, zf, members, result) -> None:
    tops = {PurePosixPath(m).parts[0] for m in members}
    all_dirs = all(len(PurePosixPath(m).parts) > 1 for m in members)
    prefix = game.definition.folder_prefix  # Arma 3 / DayZ only see folders named @Something
    if prefix and {t.lower() for t in tops} & {"addons", "keys", "mod.cpp", "meta.cpp"}:
        all_dirs = False  # the zip holds one mod's insides (addons/, keys/): put them in one @folder

    def named(top: str) -> str:
        return top if not prefix or top.startswith(prefix) else prefix + top

    for top in (tops if all_dirs else {src.stem}):
        _move_aside(game, game.mods_dir / named(top), result)
    for m in members:
        parts = PurePosixPath(m).parts
        rel = PurePosixPath(named(parts[0]), *parts[1:]) if all_dirs else PurePosixPath(named(src.stem), m)
        _extract(game, zf, m, game.mods_dir / rel, result, aside=False)
    names = sorted(named(t) for t in tops) if all_dirs else [named(src.stem)]
    result.installed.append(", ".join(f"{n} (folder)" for n in names))


# ---------------------------------------------------------------- file helpers

def _safe_members(zf: zipfile.ZipFile) -> list[str]:
    out = []
    zf._modtender_names = {}  # tidied name -> name in the zip (zips made on Windows can use backslashes)
    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        if name != info.filename:
            zf._modtender_names[name] = info.filename
        if info.is_dir() or not name.strip("/"):
            continue
        parts = PurePosixPath(name).parts
        if name.startswith("/") or ".." in parts or (parts and parts[0].endswith(":")):
            raise InstallError("the zip contains unsafe paths, so it wasn't installed")
        if parts[0] == "__MACOSX" or PurePosixPath(name).name in (".DS_Store", "Thumbs.db"):
            continue
        out.append(name)
    return out


def _common_prefix(members: list[str], only: str = "") -> str:
    """A single top folder every file sits in ('ModName/'), or '' if there isn't one."""
    tops = {m.split("/", 1)[0] for m in members}
    if len(tops) == 1 and all("/" in m for m in members):
        top = next(iter(tops))
        if not only or top.lower() == only:
            return top + "/"
    return ""


def _move_aside(game, target: Path, result: InstallResult) -> None:
    if target.exists():
        from .fixer import _quarantine
        _quarantine(game, target)
        result.replaced.append(target.name)


def _deadlock_name(game, dest: Path, hint: str = "") -> Path:
    """Deadlock only loads pak01_dir.vpk..pak99_dir.vpk: pick a free number, keep the original name as a label."""
    if game.definition.id != "deadlock" or dest.suffix.lower() != ".vpk":
        return dest
    from .deadlock import VALID, PART, next_free, used_numbers
    if PART.match(dest.name):
        return dest  # a data part (_000.vpk): handled by the Issues page rename
    taken = used_numbers(dest.parent)
    if VALID.match(dest.name) and not dest.exists():
        return dest
    n = next_free(taken)
    if n is None:
        raise InstallError("Deadlock can only load 99 mods (pak01 to pak99), and all numbers are used.")
    new = dest.with_name(f"pak{n:02d}_dir.vpk")
    from .labels import set_label
    label = hint or ("" if VALID.match(dest.name) else re.sub(r"_dir$", "", dest.stem))
    if label:
        set_label(game.id, new.name, label)
    return new


def _copy(game, src: Path, dest: Path, result: InstallResult) -> None:
    dest = _deadlock_name(game, dest)
    if src.resolve() == dest.resolve():
        raise InstallError("it's already in the mods folder")
    _move_aside(game, dest, result)
    shutil.copy2(src, dest)


def _extract(game, zf: zipfile.ZipFile, member: str, dest: Path, result: InstallResult, aside: bool = True,
             hint: str = "") -> None:
    dest = _deadlock_name(game, dest, hint)
    member = getattr(zf, "_modtender_names", {}).get(member, member)
    if _same_file(zf.getinfo(member), dest):
        return  # already installed exactly like this: nothing to replace
    if aside:
        _move_aside(game, dest, result)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zf.open(member) as fin, open(dest, "wb") as fout:
        shutil.copyfileobj(fin, fout)


def _same_file(info: zipfile.ZipInfo, dest: Path) -> bool:
    """True when dest already holds exactly this zip entry (same size and CRC)."""
    try:
        if not dest.is_file() or dest.stat().st_size != info.file_size:
            return False
        crc = 0
        with open(dest, "rb") as fh:
            for block in iter(lambda: fh.read(1024 * 1024), b""):
                crc = zlib.crc32(block, crc)
        return crc == info.CRC
    except OSError:
        return False


def _place_tree(game, src: Path, dest: Path, result: InstallResult) -> None:
    _move_aside(game, dest, result)
    shutil.copytree(src, dest)
