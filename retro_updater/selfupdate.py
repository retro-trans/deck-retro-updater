"""Check GitHub for a newer release of this app and hand over to install.sh."""
import json
import os
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path

from . import __version__

REPO = 'retro-trans/deck-retro-updater'
APP_DIR = Path(__file__).resolve().parent.parent


def _key(v):
    parts = []
    for p in v.lstrip('vV').split('.'):
        num = ''.join(c for c in p if c.isdigit())
        parts.append(int(num) if num else 0)
    return tuple(parts)


def latest_release(timeout=8):
    req = urllib.request.Request('https://api.github.com/repos/{}/releases/latest'.format(REPO),
                                 headers={'Accept': 'application/vnd.github+json',
                                          'User-Agent': 'deck-retro-updater'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    return data['tag_name'], data.get('html_url', '')


def newer_version(timeout=8):
    """Return the newer tag, or None if this copy is current."""
    tag, _ = latest_release(timeout)
    return tag if _key(tag) > _key(__version__) else None


def is_git_checkout():
    return (APP_DIR / '.git').is_dir()


def start_update(tag):
    """Download that release's install.sh and run it in a terminal; it relaunches the app.
    The caller should quit right after this returns."""
    url = 'https://raw.githubusercontent.com/{}/{}/install.sh'.format(REPO, tag)
    req = urllib.request.Request(url, headers={'User-Agent': 'deck-retro-updater'})
    with urllib.request.urlopen(req, timeout=20) as r:
        script = r.read()
    if not script.startswith(b'#!/bin/bash'):
        raise RuntimeError('Downloaded installer looks wrong; nothing was changed.')
    fd, path = tempfile.mkstemp(prefix='deck-retro-updater-install-', suffix='.sh')
    with os.fdopen(fd, 'wb') as f:
        f.write(script)
    os.chmod(path, 0o755)
    cmd = ['bash', path, str(APP_DIR), '--launch']
    env = {k: v for k, v in os.environ.items() if k != 'LD_LIBRARY_PATH'}
    term = shutil.which('konsole')
    if term:
        cmd = [term, '--hold', '-e'] + cmd
    subprocess.Popen(cmd, env=env, cwd=str(Path.home()), stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
