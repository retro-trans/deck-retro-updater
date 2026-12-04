"""Deck Retro Updater: GUI by default, or a small CLI.

  retro-updater                 open the window
  retro-updater --list          show games and available updates
  retro-updater --update NAME   update games whose name contains NAME (repeatable)
  add --check-chd to unpack unidentified CHDs (temporarily, on the work drive)
"""
import argparse
import sys
import threading


def main():
    ap = argparse.ArgumentParser(prog='retro-updater')
    ap.add_argument('--list', action='store_true')
    ap.add_argument('--update', metavar='NAME', action='append', default=[])
    ap.add_argument('--check-chd', action='store_true')
    ap.add_argument('--offline', action='store_true', help='use the cached catalog')
    args = ap.parse_args()
    if not (args.list or args.update):
        from .gui import main as gui_main
        return gui_main()

    from . import engine as E
    cfg = E.load_config()
    E.prepare_environment(cfg)
    E.clean_stale_stage(cfg)
    last = {'m': None}

    def progress(message, fraction=None):
        line = message + ('' if fraction is None else ' {:3.0f}%'.format(fraction * 100))
        if message != last['m'] or fraction is None or fraction >= 1:
            sys.stdout.write('\r\033[K' + line)
            sys.stdout.flush()
        last['m'] = message

    def log(msg):
        sys.stdout.write('\r\033[K' + msg + '\n')

    if args.offline:
        from retro_trans import catalog as C
        cat = C.load_catalog()
    else:
        cat, msg = E.refresh_catalog(progress)
        log(msg)
    cancel = threading.Event()
    try:
        games = E.scan(cfg, cat, progress, cancel, deep_chd=args.check_chd)
        log('')
        for g in games:
            print('{:<9} {:<10} {:<45} {:>10} -> {:<10} {}'.format(
                g.status, E.SYSTEM_NAMES.get(g.system, g.system), g.name[:45], g.installed,
                g.latest if g.status == 'update' else '', g.note if g.status != 'update' else ''))
            print('{:20}{}'.format('', g.path))
        todo = [g for g in games if g.status == 'update' and
                any(n.lower() in g.name.lower() for n in args.update)]
        failed = 0
        for g in todo:
            try:
                E.update_game(cfg, cat, g, progress, cancel, log)
            except Exception as exc:
                failed += 1
                log('FAILED {}: {}'.format(g.name, exc))
        if args.update and not todo:
            log('Nothing to update.')
        return 1 if failed else 0
    except KeyboardInterrupt:
        cancel.set()
        log('Cancelled.')
        return 130


if __name__ == '__main__':
    sys.exit(main())
