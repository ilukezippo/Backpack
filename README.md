<p align="center">
  <img src="assets/pc-savegame-manager.png" width="96" alt="PC Savegame Manager icon">
</p>

<h1 align="center">PC Savegame Manager</h1>

<p align="center">
  <b>Back up, restore and sync your PC game saves.</b><br>
  Type a game's name and it finds where the saves are, using PCGamingWiki. Back them up to a ZIP, put them back later, or keep them in sync between PCs with Google Drive.
</p>

<p align="center">
  <a href="../../releases/latest"><img src="https://img.shields.io/github/downloads/ilukezippo/PC_Savegame_Manager/total?label=downloads&color=2b8159" alt="Downloads"></a>
  <a href="../../releases/latest"><img src="https://img.shields.io/github/v/release/ilukezippo/PC_Savegame_Manager?color=2b2c30" alt="Latest release"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-2b2c30" alt="Windows 10 and 11">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-2b2c30" alt="MIT License"></a>
  <a href="../../stargazers"><img src="https://img.shields.io/github/stars/ilukezippo/PC_Savegame_Manager?style=flat&color=2b8159" alt="GitHub stars"></a>
</p>

<p align="center">
  <a href="https://github.com/ilukezippo/PC_Savegame_Manager/releases/latest/download/PC_Savegame_Manager.exe"><img src="assets/download-button.svg" width="340" alt="Download PC Savegame Manager for Windows"></a>
</p>

<p align="center">
  <sub>Downloads the latest version straight away: a single .exe, nothing to install.</sub>
</p>

<p align="center">
  <a href="../../releases/latest">All downloads</a> ·
  <a href="#how-to-use">How to use</a> ·
  <a href="CHANGELOG.md">What's new</a> ·
  <a href="#sync-saves-between-pcs">Sync between PCs</a> ·
  <a href="#build-from-source">Build</a>
</p>

<p align="center">
  <img src="shots/backup.png" width="720" alt="PC Savegame Manager backing up Hollow Knight saves">
</p>

<p align="center"><sub>If PC Savegame Manager saves you time, a ⭐ star on this page helps other people find it.</sub></p>

---

## Why

Every PC game keeps its saves somewhere different: `Documents`, `Saved Games`, `AppData\Roaming`, `AppData\LocalLow`, a folder next to the game… Finding them before you reinstall Windows, move to a new PC or try a mod usually means a web search per game. PC Savegame Manager does the search for you. It asks PCGamingWiki where the game saves, checks which of those folders exist on your PC, and zips them up in one click.

It works for Steam, Epic, GOG and other store games, games without a launcher, and emulators.

## How to use

**Back up**

1. Open the **Backup** tab and start typing a game's name. Pick it from the suggestions.
2. Click **Find Save Paths**. The save folders found on your PC are listed under *Detected Save Paths* (double-click one to open it).
3. Choose a **Backup folder** if you don't want the default, then click **Backup Files**.

You get a ZIP named after the game and the time, like `Hollow Knight_20251212_183005.zip`. Back up as often as you like: older backups are never overwritten.

**Restore**

1. Open the **Restore** tab and choose a backup ZIP with **Browse ZIP**.
2. Click **Restore Backup**. Every file goes back to the folder it came from. If files are already there, the app asks before overwriting them.

## Sync saves between PCs

<p align="center">
  <img src="shots/google-drive.png" width="720" alt="The Sync with Google Drive tab">
</p>

The **Sync with Google Drive** tab keeps a game's saves in sync across two or more PCs:

1. Install [Google Drive for desktop](https://www.google.com/drive/download/) and sign in.
2. Make a new, empty folder inside Google Drive for the game, for example `My Drive\PC Saves\Elden Ring`.
3. Run PC Savegame Manager **as Administrator**.
4. Choose the game's **Save Game Folder** and the **Google Drive Sync Folder** you just made, then click **Sync Save to Cloud**.

The app renames the original folder to `<folder>_backup` (the first time only), creates a link in its place that points into Google Drive, and copies your saves there. The game keeps saving to the same path, and Google Drive uploads the changes. On your other PC, do the same with the same Google Drive folder.

Use a separate Google Drive folder for each game, and never the root of your Drive.

## Features

- **Finds save locations for you** from PCGamingWiki, including `Documents`, `Saved Games`, `%APPDATA%`, `%LOCALAPPDATA%` and OneDrive folders
- **Game-name suggestions** as you type
- **Timestamped ZIP backups**, with several save folders or single save files per game
- **One-click restore** to the original locations, with a warning before overwriting
- **Google Drive sync** across PCs
- **Updates:** checks this GitHub page for a new version at startup, or from **About**
- **Portable:** a single .exe

## Install

1. **[Download PC_Savegame_Manager.exe](https://github.com/ilukezippo/PC_Savegame_Manager/releases/latest/download/PC_Savegame_Manager.exe)** (the latest version), or pick a file on the [Releases](../../releases/latest) page.
2. Run it. It's portable: nothing is installed.

> The app is not code-signed yet, so Windows may warn about it:
>
> - **Microsoft Edge** may hold the download ("isn't commonly downloaded"): open the downloads list, point at the file, choose **… → Keep**, then **Show more → Keep anyway**.
> - **SmartScreen** may warn when you run it: choose **More info → Run anyway**.

**Requirements:** Windows 10 or 11. Google Drive sync also needs Google Drive for desktop and administrator rights.

## Build from source

You need Python 3.9 or newer. The app only uses the Python standard library.

```bat
git clone https://github.com/ilukezippo/PC_Savegame_Manager.git
cd PC_Savegame_Manager
run.bat      :: starts the app
build.bat    :: builds dist\PC_Savegame_Manager.exe
```

Every push to `main` builds the app with GitHub Actions. To publish a release, set `APP_VERSION` in `PC_Savegame_Manager.py`, add the version to [CHANGELOG.md](CHANGELOG.md), and push a tag like `v1.3`: the workflow builds `PC_Savegame_Manager.exe` and publishes it with that version's changelog. The Download buttons on this page always point at the latest release.

### Project layout

```
PC_Savegame_Manager.py   the whole app (Tkinter)
logo.png, logo.ico       app logo and icon
assets/, shots/          pictures for this page
```

## How it works

- Game search and save locations come from the [PCGamingWiki](https://www.pcgamingwiki.com) API. The app expands paths like `%USERPROFILE%` and keeps the ones that exist on your PC.
- Each backup ZIP has a small `__pcsm_paths.json` file inside that records where every file came from, so a restore can put them back.
- Google Drive sync uses a Windows directory junction (`mklink /J`), which is why it needs administrator rights.
- The app remembers your last backup folder in `%USERPROFILE%\.pc_savegame_manager_cache.json`. See the [privacy policy](PRIVACY.md).

## Known limits

- Save detection is only as good as the game's PCGamingWiki page. Some games have missing or incomplete save info.
- Games that keep saves only in Steam Cloud or another cloud service may have nothing on disk to back up.
- Close the game before you back up or restore.
- Windows only.

## License

[MIT](LICENSE) © ilukezippo
