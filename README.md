<p align="center">
  <img src="assets/backpack.png" width="96" alt="Backpack icon">
</p>

<h1 align="center">Backpack</h1>

<p align="center">
  <b>Pack up your game saves and app data. Unpack them anywhere.</b><br>
  Backpack finds the saves of 22,000+ PC games and the data of apps like Plex Media Server, backs them up to small 7z (or ZIP) files, and puts them back after you reinstall Windows or move to a new PC. It can also keep a game's saves in sync between PCs with Google Drive, OneDrive or Dropbox.
</p>

<p align="center"><sub>Formerly <b>PC Savegame Manager</b>. Free, portable, English and العربية.</sub></p>

<p align="center">
  <a href="../../releases/latest"><img src="https://img.shields.io/github/downloads/ilukezippo/Backpack/total?label=downloads&color=2b8159" alt="Downloads"></a>
  <a href="../../releases/latest"><img src="https://img.shields.io/github/v/release/ilukezippo/Backpack?color=2b2c30" alt="Latest release"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-2b2c30" alt="Windows 10 and 11">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-2b2c30" alt="MIT License"></a>
  <a href="../../stargazers"><img src="https://img.shields.io/github/stars/ilukezippo/Backpack?style=flat&color=2b8159" alt="GitHub stars"></a>
</p>

<p align="center">
  <a href="https://github.com/ilukezippo/Backpack/releases/latest/download/Backpack.exe"><img src="assets/download-button.svg" width="340" alt="Download Backpack for Windows"></a>
</p>

<p align="center">
  <sub>Downloads the latest version straight away: a single .exe, nothing to install.</sub>
</p>

<p align="center">
  <a href="https://ilukezippo.github.io/"><b>More apps</b></a> ·
  <a href="../../releases/latest">All downloads</a> ·
  <a href="#how-to-use">How to use</a> ·
  <a href="#back-up-apps">Apps</a> ·
  <a href="#sync-saves-between-pcs">Sync between PCs</a> ·
  <a href="CHANGELOG.md">What's new</a> ·
  <a href="#build-from-source">Build</a>
</p>

<p align="center">
  <img src="shots/games.png" width="760" alt="Backpack finding the save files of Hollow Knight">
</p>

<p align="center"><sub>If Backpack saves you time, a ⭐ star on this page helps other people find it.</sub></p>

---

## Why

Every PC game keeps its saves somewhere different: `Documents`, `Saved Games`, `AppData\Roaming`, `AppData\LocalLow`, a folder next to the game… and apps like Plex hide their whole library database in `AppData`. Finding all of that before you reinstall Windows or move to a new PC usually means a web search per game.

