# Changelog

## 1.5 — 2026-12-05

- **Fixed:** restoring a backup that never finished (for example a big Plex backup interrupted by closing the app, sleep or a full drive) failed with "File is not a zip file". Restore now recovers every file such a backup got to, shows it as **Unfinished** in the list, and asks where to put the files when an older backup doesn't say
- Backups are written as `.partial` and only get their real name when complete, so an interrupted backup is never mistaken for a finished one
- The list of where files go (and app registry settings) is now saved at the start of every backup, so even an interrupted one restores to the right places
- Backpack checks there's enough free space before it starts a backup
- Closing Backpack while a backup or restore is running now asks first
- Selecting a large backup in Restore no longer freezes the window
- **Fixed:** Backpack could stay "busy" forever (stuck at a percentage) when something went wrong during a task, or when it needed to ask you a question. Every task now always finishes and reports back
- A **spinning circle** and a **timer** next to the percentage show that Backpack is still working
- Reading an unfinished backup is faster on big backups (like Plex libraries with hundreds of thousands of files), skips over damaged parts instead of stopping, and shows how many files it has found
- After reading, a second progress bar shows Backpack working out where each file goes
- Damaged files are skipped (every recovered file is checked) and listed in the activity log

## 1.4 — 2026-11-23

- **7z backups**: new backups are saved as 7z by default, which is often several times smaller than ZIP (for example 2 MB of save files became under 1 KB, versus 6 KB as ZIP). Big app backups like Plex use a faster 7z level so they don't take ages
- **File type** switch under the backup folder: pick 7z (smaller) or ZIP (opens on any PC)
- Restore works with both 7z and ZIP backups, including all backups made by older versions
- Restore progress now always reaches 100%

## 1.3 — 2026-11-21

- **New name: Backpack – Game & App Backup** (formerly PC Savegame Manager), since it now backs up apps too. The download is now `Backpack.exe`; your settings and backups carry over, and old backups still restore
- **Fixed:** game suggestions stopped appearing. The app's requests to PCGamingWiki used Python's default identity, which commonly gets blocked, and the error was hidden. Suggestions now come from a game list stored on your PC: instant, and they work offline
- Save locations for 22,000+ games from the Ludusavi manifest (PCGamingWiki's save data in one file), with PCGamingWiki itself as a fallback
- Finds saves inside game install folders (Steam, Epic, GOG and Xbox libraries), in Steam `userdata`, and in Documents moved to OneDrive
- **Scan my PC**: lists every game with saves on your PC with checkboxes, so you can back up many games in one go
- **Apps** page: back up the settings and data of apps like Plex Media Server (library database, metadata and its registry settings), Jellyfin, Emby, Sonarr, Radarr, Prowlarr, qBittorrent, OBS Studio, VS Code, Notepad++, Windows Terminal, PuTTY, FileZilla, HandBrake, ShareX and more. Caches and logs are left out. Add any other app with **Add custom app…**
- Backups show live progress, and already-compressed files (images, videos, archives) are stored as-is so big backups are faster
- **About** links to more free apps at ilukezippo.github.io
- **Progress percentage** with a progress bar for backups, restores, scans and the game-list download
- **Light and dark themes**, switchable from the sidebar
- **Arabic language** (العربية) with a right-to-left layout, switchable from the sidebar
- Segoe UI Bold throughout, and a new green app icon
- **Scan my PC** shows each game's cloud saves: synced by Steam Cloud on this PC, supported by a store (Steam, GOG, Epic, EA, Ubisoft), or no cloud backup. **Untick Steam Cloud games** leaves those out
- Suggestions understand abbreviations like `gta 5` and `rdr2`
- New modern dark design with a sidebar, sharp on high-DPI screens, with a dark title bar on Windows 11
- **Restore** lists your backups, shows where each one restores to, and backs up your current saves before overwriting anything
- **Add folder / Add file** for saves the app didn't find, and **Remove** to leave one out
- **Cloud Sync** works with Google Drive, OneDrive or Dropbox, no longer needs administrator rights, never overwrites newer cloud saves with older ones, puts your folder back if linking fails, and has **Undo link**
- Errors (like no internet) are now shown instead of failing silently
- Settings moved to `%LOCALAPPDATA%\Backpack` (your backup folder setting is carried over)

## 1.2 — 2025-12-12

- New app logo

## 1.1 — 2025-11-27

- **Sync with Google Drive** tab: keep a game's saves in sync across two or more PCs, with step-by-step instructions inside the app

## 1.0 — 2025-11-13

First release.

- Finds a game's save locations using PCGamingWiki, with game-name suggestions as you type
- Backs up saves to a timestamped ZIP that remembers where every file came from
- Restores a backup to the original save locations, asking before overwriting
- Double-click a detected path to open it
- Checks for updates at startup, plus a manual check in About
