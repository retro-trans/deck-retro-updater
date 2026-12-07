"""Find retro-trans translated games on a Steam Deck and update them in place.

Recognition, routing, downloads and patch verification are done by the official
retro_trans library (retro-trans/retro-trans-tools). This module adds the
Deck-specific parts: where games live, staging on a roomy drive, swapping the
verified result into the ROM folder, backups, and keeping saves/ES-DE metadata.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from retro_trans import catalog as C
from retro_trans.chd import is_chd
from retro_trans.core import PatchError, Cancelled

HOME = Path.home()
SYSTEMS = ('psx', 'ps2', 'psp', 'dreamcast', 'gc', 'nds', 'ps3')
SYSTEM_NAMES = {'pc': 'PC', 'disc': 'Disc image', 'psx': 'PS1', 'ps2': 'PS2', 'psp': 'PSP', 'dreamcast': 'Dreamcast',
                'gc': 'GameCube', 'nds': 'NDS', 'ps3': 'PS3', 'steam': 'Steam (PC)'}
CONFIG_PATH = HOME / '.config/deck-retro-updater/config.json'
CHUNK = 4 * 1024 * 1024
SPACE_MARGIN = 512 * 1024 * 1024


# --------------------------------------------------------------------------- config

def _mounts():
    root = Path('/run/media') / os.environ.get('USER', 'deck')
    try:
        return [p for p in root.iterdir() if p.is_dir() and os.path.ismount(p)]
    except OSError:
        return []


def default_work_dir():
    """Largest removable drive (SD card) if any, else ~/.cache."""
    best, free = None, 0
    for m in _mounts():
        try:
            f = shutil.disk_usage(m).free
        except OSError:
            continue
        if f > free and f > 20 * 1024**3:
            best, free = m, f
    return str((best / 'retro-trans-updater') if best else HOME / '.cache/deck-retro-updater')


DEFAULTS = {
    'work_dir': None,          # staging, download cache and backups
    'keep_backups': True,      # move replaced versions to work_dir/backups
    'rename_to_version': True, # "(English v0.1.62)" -> "(English v0.1.64)"
    'extra_rom_roots': [],     # more .../Emulation/roms style folders
    'scan_steam': True,
    'extra_folders': [],       # "Add folder": any layout, system taken from the catalog
}

# catalog platform label -> EmuDeck/ES-DE system folder name
PLATFORM_SYSTEMS = {'ps1': 'psx', 'psx': 'psx', 'ps2': 'ps2', 'psp': 'psp', 'dreamcast': 'dreamcast',
                    'gamecube': 'gc', 'nds': 'nds', 'ps3': 'ps3', 'pc': 'pc', 'windows pc': 'pc'}


def system_for_node(node):
    plat = getattr(node, 'platform', None) or getattr(getattr(node, 'binary', None), 'platform', '') or ''
    return PLATFORM_SYSTEMS.get(str(plat).strip().lower(), 'disc')


def add_folder(cfg, folder):
    folder = str(Path(folder).expanduser().resolve())
    if folder not in cfg.setdefault('extra_folders', []):
        cfg['extra_folders'].append(folder)
        save_config(cfg)
    return folder


def remove_folder(cfg, folder):
    if folder in cfg.get('extra_folders', []):
        cfg['extra_folders'].remove(folder)
        save_config(cfg)


def load_config():
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(CONFIG_PATH.read_text()))
    except (OSError, ValueError):
        pass
    if not cfg['work_dir']:
        cfg['work_dir'] = default_work_dir()
    return cfg


def save_config(cfg):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2))


def prepare_environment(cfg):
    """Must run before any retro_trans download/extract: keeps caches off /home."""
    work = Path(cfg['work_dir'])
    work.mkdir(parents=True, exist_ok=True)
    os.environ['RETRO_TRANS_DATA_DIR'] = str(work)
    return work


# --------------------------------------------------------------------------- model

@dataclass
class Game:
    path: Path                 # file (or CUE/GDI descriptor) that was recognized
    system: str
    node: object = None        # retro_trans Binary / CombinedSource / DcpSource / SolutionSource
    plan: object = None
    status: str = ''           # 'update', 'current', 'unchecked', 'error'
    note: str = ''
    candidates: list = field(default_factory=list)

    @property
    def name(self):
        n = getattr(self.node, 'game_name', None)
        if n:
            return n
        b = getattr(self.node, 'binary', None)
        if getattr(b, 'game_name', None):
            return b.game_name
        for _, part in (getattr(self.node, 'found', None) or {}).values():  # multi-file games
            if getattr(part, 'game_name', None):
                return part.game_name
        return self.path.stem

    @property
    def installed(self):
        v = getattr(self.node, 'version', None)
        return v if isinstance(v, str) else '?'

    @property
    def latest(self):
        return target_version(self.plan) if self.plan else self.installed

    @property
    def kind(self):
        t = type(self.node).__name__
        return {'CombinedSource': 'combined', 'DcpSource': 'dcp', 'SolutionSource': 'folder'}.get(t, 'file')

    @property
    def key(self):
        return str(self.path)


def target_version(plan):
    t = getattr(plan, 'target', None)
    if t is not None and getattr(t, 'version', None):
        return t.version
    return getattr(plan, 'version', '?')


def plan_for(cat, node):
    """Return (plan or None, status, note)."""
    try:
        plan = cat.plan(node)
    except PatchError as exc:
        msg = str(exc)
        if 'No upgrade path' in msg or 'already' in msg:
            return None, 'current', ''
        return None, 'error', msg
    if not getattr(plan, 'edges', ()):
        return None, 'current', ''
    if C.version_key(target_version(plan)) <= C.version_key(getattr(node, 'version', '0') or '0'):
        return None, 'current', ''
    return plan, 'update', getattr(plan, 'summary', '')


# --------------------------------------------------------------------------- scanning

def _expand(value):
    value = value.strip().strip('"\'').replace('"', '').replace("'", '')
    value = value.replace('${HOME}', str(HOME)).replace('$HOME', str(HOME))
    return Path(os.path.expanduser(value))


def emudeck_setting(name):
    """Read a path EmuDeck recorded (romsPath, savesPath, ...), if any."""
    for f in (HOME / '.config/EmuDeck/settings.sh', HOME / 'emudeck/settings.sh'):
        try:
            m = re.search(r'^\s*{}=(.+)$'.format(name), f.read_text(errors='replace'), re.M)
        except OSError:
            continue
        if m:
            return _expand(m.group(1))
    return None


def esde_rom_directory():
    for f in (HOME / 'ES-DE/settings/es_settings.xml', HOME / '.emulationstation/es_settings.xml'):
        try:
            m = re.search(r'name="ROMDirectory"\s+value="([^"]*)"', f.read_text(errors='replace'))
        except OSError:
            continue
        if m and m.group(1):
            return _expand(html.unescape(m.group(1)).replace('~', str(HOME), 1))
    return None


def saves_root():
    return emudeck_setting('savesPath') or HOME / 'Emulation/saves'


def rom_roots(cfg):
    roots = [p for p in (emudeck_setting('romsPath'), esde_rom_directory()) if p]
    roots += [HOME / 'Emulation/roms']
    roots += [m / 'Emulation/roms' for m in _mounts()]
    roots += [Path(p) for p in cfg.get('extra_rom_roots', [])]
    seen, out = set(), []
    for r in roots:
        try:
            rr = r.resolve()
        except OSError:
            continue
        if rr.is_dir() and rr not in seen:
            seen.add(rr)
            out.append(r)
    return out


def steam_game_dirs():
    libs = {HOME / '.local/share/Steam'}
    vdf = HOME / '.local/share/Steam/steamapps/libraryfolders.vdf'
    try:
        libs.update(Path(p) for p in re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(errors='replace')))
    except OSError:
        pass
    out = []
    for lib in libs:
        common = lib / 'steamapps/common'
        if common.is_dir():
            out += [d for d in sorted(common.iterdir()) if d.is_dir() and not d.name.startswith(('Proton', 'Steam'))]
    return out


def _walk_dirs(root, depth=4):
    yield root
    if depth <= 0:
        return
    try:
        children = sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink() and not p.name.startswith('.'))
    except OSError:
        return
    for c in children:
        yield from _walk_dirs(c, depth - 1)


class ChdCache:
    """CHD identification needs a full extraction, so remember the answer."""

    def __init__(self, work):
        self.path = Path(work) / 'chd-identities.json'
        try:
            self.data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.data = {}

    @staticmethod
    def _stamp(p):
        st = p.stat()
        return [st.st_size, st.st_mtime_ns]

    def get(self, p):
        e = self.data.get(str(p))
        if e and e['stamp'] == self._stamp(p):
            return [tuple(i) for i in e['ids']]
        return None

    def put(self, p, ids):
        self.data[str(p)] = {'stamp': self._stamp(p), 'ids': [list(i) for i in ids]}
        tmp = self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps(self.data, indent=1))
        os.replace(tmp, self.path)


def _pick(cat, path, system, nodes):
    """Several catalog identities can match one file; prefer the best upgrade."""
    best = None
    for node in nodes:
        plan, status, note = plan_for(cat, node)
        g = Game(Path(path), system_for_node(node) if system == 'auto' else system, node, plan, status, note)
        rank = (status == 'update', C.version_key(g.latest) if status == 'update' else C.version_key(g.installed))
        if best is None or rank > best[0]:
            best = (rank, g)
    return best[1]


def scan(cfg, cat, progress=None, cancel=None, deep_chd=False):
    """Return a list of Game. Never modifies anything except the CHD id cache."""
    work = Path(cfg['work_dir'])
    chd_cache = ChdCache(work)
    found = {}
    dirs = []
    for root in rom_roots(cfg):
        for system in SYSTEMS:
            base = root / system
            if base.is_dir():
                dirs += [(system, d) for d in _walk_dirs(base)]
    if cfg.get('scan_steam', True):
        dirs += [('steam', d) for d in steam_game_dirs()]
    # user-added folders: any layout, walked deeper; skip folders already covered above
    seen = set()
    for _, d in dirs:
        try:
            seen.add(d.resolve())
        except OSError:
            pass
    for folder in cfg.get('extra_folders', []):
        base = Path(folder)
        if not base.is_dir():
            _report(progress, 'Added folder not available (SD card removed?): ' + folder)
            continue
        for d in _walk_dirs(base, depth=6):
            try:
                rd = d.resolve()
            except OSError:
                continue
            if rd not in seen:
                seen.add(rd)
                dirs.append(('auto', d))

    for i, (system, d) in enumerate(dirs):
        if cancel is not None and cancel.is_set():
            raise Cancelled('Scan cancelled.')
        _report(progress, 'Scanning ' + _short(d), i / max(len(dirs), 1))
        try:
            results = C.scan_root(d, cat, cancel=cancel, defer_chd=True)
        except Cancelled:
            raise
        except (PatchError, OSError) as exc:
            _report(progress, 'Skipped {}: {}'.format(_short(d), exc))
            continue
        grouped = {}
        for path, node in results:
            if type(node).__name__ in ('ChdSource', 'RvzSource'):
                continue
            grouped.setdefault(str(path), []).append(node)
        for p, nodes in grouped.items():
            found[p] = _pick(cat, p, system, nodes)
        # CHDs: SHA-1 hint is checked by the library; otherwise identify via cache / deep check
        if system == 'steam':
            continue
        try:
            chds = [f for f in sorted(d.iterdir()) if f.is_file() and f.suffix.lower() == '.chd' and is_chd(f)]
        except OSError:
            chds = []
        for f in chds:
            if str(f) in found:
                continue
            ids = chd_cache.get(f)
            if ids is None and deep_chd:
                _report(progress, 'Unpacking {} to identify it (temporary, on {})'.format(f.name, work))
                try:
                    nodes = C._recognize_binary(f, cat, cancel, progress)
                    ids = [n.id for n in nodes]
                    chd_cache.put(f, ids)
                except Cancelled:
                    raise
                except (PatchError, OSError) as exc:
                    found[str(f)] = Game(f, 'disc' if system == 'auto' else system, status='error', note=str(exc))
                    continue
            if ids is None:
                found[str(f)] = Game(f, 'disc' if system == 'auto' else system, status='unchecked',
                                     note='CHD must be unpacked to identify it. Use "Check CHDs".')
            elif ids:
                nodes = [cat.nodes[i] for i in ids if i in cat.nodes]
                if nodes:
                    found[str(f)] = _pick(cat, f, system, nodes)
            # ids == [] -> not a retro-trans game; leave it out
    _report(progress, 'Scan complete', 1)
    order = {'update': 0, 'unchecked': 1, 'error': 2, 'current': 3}
    return sorted(found.values(), key=lambda g: (order.get(g.status, 9), g.system, g.name.lower()))


# --------------------------------------------------------------------------- updating

VERSION_TAG = re.compile(r'(\(\s*English\s+v?)([0-9][0-9A-Za-z.\-]*)(\s*\))', re.I)


def new_filename(old_name, version, rename=True):
    if not rename:
        return old_name
    p = Path(old_name)
    stem, ext = p.stem, p.suffix
    if VERSION_TAG.search(stem):
        stem = VERSION_TAG.sub(lambda m: m.group(1) + version + m.group(3), stem, count=1)
    elif re.search(r'\bv\d+(\.\d+)+\b', stem):
        stem = re.sub(r'\bv\d+(\.\d+)+\b', 'v' + version, stem, count=1)
    else:
        stem = stem + ' (English v{})'.format(version)
    return stem + ext


def _copy_verified(src, dst, cancel=None, progress=None, label=''):
    """Copy src -> dst, then re-read dst and compare SHA-256."""
    size = src.stat().st_size
    h, done = hashlib.sha256(), 0
    with open(src, 'rb') as a, open(dst, 'wb') as b:
        while True:
            if cancel is not None and cancel.is_set():
                raise Cancelled('Cancelled during install. Your game was not changed.')
            chunk = a.read(CHUNK)
            if not chunk:
                break
            h.update(chunk)
            b.write(chunk)
            done += len(chunk)
            _report(progress, 'Copying ' + label, done / max(size, 1) * 0.5)
        b.flush()
        os.fsync(b.fileno())
    h2, done = hashlib.sha256(), 0
    with open(dst, 'rb') as b:
        while True:
            chunk = b.read(CHUNK)
            if not chunk:
                break
            h2.update(chunk)
            done += len(chunk)
            _report(progress, 'Verifying copy of ' + label, 0.5 + done / max(size, 1) * 0.5)
    if h.digest() != h2.digest():
        raise PatchError('Copy of {} failed verification; the game was not changed.'.format(label))


def _retire(path, backup_dir, keep):
    """Move a replaced file/folder into backups (or delete it)."""
    if keep:
        backup_dir.mkdir(parents=True, exist_ok=True)
        dest = backup_dir / path.name
        shutil.move(str(path), str(dest))
        return dest
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()
    return None


def _cue_files_for(binfile):
    out = []
    for cue in binfile.parent.glob('*.cue'):
        try:
            text = cue.read_text(errors='replace')
        except OSError:
            continue
        if '"{}"'.format(binfile.name) in text:
            out.append((cue, text))
    return out


def _rewrite_text_refs(folder, pattern, old, new, backup_dir, keep, log):
    for f in folder.glob(pattern):
        try:
            text = f.read_text(errors='replace')
        except OSError:
            continue
        if old in text:
            if keep:
                backup_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, backup_dir / f.name)
            f.write_text(text.replace(old, new))
            log('Updated reference in ' + f.name)


def esde_running():
    """True only if an ES-DE executable (AppImage or binary) is running."""
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit():
            continue
        try:
            argv0 = (proc / 'cmdline').read_bytes().split(b'\0', 1)[0].decode(errors='replace')
            comm = (proc / 'comm').read_text().strip()
        except OSError:
            continue
        exe = os.path.basename(argv0).lower()
        if comm.lower() == 'es-de' or exe in ('es-de', 'es-de.appimage'):
            return True
    return False


def update_esde_gamelist(system, old_rel, new_rel, log):
    """Keep ES-DE playtime/metadata when a ROM file is renamed."""
    gl = HOME / 'ES-DE/gamelists' / system / 'gamelist.xml'
    if not gl.is_file():
        return
    if esde_running():
        log('ES-DE is running, so its gamelist was not edited (ES-DE would overwrite it). '
            'The game will appear as a new entry; playtime for the old name stays with the old entry.')
        return
    text = gl.read_text(encoding='utf-8')
    old_tag = '<path>./{}</path>'.format(html.escape(old_rel, quote=False))
    if old_tag not in text:
        return
    shutil.copy2(gl, gl.with_suffix('.xml.before-retro-update'))
    text = text.replace(old_tag, '<path>./{}</path>'.format(html.escape(new_rel, quote=False)))
    old_name = '<name>{}</name>'.format(html.escape(Path(old_rel).stem, quote=False))
    new_name = '<name>{}</name>'.format(html.escape(Path(new_rel).stem, quote=False))
    text = text.replace(old_name, new_name)
    gl.write_text(text, encoding='utf-8')
    log('Updated ES-DE gamelist entry (playtime kept).')


def carry_over_saves(old_stem, new_stem, log):
    """Copy filename-keyed saves (RetroArch .srm, DuckStation per-game cards, ...)."""
    if old_stem == new_stem:
        return
    root = saves_root()
    if not root.is_dir():
        return
    copied = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
        if dirpath.count(os.sep) - str(root).count(os.sep) > 5:
            dirnames[:] = []
            continue
        for fn in filenames:
            if not fn.startswith(old_stem):
                continue
            rest = fn[len(old_stem):]
            if not rest or rest[0] not in '._':
                continue
            src = Path(dirpath) / fn
            dst = Path(dirpath) / (new_stem + rest)
            try:
                if dst.exists() or src.stat().st_size > 256 * 1024**2:
                    continue
                shutil.copy2(src, dst)
                copied += 1
                log('Copied save {} -> {}'.format(fn, dst.name))
            except OSError as exc:
                log('Could not copy save {}: {}'.format(fn, exc))
    if not copied:
        log('No filename-based saves needed copying.')


def update_game(cfg, cat, game, progress=None, cancel=None, log=print):
    """Download, patch and verify on the work drive, then swap into place."""
    if game.status != 'update' or game.plan is None:
        raise PatchError('{} has no update to apply.'.format(game.name))
    work = Path(cfg['work_dir'])
    keep = cfg.get('keep_backups', True)
    stamp = _dt.datetime.now().strftime('%Y%m%d-%H%M%S')
    version = game.latest
    stage_root = work / 'stage'
    stage_root.mkdir(parents=True, exist_ok=True)
    stage = Path(_mkdtemp(stage_root, stamp))
    backup_dir = work / 'backups' / game.system / '{} {} ({} to {})'.format(stamp, _safe(game.name), game.installed, version)
    src = game.path
    log('Updating {} {} -> {}'.format(game.name, game.installed, version))
    try:
        if game.kind == 'file':
            chd_out = is_chd(src)
            name = new_filename(src.name, version, cfg.get('rename_to_version', True))
            output = stage / name
            result = Path(C.apply_plan(src, output, game.plan, cat, cancel=cancel, progress=progress, chd_output=chd_out))
            _install_file(game, result, name, backup_dir, keep, progress, cancel, log)
        elif game.kind == 'combined':
            output = stage / src.name
            result = Path(C.apply_plan(src, output, game.plan, cat, cancel=cancel, progress=progress))
            _install_file(game, result, src.name, backup_dir, keep, progress, cancel, log, rename_side_effects=False)
        elif game.kind == 'folder':
            # Multi-file solution (e.g. a PC game folder): the library writes only the
            # changed/declared files, keeping subfolders. Put each one into the game's
            # own folder; never replace the folder itself.
            root = Path(game.node.root)
            result = Path(C.apply_plan(root, stage / 'result', game.plan, cat, cancel=cancel, progress=progress))
            _install_overlay(result, root, backup_dir, keep, progress, cancel, log)
        else:  # Dreamcast DCP: rebuilt disc folder replaces the disc folder
            folder = src.parent
            output = stage / folder.name
            result = Path(C.apply_plan(src, output, game.plan, cat, cancel=cancel, progress=progress))
            _install_folder(game, result, folder, backup_dir, keep, progress, cancel, log)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    log('Done: {} is now {}.{}'.format(game.name, version,
        ' Backup: ' + str(backup_dir) if keep and backup_dir.exists() else ''))
    if game.system == 'steam':
        log('Note: Steam "Verify integrity of game files" or a Steam update would restore the Japanese executable.')
    if game.system == 'ps3':
        log('PS3: delete the game\'s old installation data in RPCS3 (dev_hdd0/game/<ID>_DATA), not your saves, before playing.')
    return backup_dir


def _install_file(game, result, final_name, backup_dir, keep, progress, cancel, log, rename_side_effects=True):
    src = game.path
    dest_dir = src.parent
    final = dest_dir / final_name
    size = result.stat().st_size
    if shutil.disk_usage(dest_dir).free < size + SPACE_MARGIN:
        raise PatchError('Not enough free space in {} to install the {:.1f} GB update.'.format(dest_dir, size / 1024**3))
    if final.exists() and final != src:
        raise PatchError('{} already exists; refusing to overwrite it.'.format(final))
    partial = dest_dir / ('.' + final_name + '.retro-update-partial')
    try:
        _copy_verified(result, partial, cancel, progress, final_name)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    # point of no return: retire old file(s), then publish the new one
    cues = _cue_files_for(src) if src.suffix.lower() == '.bin' else []
    _retire(src, backup_dir, keep)
    os.replace(partial, final)
    log('Installed ' + final.name)
    if not rename_side_effects:
        return
    renamed = [(src, final)]
    for cue, text in cues:
        new_cue = dest_dir / (Path(final_name).stem + '.cue')
        if new_cue.exists() and new_cue != cue:
            log('Kept existing {}; it was not rewritten.'.format(new_cue.name))
            continue
        _retire(cue, backup_dir, keep)
        new_cue.write_text(text.replace('"{}"'.format(src.name), '"{}"'.format(final_name)))
        log('Wrote ' + new_cue.name)
        renamed.append((cue, new_cue))
    esde_root = esde_system_root(src, game.system)
    for old, new in renamed:
        if old.name == new.name:
            continue
        _rewrite_text_refs(dest_dir, '*.m3u', old.name, new.name, backup_dir, keep, log)
        if esde_root:
            update_esde_gamelist(game.system, os.path.relpath(old, esde_root), os.path.relpath(new, esde_root), log)
    if final.name != src.name:
        carry_over_saves(src.stem, final.stem, log)


def _install_overlay(result, root, backup_dir, keep, progress, cancel, log):
    """Copy every file of result into root at the same relative path.

    All new files are copied and verified next to their targets first; only then are
    the old files moved to backup_dir (same relative paths) and the new ones put in
    place. A failure or cancel before that point leaves the game untouched.
    """
    root = Path(root)
    files = sorted(f for f in result.rglob('*') if f.is_file())
    if not files:
        raise PatchError('The patch produced no files.')
    rels = [f.relative_to(result) for f in files]
    for rel in rels:
        target = (root / rel).resolve()
        if root.resolve() not in target.parents:
            raise PatchError('Refusing to write outside the game folder: ' + str(rel))
    size = sum(f.stat().st_size for f in files)
    if shutil.disk_usage(root).free < size + SPACE_MARGIN:
        raise PatchError('Not enough free space in {} for the {:.1f} GB update.'.format(root, size / 1024**3))
    partials = []
    try:
        for f, rel in zip(files, rels):
            dest = root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            partial = dest.with_name('.' + dest.name + '.retro-update-partial')
            partials.append((partial, dest, rel))
            _copy_verified(f, partial, cancel, progress, str(rel))
    except BaseException:
        for partial, _, _ in partials:
            partial.unlink(missing_ok=True)
        raise
    for partial, dest, rel in partials:
        if dest.exists():
            if keep:
                b = backup_dir / rel
                b.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dest), str(b))
            else:
                dest.unlink()
        os.replace(partial, dest)
        log('Installed ' + str(rel))


def _install_folder(game, result, folder, backup_dir, keep, progress, cancel, log):
    size = sum(f.stat().st_size for f in result.rglob('*') if f.is_file())
    if shutil.disk_usage(folder.parent).free < size + SPACE_MARGIN:
        raise PatchError('Not enough free space to install the {:.1f} GB update.'.format(size / 1024**3))
    partial = folder.parent / ('.' + folder.name + '.retro-update-partial')
    if partial.exists():
        shutil.rmtree(partial)
    partial.mkdir()
    try:
        for f in sorted(result.rglob('*')):
            rel = f.relative_to(result)
            if f.is_dir():
                (partial / rel).mkdir(parents=True, exist_ok=True)
            else:
                _copy_verified(f, partial / rel, cancel, progress, str(rel))
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    old_desc = game.path.name
    _retire(folder, backup_dir, keep)
    os.replace(partial, folder)
    log('Installed new disc folder ' + folder.name)
    descs = sorted(p.name for p in folder.iterdir() if p.suffix.lower() in ('.gdi', '.cue', '.chd'))
    if descs and old_desc not in descs:
        _rewrite_text_refs(folder.parent, '*.m3u', old_desc, descs[0], backup_dir, keep, log)


def esde_system_root(path, system):
    """ES-DE's folder for this system if the file is inside it, else None."""
    roots = [p for p in (esde_rom_directory(), emudeck_setting('romsPath'), HOME / 'Emulation/roms') if p]
    for r in roots:
        base = r / system
        try:
            path.resolve().relative_to(base.resolve())
            return base
        except (ValueError, OSError):
            continue
    return None


def _system_root(path, system):
    for parent in path.parents:
        if parent.name == system:
            return parent
    return path.parent


def _mkdtemp(parent, prefix):
    import tempfile
    return tempfile.mkdtemp(prefix=prefix + '-', dir=str(parent))


def _safe(s):
    return re.sub(r'[\\/:*?"<>|]+', '-', s).strip()


def _short(p):
    try:
        return str(Path(p).relative_to(HOME))
    except ValueError:
        return str(p)


def _report(progress, message, fraction=None):
    if progress:
        progress(message, fraction)


def clean_stale_stage(cfg):
    """Remove staging left by a crash or power loss (never touches backups)."""
    st = Path(cfg['work_dir']) / 'stage'
    if st.is_dir():
        for d in st.iterdir():
            shutil.rmtree(d, ignore_errors=True)


def refresh_catalog(progress=None):
    try:
        _report(progress, 'Downloading the latest retro-trans catalog...')
        cat = C.refresh_catalog()
        return cat, 'Catalog updated ({} releases).'.format(len(cat.data['releases']))
    except Exception as exc:  # offline etc.: fall back to cache/bundled
        return C.load_catalog(), 'Could not refresh catalog ({}); using the cached copy.'.format(exc)
