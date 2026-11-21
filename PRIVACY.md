# Privacy

PC Savegame Manager doesn't collect or send any personal data, and it has no analytics or telemetry.

It goes online for three things only:

- **GitHub** (`raw.githubusercontent.com`), to download the list of games and their save locations (the Ludusavi manifest), once and then at most once a week. Nothing about you is sent.
- **PCGamingWiki** (`pcgamingwiki.com`), only when a game isn't in that list, or the list couldn't be downloaded. Only the game name you type is sent.
- **GitHub** (`api.github.com`), to check whether a newer version is out.

Everything else stays on your PC:

- Your backups are ZIP files in the backup folder you choose (by default `%USERPROFILE%\GameSaveBackups`).
- App backups can include the app's own registry settings (for example Plex Media Server's), saved inside the ZIP on your PC.
- Settings (your backup folder, cloud sync folders and custom apps) and the game list are kept in `%LOCALAPPDATA%\PC Savegame Manager`.
- Cloud sync works through the cloud drive app you install yourself (Google Drive, OneDrive, Dropbox…). PC Savegame Manager only creates a folder link on your PC; it never signs in to your cloud account or talks to its servers.