Backpack does the search for you. It knows where 22,000+ games save (from PCGamingWiki's data), checks which of those folders exist on your PC, and packs them into one small 7z file in one click. Or let it scan your whole PC, tick what you want, and pack everything at once. Later, one click puts every file back where it came from.

It works for Steam, Epic, GOG, Xbox and other store games, games without a launcher, and emulators.

## How to use

### Back up a game

1. Open **Games** and start typing a game's name. Pick it from the suggestions (abbreviations like `gta 5` or `rdr2` work too).
2. Click **Find saves**. The save locations found on your PC are listed with their size (double-click one to open it). Missing one? Use **Add folder…** or **Add file…**.
3. Choose a **Backup folder** if you don't want the default, then click **Back up**.

You get a file named after the game and the time, like `Hollow Knight_20261123_183005.7z`. Back up as often as you like: older backups are never overwritten.

**7z or ZIP:** under the backup folder, **File type** picks the format. **7z** (the default) makes much smaller backups, often several times smaller than ZIP for save files and databases. **ZIP** opens on any PC without extra apps. Both restore the same way, and backups from older versions still restore.

### Back up every game at once

<p align="center">
  <img src="shots/scan.png" width="720" alt="Scan my PC: games found on this PC with checkboxes and their Steam Cloud status">
</p>
<p align="center"><sub>Scan my PC lists every game with saves on your PC. Tick the ones to back up; the Cloud saves column shows which are already protected by Steam Cloud.</sub></p>

Click **Scan my PC**. The app checks every game it knows about and lists the ones with saves on your PC, all ticked. Each game shows whether its saves are already synced by Steam Cloud on this PC, which stores support cloud saves for it, or whether it has no cloud backup at all (so a local backup matters most). Untick any you don't want (or click **Untick Steam Cloud games**) and click **Back up**. Each game gets its own ZIP. Handy before reinstalling Windows.

### Back up apps

<p align="center">
  <img src="shots/apps.png" width="720" alt="The Apps page with Plex Media Server, qBittorrent and OBS Studio ticked">
</p>
<p align="center"><sub>The Apps page finds supported apps on your PC and shows exactly what gets backed up and what's left out.</sub></p>

Open **Apps** to back up the settings and data of apps like **Plex Media Server**. Tick the apps and click **Back up**. For Plex that's the library database, metadata, settings and its registry settings, without the cache, codecs and logs (quit Plex first for a safe copy of its database). Use **Add custom app…** to back up the folders of any other app. App backups restore from the **Restore** page like game backups, registry settings included.

Supported apps: Plex Media Server, Jellyfin, Emby, Sonarr, Radarr, Prowlarr, qBittorrent, OBS Studio, VS Code settings, Notepad++, Windows Terminal, PowerShell profiles, PuTTY, FileZilla, HandBrake, ShareX, Everything, 7-Zip and MSI Afterburner profiles.

### Restore

<p align="center">
  <img src="shots/restore.png" width="720" alt="The Restore page listing game and app backups">
</p>
<p align="center"><sub>All your game and app backups in one list. Select one to see where its files go before restoring.</sub></p>

1. Open **Restore**. Your backups are listed, newest first. Select one to see where its files go, or use **Browse backup…** for a backup stored somewhere else.
2. Click **Restore**. Every file goes back to the folder it came from. If files are already there, the app asks first and backs up your current saves before replacing them, so you can always go back.

## Sync saves between PCs

<p align="center">
  <img src="shots/cloud-sync.png" width="720" alt="Cloud Sync linking Elden Ring saves to a Google Drive folder">
</p>
<p align="center"><sub>Link a game's save folder to a folder in Google Drive, OneDrive or Dropbox. The game keeps saving to the same place.</sub></p>

**Cloud Sync** keeps a game's saves in sync across two or more PCs, through Google Drive, OneDrive, Dropbox or any folder that syncs:

1. Install the desktop app, for example [Google Drive for desktop](https://www.google.com/drive/download/), and sign in.
2. Make a new, empty folder in it for the game, for example `My Drive\PC Saves\Elden Ring`.
3. Choose the game's save folder (**Use found saves** fills it in after **Find saves**) and the new cloud folder, close the game, then click **Link to cloud**.

The app copies your saves into the cloud folder (the newer file wins and nothing is deleted), keeps the original folder as `<folder>_backup`, and puts a link in its place that points into the cloud folder. The game keeps saving to the same path, and the cloud app uploads the changes. On your other PC, do the same with the same cloud folder: newer saves already in the cloud are never overwritten by older local ones. **Undo link** puts everything back.

Use a separate cloud folder for each game, and never the root of your drive.

## Light, dark and Arabic

<p align="center">
  <img src="shots/light.png" width="49%" alt="Backpack in the light theme">
  <img src="shots/arabic.png" width="49%" alt="Backpack in Arabic with a right-to-left layout">
</p>
<p align="center"><sub>Switch between the light and dark themes, and between English and العربية, from the bottom of the sidebar. Arabic uses a right-to-left layout.</sub></p>

## Features

- **Finds save locations for you** for 22,000+ games, including `Documents` (even when moved to OneDrive), `Saved Games`, `AppData`, Steam `userdata`, and folders inside the game's install folder (Steam, Epic, GOG and Xbox libraries are detected)
- **Instant suggestions** as you type, offline, with abbreviations (`gta 5`, `rdr2`)
- **Scan my PC** to find every game with saves and back up the ones you tick in one go
- **App backups** for Plex Media Server and other apps, including their registry settings, plus your own custom apps
- **Small 7z backups** (or ZIP if you prefer), timestamped, with several save folders or single save files per game
- **Restore list** of all your backups, with a safety backup before anything is overwritten
- **Cloud sync** across PCs with Google Drive, OneDrive or Dropbox, with undo
- **Modern interface** with light and dark themes, sharp on high-DPI screens
- **English and Arabic** (العربية), with a right-to-left layout in Arabic
- **Live progress** with a percentage for backups, restores and scans
- **Updates:** checks this GitHub page for a new version at startup, or from **About**
- **Portable:** a single .exe

## Install

1. **[Download Backpack.exe](https://github.com/ilukezippo/Backpack/releases/latest/download/Backpack.exe)** (the latest version), or pick a file on the [Releases](../../releases/latest) page.
2. Run it. It's portable: nothing is installed.

> The app is not code-signed yet, so Windows may warn about it:
>
> - **Microsoft Edge** may hold the download ("isn't commonly downloaded"): open the downloads list, point at the file, choose **… → Keep**, then **Show more → Keep anyway**.
> - **SmartScreen** may warn when you run it: choose **More info → Run anyway**.

**Requirements:** Windows 10 or 11. Cloud sync also needs your cloud drive's desktop app.

## Build from source

You need Python 3.9 or newer. Besides the standard library, the app uses [py7zr](https://github.com/miurahr/py7zr) for 7z backups (`run.bat` and `build.bat` install it; without it, backups are saved as ZIP).

```bat
git clone https://github.com/ilukezippo/Backpack.git
cd Backpack
run.bat      :: starts the app
build.bat    :: builds dist\Backpack.exe
```

Every push to `main` builds the app with GitHub Actions. To publish a release, set `APP_VERSION` in `Backpack.py`, add the version to [CHANGELOG.md](CHANGELOG.md), and push a tag like `v1.3`: the workflow builds `Backpack.exe` and publishes it with that version's changelog. The Download buttons on this page always point at the latest release.

### Project layout

```
Backpack.py              the whole app (Tkinter)
logo.png, logo.ico       app logo and icon
assets/, shots/          pictures for this page
```

## How it works

- Game names and save locations come from the [Ludusavi manifest](https://github.com/mtkennerly/ludusavi-manifest), which packs [PCGamingWiki](https://www.pcgamingwiki.com)'s save data into one file. The app downloads it from GitHub on first start (about 18 MB), keeps a compact copy, and checks for changes once a week. If a game isn't in it, the app asks the PCGamingWiki API directly.
- Paths like `<winDocuments>` or `<base>` (the game's install folder) are turned into real folders on your PC, and only the ones that exist are shown.
- Each backup (7z or ZIP) has a small `__pcsm_paths.json` file inside that records where every file came from, so a restore can put them back. Backups from older versions still restore.
- App backups also export the app's registry keys (`reg export`) into the backup, and a restore imports them back.
- Cloud sync uses a Windows directory junction (`mklink /J`).
- Settings and the game list are kept in `%LOCALAPPDATA%\Backpack`. See the [privacy policy](PRIVACY.md).

## Known limits

- Save detection is only as good as the game's PCGamingWiki page. Some games have missing or incomplete save info: use **Add folder…** for those.
- Games that save only to the Windows registry aren't backed up.
- Games that keep saves only in Steam Cloud or another cloud service may have nothing on disk to back up.
- Close the game before you back up or restore.
- Windows only.

## More apps

More free apps by ilukezippo: **[ilukezippo.github.io](https://ilukezippo.github.io/)**

## License

[MIT](LICENSE) © ilukezippo
