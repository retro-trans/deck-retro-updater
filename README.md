# Deck Retro Updater

One-button updater for [retro-trans](https://github.com/retro-trans) fan translations
on a Steam Deck. It finds translated (or still Japanese) games in your EmuDeck ROM
folders and Steam library, checks the latest verified releases, and updates them in
place. Nothing is ever patched automatically: opening the app only checks. Tap the
games you want to tick them (☐ → ☑), then press **Update ticked**; you confirm once more
before anything changes.

Recognition, update routes, downloads and patch verification come from the official
`retro_trans` library (retro-trans-tools v0.5.24) and its Linux engines, so every file
is matched by exact size + SHA-256 and every patched result is verified.

## Install (Desktop Mode)

1. Download **Install-Deck-Retro-Updater.desktop** from the
   [latest release](https://github.com/retro-trans/deck-retro-updater/releases/latest).
2. Double-click it in the file manager. If KDE asks, choose **Execute** / **Continue**.
3. A terminal window shows the progress (about a minute, ~100 MB). The app opens when
   it is done and is in the app menu under **Games → Deck Retro Updater**.

It installs to `~/Applications/deck-retro-updater`. Nothing needs sudo and SteamOS
updates don't affect it. Terminal alternative:

```sh
curl -fsSL https://raw.githubusercontent.com/retro-trans/deck-retro-updater/main/install.sh | bash
```

Game Mode: press **Add to Steam** in the app (Desktop Mode). Steam restarts once, and the
app then appears under Library → Non-Steam with its artwork. Your existing `shortcuts.vdf`
is backed up as `shortcuts.vdf.before-retro-updater`.
The artwork is original and lives in `art/` (regenerate with `python3 art/make_art.py`).

**Updating the app:** when a new release is out, the button next to the free-space info
turns into **⬆ Update app to vX**. Press it; the window closes, a terminal shows the
update, and the app reopens. A git checkout is updated with `git pull` instead.

CLI: `retro-updater --list`, `--update "Heroes"` (repeat to name several), `--check-chd`.

## What it looks at

- The ROM folder EmuDeck recorded (`romsPath` in `~/.config/EmuDeck/settings.sh`) and
  ES-DE's `ROMDirectory`, wherever they point; plus `~/Emulation/roms` and
  `<any SD card>/Emulation/roms`. Inside each: `psx, ps2, psp, dreamcast, gc, nds, ps3`
  (subfolders included, e.g. multi-disc folders)
- Saves are carried over in EmuDeck's `savesPath`
- Every Steam library's `steamapps/common/*` (e.g. Apathy Kiwame's `kiwame.exe`)
- CHDs: identified from their embedded SHA-1 when possible; otherwise **Check CHDs**
  unpacks them temporarily on the work drive. The answer is cached, so it's a one-off.

## What an update does

1. Downloads and applies the patch chain on the **work drive** (largest SD card,
   `…/retro-trans-updater/`), verifying every step. `/home` is never used for scratch.
2. Copies the verified result next to your game, re-hashes the copy.
3. Moves the old version to `…/retro-trans-updater/backups/<system>/` (or deletes it if
   you untick *Keep a backup*), then puts the new file in place.
4. If the filename carries a version (`(English v0.1.62)`) it is renamed to the new one,
   and the tool also rewrites matching `.cue` / `.m3u` references, updates the ES-DE
   gamelist entry (keeps playtime; skipped while ES-DE is open), and copies
   filename-keyed saves in `~/Emulation/saves` (RetroArch `.srm`, DuckStation
   per-game cards) to the new name. Old saves are left in place.

Nothing changes in your ROM folder until step 3, so a cancel/failure leaves the game
as it was. Interrupted staging is cleaned on next start.

## Limits

- Only games the retro-trans catalog can identify byte-for-byte. A different dump, or a
  build patched by something else, shows up as not found (e.g. a non-matching Mouri
  Motonari dump, or an already-patched Black/Matrix AD — Automatic DCP starts only
  from the original Japanese discs).
- Steam games: Steam's *Verify integrity* or a Steam update restores the original exe.
- PS3: delete the old installation data in RPCS3 before playing (not your saves).
- Vita PKG rebuilding is Windows-only upstream, so Vita games are not handled.
- Dreamcast DCP and multi-file-folder updates are wired up but have not been
  exercised on this Deck (no matching originals were present).

Log: `…/retro-trans-updater/updater.log`. Settings: `~/.config/deck-retro-updater/config.json`.

## License

MIT — see [LICENSE](LICENSE). Covers this app's code and the artwork in `art/`.
`setup.sh` downloads retro-trans-tools and its bundled engines (xdelta3, chdman,
the DCP helper and their libraries) from the official release; those keep their own
licenses and notices, which ship inside that release.
