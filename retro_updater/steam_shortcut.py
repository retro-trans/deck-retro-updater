"""Add this app to Steam as a non-Steam game, so it shows up in Game Mode.

Steam keeps non-Steam games in userdata/<account>/config/shortcuts.vdf (binary
KeyValues). Steam only reads it at start-up and rewrites it on exit, so the file
is edited while Steam is closed, then Steam is started again.
"""
import os
import shutil
import struct
import subprocess
import time
import zlib
from pathlib import Path

STEAM = Path.home() / '.local/share/Steam'
APP_NAME = 'Deck Retro Updater'
STEAMID64_BASE = 76561197960265728


# ------------------------------------------------------------------ binary VDF

def _cstr(data, i):
    end = data.index(b'\0', i)
    return data[i:end].decode('utf-8', 'surrogateescape'), end + 1


def _parse_map(data, i):
    out = {}
    while True:
        t = data[i]
        i += 1
        if t == 0x08:
            return out, i
        key, i = _cstr(data, i)
        if t == 0x00:
            out[key], i = _parse_map(data, i)
        elif t == 0x01:
            out[key], i = _cstr(data, i)
        elif t == 0x02:
            out[key] = ('i32', struct.unpack_from('<i', data, i)[0]); i += 4
        elif t == 0x03:
            out[key] = ('f32', struct.unpack_from('<f', data, i)[0]); i += 4
        elif t == 0x07:
            out[key] = ('u64', struct.unpack_from('<Q', data, i)[0]); i += 8
        else:
            raise ValueError('Unknown VDF type 0x{:02x}'.format(t))


def loads(data):
    if not data:
        return {'shortcuts': {}}
    out, i = _parse_map(data, 0)
    return out


def _dump_map(m):
    b = bytearray()
    for k, v in m.items():
        key = k.encode('utf-8', 'surrogateescape') + b'\0'
        if isinstance(v, dict):
            b += b'\x00' + key + _dump_map(v)
        elif isinstance(v, str):
            b += b'\x01' + key + v.encode('utf-8', 'surrogateescape') + b'\0'
        elif isinstance(v, tuple) and v[0] == 'i32':
            b += b'\x02' + key + struct.pack('<i', v[1])
        elif isinstance(v, tuple) and v[0] == 'f32':
            b += b'\x03' + key + struct.pack('<f', v[1])
        elif isinstance(v, tuple) and v[0] == 'u64':
            b += b'\x07' + key + struct.pack('<Q', v[1])
        else:
            raise ValueError('Cannot write {!r}'.format(v))
    return bytes(b + b'\x08')


def dumps(root):
    return _dump_map(root)


# ------------------------------------------------------------------ Steam state

def steam_running():
    r = subprocess.run(['pgrep', '-x', 'steam'], capture_output=True)
    return r.returncode == 0


def in_game_mode():
    return (os.environ.get('XDG_CURRENT_DESKTOP', '').lower() == 'gamescope'
            or os.environ.get('SteamGamepadUI') == '1' or os.environ.get('SteamDeck') == '1'
            and 'gamescope' in os.environ.get('XDG_SESSION_DESKTOP', '').lower())


def account_ids():
    """Most recently logged-in account first; fall back to every userdata folder."""
    ids = []
    try:
        text = (STEAM / 'config/loginusers.vdf').read_text(errors='replace')
        import re
        for m in re.finditer(r'"(\d{17})"\s*\{([^}]*)\}', text):
            acc = str(int(m.group(1)) - STEAMID64_BASE)
            if re.search(r'"MostRecent"\s*"1"', m.group(2)):
                ids.insert(0, acc)
            else:
                ids.append(acc)
    except OSError:
        pass
    for d in sorted((STEAM / 'userdata').glob('*')):
        if d.name.isdigit() and d.name != '0' and d.name not in ids:
            ids.append(d.name)
    return [a for a in ids if (STEAM / 'userdata' / a).is_dir()]


def shortcuts_file(account):
    return STEAM / 'userdata' / account / 'config/shortcuts.vdf'


def shortcut_appid(exe, name):
    return (zlib.crc32((exe + name).encode('utf-8')) & 0xFFFFFFFF) | 0x80000000


def is_added(launcher):
    for acc in account_ids():
        try:
            root = loads(shortcuts_file(acc).read_bytes())
        except (OSError, ValueError):
            continue
        for sc in root.get('shortcuts', {}).values():
            exe = sc.get('Exe') or sc.get('exe') or ''
            if exe.strip('"') == str(launcher):
                return True
    return False


