"""Tk window sized for the Steam Deck (1280x800, touch friendly)."""
import os
import shutil
import queue
import subprocess
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
from pathlib import Path

from . import __version__, engine as E

STATUS_TEXT = {'update': 'Update available', 'current': 'Up to date',
               'unchecked': 'Needs CHD check', 'error': 'Problem'}


class App:
    def __init__(self, root):
        self.root = root
        self.cfg = E.load_config()
        self.work = E.prepare_environment(self.cfg)
        E.clean_stale_stage(self.cfg)
        self.cat = None
        self.games = {}
        self.ticked = set()  # nothing is patched unless the user ticks it
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.busy = False

        root.title('Deck Retro Updater {} — retro-trans translations'.format(__version__))
        root.geometry('1280x760')
        root.minsize(900, 500)
        style = ttk.Style(root)
        try:
            style.theme_use('clam')
        except tk.TclError:
            pass
        base = ('Sans', 13)
        root.option_add('*Font', base)
        style.configure('.', font=base)
        style.configure('Treeview', rowheight=38, font=base)
        style.configure('Treeview.Heading', font=('Sans', 13, 'bold'))
        style.configure('Big.TButton', font=('Sans', 14, 'bold'), padding=(18, 12))
        style.configure('TButton', padding=(14, 10))
        style.configure('TCheckbutton', padding=6)

        top = ttk.Frame(root, padding=(12, 10, 12, 0))
        top.pack(fill='x')
        self.b_check = ttk.Button(top, text='⟳  Check for updates', command=self.check)
        self.b_sel = ttk.Button(top, text='⬇  Update ticked (0)', style='Big.TButton',
                                command=self.update_ticked, state='disabled')
        self.b_chd = ttk.Button(top, text='Check CHDs', command=lambda: self.check(deep=True))
        self.b_cancel = ttk.Button(top, text='Cancel', command=self.do_cancel, state='disabled')
        for b in (self.b_sel, self.b_check, self.b_chd, self.b_cancel):
            b.pack(side='left', padx=(0, 8))
        ttk.Button(top, text='Backups', command=self.open_backups).pack(side='right')
        ttk.Button(top, text='Folders', command=self.show_folders).pack(side='right', padx=(0, 8))
        self.b_steam = ttk.Button(top, text='Add to Steam', command=self.add_to_steam)
        self.b_steam.pack(side='right', padx=(0, 8))
        root.after(200, self.refresh_steam_button)  # after the log panel exists
        self.b_add = ttk.Button(top, text='＋ Add folder…', command=self.add_folder)
        self.b_add.pack(side='right', padx=(0, 8))

        opts = ttk.Frame(root, padding=(12, 4))
        opts.pack(fill='x')
        self.v_backup = tk.BooleanVar(value=self.cfg['keep_backups'])
        self.v_rename = tk.BooleanVar(value=self.cfg['rename_to_version'])
        ttk.Checkbutton(opts, text='Keep a backup of the replaced version', variable=self.v_backup,
                        command=self.save_opts).pack(side='left')
        ttk.Checkbutton(opts, text='Rename files to the new version', variable=self.v_rename,
                        command=self.save_opts).pack(side='left', padx=16)
        self.b_app = ttk.Button(opts, text='App v{}'.format(__version__), command=self.app_update)
        self.b_app.pack(side='right', padx=(12, 0))
        self.app_tag = None
        self.l_work = ttk.Label(opts, foreground='#666')
        self.l_work.pack(side='right')

        bottom = ttk.Frame(root, padding=(12, 4, 12, 10))
        bottom.pack(side='bottom', fill='x')  # packed before the list so it never gets clipped
        mid = ttk.Frame(root, padding=(12, 4))
        mid.pack(fill='both', expand=True)
        cols = ('system', 'installed', 'latest', 'status')
        self.tree = ttk.Treeview(mid, columns=cols, selectmode='extended')
        self.tree.heading('#0', text='Game')
        for c, w, t in (('system', 120, 'System'), ('installed', 120, 'Installed'),
                        ('latest', 120, 'Latest'), ('status', 200, 'Status')):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor='center', stretch=False)
        self.tree.column('#0', width=600)
        self.tree.tag_configure('update', foreground='#0a6b0a')
        self.tree.tag_configure('error', foreground='#a00')
        self.tree.tag_configure('unchecked', foreground='#a06000')
        self.tree.tag_configure('current', foreground='#444')
        sb = ttk.Scrollbar(mid, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side='left', fill='both', expand=True)
        sb.pack(side='left', fill='y')
        self.tree.bind('<<TreeviewSelect>>', lambda e: self.show_detail())
        self.tree.bind('<ButtonRelease-1>', self.on_click)  # tap a row to tick/untick it

        self.l_detail = ttk.Label(bottom, text='', wraplength=1240, foreground='#333')
        self.l_detail.pack(fill='x')
        self.pbar = ttk.Progressbar(bottom, mode='determinate', maximum=1.0)
        self.pbar.pack(fill='x', pady=(6, 2))
        self.l_status = ttk.Label(bottom, text='Ready')
        self.l_status.pack(fill='x')
        self.log = tk.Text(bottom, height=5, wrap='word', font=('Monospace', 10), state='disabled')
        self.log.pack(fill='x', pady=(4, 0))

        self.update_work_label()
        root.protocol('WM_DELETE_WINDOW', self.on_close)
        root.after(100, self.pump)
        root.after(300, self.check)
        root.after(500, self.check_app_update)

    # ----------------------------------------------------------------- plumbing
    def write(self, msg):
        self.log.configure(state='normal')
        self.log.insert('end', time.strftime('%H:%M:%S  ') + msg + '\n')
        self.log.see('end')
        self.log.configure(state='disabled')
        try:
            with open(self.work / 'updater.log', 'a') as f:
                f.write(time.strftime('%Y-%m-%d %H:%M:%S  ') + msg + '\n')
        except OSError:
            pass

    def pump(self):
        try:
            while True:
                kind, *data = self.events.get_nowait()
                if kind == 'log':
                    self.write(data[0])
                elif kind == 'progress':
                    msg, frac = data
                    self.l_status.configure(text=msg)
                    if frac is None:
                        if self.pbar['mode'] != 'indeterminate':
                            self.pbar.configure(mode='indeterminate')
                            self.pbar.start(15)
                    else:
                        if self.pbar['mode'] != 'determinate':
                            self.pbar.stop()
                            self.pbar.configure(mode='determinate')
                        self.pbar['value'] = frac
                elif kind == 'games':
                    self.fill(data[0])
                elif kind == 'done':
                    self.set_busy(False)
                    self.l_status.configure(text=data[0])
                    self.pbar.stop()
                    self.pbar.configure(mode='determinate')
                    self.pbar['value'] = 0
                    self.update_work_label()
                elif kind == 'call':
                    data[0]()
        except queue.Empty:
            pass
        self.root.after(80, self.pump)

    def progress(self, msg, frac=None):
        self.events.put(('progress', msg, frac))

    def logq(self, msg):
        self.events.put(('log', msg))

    def run(self, label, fn):
        if self.busy:
            return
        self.cancel.clear()
        self.set_busy(True)
        self.l_status.configure(text=label)

        def worker():
            result = 'Ready'
            try:
                result = fn() or 'Ready'
            except E.Cancelled as exc:
                self.logq(str(exc))
                result = 'Cancelled'
            except Exception as exc:  # show everything; never crash the window
                self.logq('Error: {}'.format(exc))
                result = 'Error — see log'
            self.events.put(('done', result))
        threading.Thread(target=worker, daemon=True).start()

    def set_busy(self, busy):
        self.busy = busy
        st = 'disabled' if busy else 'normal'
        for b in (self.b_check, self.b_chd, self.b_add):
            b.configure(state=st)
        self.b_cancel.configure(state='normal' if busy else 'disabled')
        self.refresh_tick_button()

    def do_cancel(self):
        self.cancel.set()
        self.l_status.configure(text='Cancelling…')

    def save_opts(self):
        self.cfg['keep_backups'] = self.v_backup.get()
        self.cfg['rename_to_version'] = self.v_rename.get()
        E.save_config(self.cfg)

    def update_work_label(self):
        try:
            free = __import__('shutil').disk_usage(self.work).free / 1024**3
            home = __import__('shutil').disk_usage(Path.home()).free / 1024**3
            self.l_work.configure(text='Work drive free: {:.0f} GB   ·   Home free: {:.0f} GB'.format(free, home))
        except OSError:
            pass

    # ----------------------------------------------------------------- folders
    def pick_folder(self, start):
        """Native KDE/GTK folder picker, falling back to Tk's."""
        for cmd in (['kdialog', '--title', 'Add a folder with games', '--getexistingdirectory', start],
                    ['zenity', '--file-selection', '--directory', '--title=Add a folder with games',
                     '--filename=' + start + '/']):
            if shutil.which(cmd[0]):
                try:
                    r = subprocess.run(cmd, capture_output=True, text=True)
                except OSError:
                    continue
                return r.stdout.strip() if r.returncode == 0 else ''
        from tkinter import filedialog
        return filedialog.askdirectory(parent=self.root, initialdir=start, title='Add a folder with games')

    def add_folder(self):
        if self.busy:
            return
        self.b_add.configure(state='disabled')

        def ask():
            folder = self.pick_folder(str(Path.home()))
            self.events.put(('call', lambda: self.folder_chosen(folder)))
        threading.Thread(target=ask, daemon=True).start()

    def folder_chosen(self, folder):
        self.b_add.configure(state='normal' if not self.busy else 'disabled')
        if not folder:
            return
        p = Path(folder)
        if not p.is_dir():
            messagebox.showerror('Not a folder', folder)
            return
        if p.resolve() in (Path.home().resolve(), Path('/').resolve()):
            if not messagebox.askyesno('Large folder', 'Scanning your whole {} can take a long time. Add it anyway?'.format(p)):
                return
        added = E.add_folder(self.cfg, p)
        self.write('Added folder: ' + added)
        self.check()

    def show_folders(self):
        win = tk.Toplevel(self.root)
        win.title('Folders that are checked')
        win.geometry('900x480')
        win.transient(self.root)
        frm = ttk.Frame(win, padding=12)
        frm.pack(fill='both', expand=True)
        ttk.Label(frm, text='Found automatically (EmuDeck / ES-DE / SD card / Steam):',
                  font=('Sans', 13, 'bold')).pack(anchor='w')
        auto = [str(r) for r in E.rom_roots(self.cfg)]
        if self.cfg.get('scan_steam', True):
            auto.append('Steam libraries (steamapps/common)')
        ttk.Label(frm, text='\n'.join('   ' + a for a in auto), foreground='#444').pack(anchor='w', pady=(2, 12))
        ttk.Label(frm, text='Added by you:', font=('Sans', 13, 'bold')).pack(anchor='w')
        lb = tk.Listbox(frm, height=6, font=('Sans', 13), activestyle='none')
        lb.pack(fill='both', expand=True, pady=4)

        def reload():
            lb.delete(0, 'end')
            for f in self.cfg.get('extra_folders', []):
                lb.insert('end', f + ('' if Path(f).is_dir() else '   (not available)'))
        reload()
        btns = ttk.Frame(frm)
        btns.pack(fill='x', pady=(8, 0))

        def remove():
            sel = lb.curselection()
            if not sel:
                return
            folder = self.cfg['extra_folders'][sel[0]]
            E.remove_folder(self.cfg, folder)
            self.write('Removed folder: ' + folder)
            reload()
            self.check()

        def add():
            win.destroy()
            self.add_folder()
        ttk.Button(btns, text='＋ Add folder…', command=add).pack(side='left')
        ttk.Button(btns, text='Remove selected', command=remove).pack(side='left', padx=8)
        ttk.Button(btns, text='Close', command=win.destroy).pack(side='right')

    # ----------------------------------------------------------------- Steam
    APP_DIR = Path(__file__).resolve().parent.parent

    def refresh_steam_button(self):
        from . import steam_shortcut as S
        launcher, art = self.APP_DIR / 'retro-updater', self.APP_DIR / 'art'
        added = False
        try:
            added = S.is_added(launcher)
            if added and not S.art_installed(launcher, art):
                S.install_art(launcher, art, self.write)  # app was added before artwork existed
        except Exception as exc:
            self.write('Steam artwork: {}'.format(exc))
        self.b_steam.configure(text='✓ In Steam' if added else 'Add to Steam',
                               state='disabled' if added else 'normal')

    def add_to_steam(self):
        from . import steam_shortcut as S
        if S.in_game_mode():
            messagebox.showinfo('Add to Steam', 'Switch to Desktop Mode first: Steam has to restart to pick up a new shortcut.')
            return
        if S.steam_running() and not messagebox.askyesno('Add to Steam',
                'Steam has to restart to add "Deck Retro Updater" to your library.\n\n'
                'Steam will close (any running game will be closed too) and start again.\nContinue?'):
            return
        self.b_steam.configure(state='disabled', text='Adding…')

        def job():
            try:
                msg = S.add_to_steam(self.APP_DIR / 'retro-updater', self.APP_DIR / 'art/icon.png', self.logq,
                                     art_dir=self.APP_DIR / 'art')
            finally:
                self.events.put(('call', self.refresh_steam_button))
            self.logq(msg)
            return msg
        self.run('Adding to Steam…', job)

    # ----------------------------------------------------------------- app self-update
    def check_app_update(self):
        from . import selfupdate as U
        self.b_app.configure(text='Checking for app update…', state='disabled')

        def work():
            try:
                tag, err = U.newer_version(), None
            except Exception as exc:
                tag, err = None, exc
            self.events.put(('call', lambda: self.app_update_result(tag, err)))
        threading.Thread(target=work, daemon=True).start()

    def app_update_result(self, tag, err):
        self.app_tag = tag
        if err is not None:
            self.b_app.configure(text='App v{} · check again'.format(__version__), state='normal')
        elif tag:
            self.b_app.configure(text='⬆ Update app to {}'.format(tag), state='normal')
            self.write('A new version of Deck Retro Updater is available: {}.'.format(tag))
        else:
            self.b_app.configure(text='App v{} · up to date'.format(__version__), state='normal')

    def app_update(self):
        from . import selfupdate as U
        if not self.app_tag:
            self.check_app_update()
            return
        if self.busy:
            messagebox.showinfo('Update app', 'Wait for the current operation to finish first.')
            return
        how = ('git pull in ' + str(U.APP_DIR)) if U.is_git_checkout() else 'download and install'
        if not messagebox.askyesno('Update Deck Retro Updater',
                'Update from v{} to {} ({})?\n\nThis window closes, a terminal shows the progress, '
                'and the app opens again when it is done. Your games, settings, backups and '
                'Steam shortcut are not changed.'.format(__version__, self.app_tag, how)):
            return
        try:
            U.start_update(self.app_tag)
        except Exception as exc:
            messagebox.showerror('Update app', 'Could not start the update: {}'.format(exc))
            return
        self.root.after(300, self.root.destroy)

    def open_backups(self):
        d = self.work / 'backups'
        d.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(['xdg-open', str(d)])

    def on_close(self):
        if self.busy and not messagebox.askyesno('Still working',
                'An operation is running. Cancel it and quit? Your games stay unchanged unless the final swap already happened.'):
            return
        self.cancel.set()
        self.root.after(300, self.root.destroy)

    # ----------------------------------------------------------------- views
    def fill(self, games):
        self.tree.delete(*self.tree.get_children())
        self.games = {}
        self.ticked = set()
        for g in games:
            iid = g.key
            self.games[iid] = g
            latest = g.latest if g.status == 'update' else (g.installed if g.status == 'current' else '')
            self.tree.insert('', 'end', iid=iid, text=self.row_text(g),
                             values=(E.SYSTEM_NAMES.get(g.system, g.system), g.installed, latest,
                                     STATUS_TEXT.get(g.status, g.status)), tags=(g.status,))
        n = sum(g.status == 'update' for g in games)
        self.refresh_tick_button()
        self.write('Found {} retro-trans game(s); {} update(s) available.{}'.format(
            len(games), n, ' Tap a game to tick it, then press "Update ticked".' if n else ''))

    def row_text(self, g):
        if g.status != 'update':
            return '      ' + g.name
        return ('  ☑  ' if g.key in self.ticked else '  ☐  ') + g.name

    def on_click(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid or self.busy or self.games[iid].status != 'update':
            return
        self.ticked ^= {iid}
        self.tree.item(iid, text=self.row_text(self.games[iid]))
        self.refresh_tick_button()

    def refresh_tick_button(self):
        n = len(self.ticked)
        self.b_sel.configure(text='⬇  Update ticked ({})'.format(n),
                             state='normal' if n and not self.busy else 'disabled')

    def show_detail(self):
        sel = self.tree.selection()
        if not sel:
            return
        g = self.games[sel[0]]
        text = str(g.path)
        if g.status == 'update':
            text += '\nRoute: ' + str(g.note)
        elif g.note:
            text += '\n' + g.note
        self.l_detail.configure(text=text)

    # ----------------------------------------------------------------- actions
    def check(self, deep=False):
        if deep and not messagebox.askyesno('Check CHDs',
                'Each unidentified CHD is unpacked temporarily on the work drive\n({})\n'
                'to identify it. This can take a few minutes per disc. Results are remembered.\n\nContinue?'.format(self.work)):
            return

        def job():
            self.cat, msg = E.refresh_catalog(self.progress)
            self.logq(msg)
            games = E.scan(self.cfg, self.cat, self.progress, self.cancel, deep_chd=deep)
            self.events.put(('games', games))
            n = sum(g.status == 'update' for g in games)
            return '{} update(s) available'.format(n) if n else 'Everything is up to date'
        self.run('Checking…', job)

    def update_ticked(self):
        todo = [g for k, g in self.games.items() if k in self.ticked and g.status == 'update']
        if not todo:
            messagebox.showinfo('Nothing ticked', 'Tap the games you want to update to tick them first.')
            return
        self.start_updates(todo)

    def start_updates(self, todo):
        if self.busy or not todo:
            return
        lines = ['• {}  {} → {}'.format(g.name, g.installed, g.latest) for g in todo]
        extra = []
        if any(g.system == 'steam' for g in todo):
            extra.append('Steam games: close the game first. Steam "Verify files" would undo the translation.')
        if any(g.system == 'ps3' for g in todo):
            extra.append('PS3: delete the game\'s old installation data in RPCS3 before playing (not your saves).')
        if E.esde_running():
            extra.append('ES-DE is open: close it first if you want it to keep playtime for renamed games.')
        extra.append('Old versions are {}.'.format(
            'moved to Backups on ' + str(self.work) if self.v_backup.get() else 'DELETED after the update is verified'))
        if not messagebox.askyesno('Update {} game(s)?'.format(len(todo)), '\n'.join(lines) + '\n\n' + '\n'.join(extra)):
            return
        self.save_opts()

        def job():
            ok, failed = 0, []
            for i, g in enumerate(todo, 1):
                if self.cancel.is_set():
                    break
                self.logq('[{}/{}] {}'.format(i, len(todo), g.name))
                try:
                    E.update_game(self.cfg, self.cat, g, self.progress, self.cancel, self.logq)
                    ok += 1
                except E.Cancelled:
                    raise
                except Exception as exc:
                    failed.append(g.name)
                    self.logq('Failed: {}: {}'.format(g.name, exc))
            self.logq('Rescanning…')
            games = E.scan(self.cfg, self.cat, self.progress, self.cancel)
            self.events.put(('games', games))
            return 'Updated {} game(s){}'.format(ok, '; failed: ' + ', '.join(failed) if failed else '')
        self.run('Updating…', job)


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()
    return 0
