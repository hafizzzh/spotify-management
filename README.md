# Spotify Dashboard — Data Extractor (Windows)

This project reads five datasets from your Spotify account and writes one CSV per dataset:

- `top_tracks.csv` — top tracks for short-, medium-, and long-term ranges
- `top_artists.csv` — top artists for short-, medium-, and long-term ranges
- `saved_tracks.csv` — tracks saved in your library
- `saved_albums.csv` — albums saved in your library
- `playlists.csv` — playlist metadata (not playlist track contents)

The extractor does not modify your Spotify account. It does not create historical snapshots. Each successful run replaces the corresponding CSV in `data/`.

## 1. Spotify Developer Dashboard

In your Spotify app settings:

1. Copy your **Client ID**.
2. Check the Redirect URI already registered in your app.
3. Copy that exact URI into `.env` as `SPOTIFY_REDIRECT_URI`.

The script uses Authorization Code with PKCE, so it does **not** need the Client Secret.

Example only (use your already-registered URI exactly):

```text
http://127.0.0.1:8888/callback
```

The URI must be a loopback address using `127.0.0.1` or `::1`, include a port, and have the same callback path configured in Spotify. Spotify's current redirect URI rules are documented here:
https://developer.spotify.com/documentation/web-api/concepts/redirect_uri

## 2. Configure the environment

1. Rename `.env.example` to `.env`.
2. Add your Client ID.
3. Set the exact Redirect URI already registered in your Spotify app.
4. Do not share `.env` or `.spotify_token.json`.

Example:

```env
SPOTIFY_CLIENT_ID=put_your_client_id_here
SPOTIFY_REDIRECT_URI=http://127.0.0.1:8888/callback
```

## 3. Install Python dependencies

Open PowerShell in this project folder:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install --upgrade pip
pip install -r requirements.txt
```

If PowerShell blocks virtual-environment activation, you can run the script using the environment's Python directly:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 4. Run (only when you are ready)

```powershell
.\.venv\Scripts\python.exe extract_spotify.py
```

The first run opens Spotify in your browser for authorization. Review the requested permissions and approve only if you are comfortable. The script then receives the callback locally and stores a token in `.spotify_token.json`.

Requested scopes:

- `user-top-read`
- `user-library-read`
- `playlist-read-private`
- `playlist-read-collaborative`

If Spotify returns `403 Forbidden`, that endpoint may not be available to your app's current access tier or granted permissions. The script reports that dataset as failed and continues with the remaining datasets.

## 5. Output

```text
data/
  top_tracks.csv
  top_artists.csv
  saved_tracks.csv
  saved_albums.csv
  playlists.csv
```

Every row includes `extracted_at_utc`. Empty datasets still produce a CSV containing its headers.

## Notes and limitations

- Top-item rankings are Spotify affinity rankings, not exact play counts.
- The playlist export contains playlist metadata and item counts, not the individual tracks in each playlist.
- Spotify may restrict API access depending on your app's access tier and current platform policies.
- The API currently documents a maximum page size of 50 for these endpoints.
- If a token expires or Spotify invalidates its refresh token, the script may ask you to authorize again.
- `data/` is intentionally excluded from Git by `.gitignore` because it contains personal listening-library data.

## Official Spotify references

- PKCE: https://developer.spotify.com/documentation/web-api/tutorials/code-pkce-flow
- Redirect URI rules: https://developer.spotify.com/documentation/web-api/concepts/redirect_uri
- Scopes: https://developer.spotify.com/documentation/web-api/concepts/scopes
- Top items: https://developer.spotify.com/documentation/web-api/reference/get-users-top-artists-and-tracks
- Saved tracks: https://developer.spotify.com/documentation/web-api/reference/get-users-saved-tracks
- Saved albums: https://developer.spotify.com/documentation/web-api/reference/get-users-saved-albums
- Current user's playlists: https://developer.spotify.com/documentation/web-api/reference/get-a-list-of-current-users-playlists