def _shutdown_steam(timeout=90):
    subprocess.run(['steam', '-shutdown'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    end = time.time() + timeout
    while time.time() < end:
        if not steam_running():
            time.sleep(2)  # let it finish writing its files
            return True
        time.sleep(1)
    return False


def _start_steam():
    env = {k: v for k, v in os.environ.items() if k != 'LD_LIBRARY_PATH'}
    subprocess.Popen(['steam'], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def add_to_steam(launcher, icon=None, log=print, art_dir=None):
    """Returns a short message. Closes and restarts Steam if it is running."""
    launcher = str(launcher)
    if in_game_mode():
        raise RuntimeError('Switch to Desktop Mode to add the app to Steam (Steam has to restart).')
    accounts = account_ids()
    if not accounts:
        raise RuntimeError('No Steam account found. Log in to Steam once, then try again.')
    if is_added(launcher):
        return 'Already in your Steam library.'
    was_running = steam_running()
    if was_running:
        log('Closing Steam to add the shortcut…')
        if not _shutdown_steam():
            raise RuntimeError('Steam did not close. Close it manually and try again.')
    try:
        exe = '"{}"'.format(launcher)
        appid = shortcut_appid(exe, APP_NAME)
        for acc in accounts[:1]:  # the account that last logged in
            path = shortcuts_file(acc)
            path.parent.mkdir(parents=True, exist_ok=True)
            data = path.read_bytes() if path.exists() else b''
            root = loads(data)
            shortcuts = root.setdefault('shortcuts', {})
            if data:
                shutil.copy2(path, path.with_name('shortcuts.vdf.before-retro-updater'))
            entry = {
                'appid': ('i32', struct.unpack('<i', struct.pack('<I', appid))[0]),
                'AppName': APP_NAME,
                'Exe': exe,
                'StartDir': '"{}"'.format(str(Path(launcher).parent)),
                'icon': str(icon or ''),
                'ShortcutPath': '',
                'LaunchOptions': '',
                'IsHidden': ('i32', 0),
                'AllowDesktopConfig': ('i32', 1),
                'AllowOverlay': ('i32', 1),
                'OpenVR': ('i32', 0),
                'Devkit': ('i32', 0),
                'DevkitGameID': '',
                'DevkitOverrideAppID': ('i32', 0),
                'LastPlayTime': ('i32', 0),
                'FlatpakAppID': '',
                'tags': {},
            }
            shortcuts[str(max([int(k) for k in shortcuts if k.isdigit()] + [-1]) + 1)] = entry
            new = dumps(root)
            if loads(new) != root:
                raise RuntimeError('Internal check failed; shortcuts.vdf was not changed.')
            tmp = path.with_suffix('.vdf.tmp')
            tmp.write_bytes(new)
            os.replace(tmp, path)
            log('Added "{}" to Steam account {}.'.format(APP_NAME, acc))
        if art_dir:
            install_art(launcher, art_dir, log)
    finally:
        if was_running:
            log('Starting Steam again…')
            _start_steam()
    return 'Added to Steam. In Game Mode it is under Library → Non-Steam.'


# ------------------------------------------------------------------ library artwork

# Steam's file names in userdata/<account>/config/grid for a non-Steam shortcut
GRID_FILES = {'cover.png': '{}p.png', 'capsule.png': '{}.png', 'hero.png': '{}_hero.png',
              'logo.png': '{}_logo.png', 'icon.png': '{}_icon.png'}


def shortcut_entries(launcher):
    """[(account, unsigned appid)] for every shortcut that runs launcher."""
    out = []
    for acc in account_ids():
        try:
            root = loads(shortcuts_file(acc).read_bytes())
        except (OSError, ValueError):
            continue
        for sc in root.get('shortcuts', {}).values():
            if (sc.get('Exe') or sc.get('exe') or '').strip('"') == str(launcher):
                appid = sc.get('appid') or sc.get('AppID')
                if isinstance(appid, tuple):
                    out.append((acc, appid[1] & 0xFFFFFFFF))
    return out


def art_installed(launcher, art_dir):
    entries = shortcut_entries(launcher)
    if not entries:
        return False
    for acc, appid in entries:
        grid = STEAM / 'userdata' / acc / 'config/grid'
        for src, pattern in GRID_FILES.items():
            dst = grid / pattern.format(appid)
            s = Path(art_dir) / src
            if not dst.is_file() or (s.is_file() and dst.stat().st_size != s.stat().st_size):
                return False
    return True


def install_art(launcher, art_dir, log=print):
    """Copy cover/capsule/hero/logo/icon into Steam's grid folder. Safe while Steam runs;
    Steam shows them the next time it loads the library (restart Steam if they don't appear)."""
    entries = shortcut_entries(launcher)
    if not entries:
        raise RuntimeError('Add the app to Steam first.')
    for acc, appid in entries:
        grid = STEAM / 'userdata' / acc / 'config/grid'
        grid.mkdir(parents=True, exist_ok=True)
        for src, pattern in GRID_FILES.items():
            s = Path(art_dir) / src
            if s.is_file():
                shutil.copyfile(s, grid / pattern.format(appid))
        log('Installed Steam library artwork (shortcut id {}).'.format(appid))
    return 'Steam artwork installed.'
