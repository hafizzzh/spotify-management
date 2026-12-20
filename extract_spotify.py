"""
Spotify Dashboard - Personal Data Extractor
Read-only extraction of top tracks, top artists, saved tracks, saved albums,
and playlists. Uses Spotify Authorization Code with PKCE.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import json
import os
import secrets
import sys
import time
import urllib.parse
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import requests
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
TOKEN_FILE = BASE_DIR / ".spotify_token.json"
ENV_FILE = BASE_DIR / ".env"
API_BASE = "https://api.spotify.com/v1"
TOKEN_URL = "https://accounts.spotify.com/api/token"

load_dotenv(ENV_FILE)
CLIENT_ID = os.getenv("SPOTIFY_CLIENT_ID", "").strip()
REDIRECT_URI = os.getenv("SPOTIFY_REDIRECT_URI", "").strip()

SCOPES = [
    "user-top-read",
    "user-library-read",
    "playlist-read-private",
    "playlist-read-collaborative",
]
TIME_RANGES = ("short_term", "medium_term", "long_term")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def validate_config() -> tuple[str, str, str, int, str]:
    if not CLIENT_ID:
        raise RuntimeError("SPOTIFY_CLIENT_ID is missing from .env")
    if not REDIRECT_URI:
        raise RuntimeError("SPOTIFY_REDIRECT_URI is missing from .env")

    parsed = urllib.parse.urlparse(REDIRECT_URI)
    if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "::1"):
        raise RuntimeError(
            "For this local PKCE script, use a loopback URI such as "
            "http://127.0.0.1:8888/callback."
        )
    if not parsed.port:
        raise RuntimeError("Redirect URI must include a port.")
    if not parsed.path:
        raise RuntimeError("Redirect URI must include a callback path.")

    host = parsed.hostname
    port = parsed.port
    path = parsed.path
    return CLIENT_ID, REDIRECT_URI, host, port, path


def save_token(token: dict) -> None:
    TOKEN_FILE.write_text(json.dumps(token, indent=2), encoding="utf-8")
    try:
        os.chmod(TOKEN_FILE, 0o600)
    except OSError:
        pass


def load_token() -> dict | None:
    if not TOKEN_FILE.exists():
        return None
    try:
        return json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        print("Existing token file could not be read; a new login is required.")
        return None


def token_request(payload: dict) -> dict:
    response = requests.post(TOKEN_URL, data=payload, timeout=30)
    if not response.ok:
        try:
            details = response.json()
        except ValueError:
            details = response.text[:500]
        raise RuntimeError(f"Spotify token request failed ({response.status_code}): {details}")
    return response.json()


def refresh_access_token(token: dict) -> dict:
    refreshed = token_request({
        "grant_type": "refresh_token",
        "refresh_token": token["refresh_token"],
        "client_id": CLIENT_ID,
    })
    refreshed["refresh_token"] = refreshed.get("refresh_token") or token["refresh_token"]
    refreshed["expires_at"] = time.time() + int(refreshed.get("expires_in", 3600))
    save_token(refreshed)
    return refreshed


def authorize() -> dict:
    _, redirect_uri, host, port, callback_path = validate_config()

    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()
    ).decode("ascii").rstrip("=")
    state = secrets.token_urlsafe(24)

    params = {
        "client_id": CLIENT_ID,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": " ".join(SCOPES),
        "state": state,
        "code_challenge_method": "S256",
        "code_challenge": challenge,
    }
    auth_url = "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode(params)
    callback: dict = {}

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != callback_path:
                self.send_error(404)
                return
            query = urllib.parse.parse_qs(parsed.query)
            callback["code"] = query.get("code", [None])[0]
            callback["state"] = query.get("state", [None])[0]
            callback["error"] = query.get("error", [None])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(
                b"<html><body><h2>Spotify response received.</h2>"
                b"<p>You may close this browser tab and return to the terminal.</p></body></html>"
            )

        def log_message(self, *_args):
            return

    try:
        server = HTTPServer((host, port), CallbackHandler)
    except OSError as exc:
        raise RuntimeError(
            f"Could not start local callback server at {host}:{port}. "
            "Check whether another app is using that port."
        ) from exc

    server.timeout = 180
    print("\nA browser window will open for Spotify authorization.")
    print("If it does not open, copy this URL into your browser:\n")
    print(auth_url, "\n")
    webbrowser.open(auth_url)

    try:
        server.handle_request()
    finally:
        server.server_close()

    if callback.get("error"):
        raise RuntimeError(f"Spotify authorization was not granted: {callback['error']}")
    if not callback.get("code") or callback.get("state") != state:
        raise RuntimeError("No valid OAuth callback received (missing code or state mismatch).")

    token = token_request({
        "grant_type": "authorization_code",
        "code": callback["code"],
        "redirect_uri": redirect_uri,
        "client_id": CLIENT_ID,
        "code_verifier": verifier,
    })
    token["expires_at"] = time.time() + int(token.get("expires_in", 3600))
    save_token(token)
    return token


def get_access_token() -> str:
    token = load_token()
    if token and token.get("expires_at", 0) > time.time() + 60:
        return token["access_token"]

    if token and token.get("refresh_token"):
        try:
            return refresh_access_token(token)["access_token"]
        except RuntimeError as exc:
            print(f"Token refresh did not work ({exc}). A new authorization is required.")

    return authorize()["access_token"]


class SpotifyAPI:
    def __init__(self, access_token: str):
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bearer {access_token}"})

    def get_json(self, url: str, params: dict | None = None) -> dict:
        for attempt in range(5):
            response = self.session.get(url, params=params, timeout=45)

            if response.status_code == 401:
                raise RuntimeError(
                    "Spotify returned 401 Unauthorized. Re-run the script to refresh "
                    "or renew authorization."
                )
            if response.status_code == 429:
                wait = int(response.headers.get("Retry-After", "5"))
                print(f"Rate limited; waiting {wait} seconds.")
                time.sleep(max(wait, 1))
                continue
            if response.status_code in (500, 502, 503, 504):
                time.sleep(2 ** attempt)
                continue
            if response.status_code == 403:
                raise PermissionError(
                    "Spotify returned 403 Forbidden. The endpoint may not be available "
                    "to this app's access tier, or the required permission was not granted."
                )
            response.raise_for_status()
            return response.json()

        raise RuntimeError(f"Spotify API request failed after retries: {url}")

    def get_all(self, endpoint: str, params: dict | None = None) -> list[dict]:
        url = API_BASE + endpoint
        query = {"limit": 50, **(params or {})}
        collected: list[dict] = []

        while url:
            page = self.get_json(url, query)
            items = page.get("items") or []
            collected.extend(item for item in items if item is not None)
            url = page.get("next")
            query = None  # Spotify's next URL already includes its query string.

        return collected


def names(items: list[dict] | None) -> str:
    return ", ".join(x.get("name", "") for x in (items or []) if x)


def spotify_url(obj: dict) -> str:
    return (obj.get("external_urls") or {}).get("spotify", "")


def image_url(obj: dict) -> str:
    images = obj.get("images") or []
    return images[0].get("url", "") if images else ""


def export_csv(filename: str, rows: list[dict], columns: list[str]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = DATA_DIR / filename
    fieldnames = ["extracted_at_utc", *columns]
    timestamp = utc_now()

    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({"extracted_at_utc": timestamp, **row})

    print(f"  OK  {filename}: {len(rows)} rows")


def extract_top_tracks(api: SpotifyAPI) -> list[dict]:
    rows = []
    for time_range in TIME_RANGES:
        tracks = api.get_all("/me/top/tracks", {"time_range": time_range})
        for rank, track in enumerate(tracks, start=1):
            album = track.get("album") or {}
            rows.append({
                "time_range": time_range,
                "rank": rank,
                "track_id": track.get("id"),
                "track_name": track.get("name"),
                "artists": names(track.get("artists")),
                "album_name": album.get("name"),
                "album_id": album.get("id"),
                "release_date": album.get("release_date"),
                "duration_ms": track.get("duration_ms"),
                "explicit": track.get("explicit"),
                "popularity": track.get("popularity"),
                "spotify_url": spotify_url(track),
            })
    return rows


def extract_top_artists(api: SpotifyAPI) -> list[dict]:
    rows = []
    for time_range in TIME_RANGES:
        artists = api.get_all("/me/top/artists", {"time_range": time_range})
        for rank, artist in enumerate(artists, start=1):
            rows.append({
                "time_range": time_range,
                "rank": rank,
                "artist_id": artist.get("id"),
                "artist_name": artist.get("name"),
                "genres": ", ".join(artist.get("genres") or []),
                "popularity": artist.get("popularity"),
                "followers": (artist.get("followers") or {}).get("total"),
                "spotify_url": spotify_url(artist),
            })
    return rows


def extract_saved_tracks(api: SpotifyAPI) -> list[dict]:
    rows = []
    for item in api.get_all("/me/tracks"):
        track = item.get("track") or {}
        album = track.get("album") or {}
        rows.append({
            "added_at": item.get("added_at"),
            "track_id": track.get("id"),
            "track_name": track.get("name"),
            "artists": names(track.get("artists")),
            "album_name": album.get("name"),
            "album_id": album.get("id"),
            "release_date": album.get("release_date"),
            "duration_ms": track.get("duration_ms"),
            "explicit": track.get("explicit"),
            "popularity": track.get("popularity"),
            "album_image_url": image_url(album),
            "spotify_url": spotify_url(track),
        })
    return rows


def extract_saved_albums(api: SpotifyAPI) -> list[dict]:
    rows = []
    for item in api.get_all("/me/albums"):
        album = item.get("album") or {}
        rows.append({
            "added_at": item.get("added_at"),
            "album_id": album.get("id"),
            "album_name": album.get("name"),
            "artists": names(album.get("artists")),
            "release_date": album.get("release_date"),
            "album_type": album.get("album_type"),
            "total_tracks": album.get("total_tracks"),
            "image_url": image_url(album),
            "spotify_url": spotify_url(album),
        })
    return rows


def extract_playlists(api: SpotifyAPI) -> list[dict]:
    rows = []
    for playlist in api.get_all("/me/playlists"):
        owner = playlist.get("owner") or {}
        # Current playlist responses expose item_count under "items";
        # retain compatibility with the older "tracks" object.
        item_count = (playlist.get("items") or {}).get("total")
        if item_count is None:
            item_count = (playlist.get("tracks") or {}).get("total")
        rows.append({
            "playlist_id": playlist.get("id"),
            "playlist_name": playlist.get("name"),
            "description": playlist.get("description"),
            "owner_id": owner.get("id"),
            "owner_name": owner.get("display_name"),
            "public": playlist.get("public"),
            "collaborative": playlist.get("collaborative"),
            "item_count": item_count,
            "snapshot_id": playlist.get("snapshot_id"),
            "spotify_url": spotify_url(playlist),
        })
    return rows


DATASETS = [
    ("top_tracks.csv", extract_top_tracks, [
        "time_range", "rank", "track_id", "track_name", "artists",
        "album_name", "album_id", "release_date", "duration_ms",
        "explicit", "popularity", "spotify_url",
    ]),
    ("top_artists.csv", extract_top_artists, [
        "time_range", "rank", "artist_id", "artist_name", "genres",
        "popularity", "followers", "spotify_url",
    ]),
    ("saved_tracks.csv", extract_saved_tracks, [
        "added_at", "track_id", "track_name", "artists", "album_name",
        "album_id", "release_date", "duration_ms", "explicit",
        "popularity", "album_image_url", "spotify_url",
    ]),
    ("saved_albums.csv", extract_saved_albums, [
        "added_at", "album_id", "album_name", "artists", "release_date",
        "album_type", "total_tracks", "image_url", "spotify_url",
    ]),
    ("playlists.csv", extract_playlists, [
        "playlist_id", "playlist_name", "description", "owner_id",
        "owner_name", "public", "collaborative", "item_count",
        "snapshot_id", "spotify_url",
    ]),
]


def main() -> int:
    print("=" * 58)
    print(" Spotify Dashboard - Personal Data Extractor")
    print("=" * 58)
    validate_config()

    access_token = get_access_token()
    if "--auth-only" in sys.argv:
        print("\nSpotify authorization successful.")
        print("Token saved locally. No datasets were extracted.")
        return 0
    api = SpotifyAPI(access_token)

    failures = []
    for filename, extractor, columns in DATASETS:
        print(f"\nExtracting {filename}...")
        try:
            rows = extractor(api)
            export_csv(filename, rows, columns)
        except Exception as exc:
            failures.append((filename, str(exc)))
            print(f"  FAILED {filename}: {exc}")

    print("\n" + "=" * 58)
    if failures:
        print(f"Finished with {len(failures)} dataset error(s).")
        for filename, message in failures:
            print(f"- {filename}: {message}")
        print("Successful CSV exports were kept; failed files were not overwritten.")
        return 1

    print("All five datasets exported successfully.")
    print(f"Output folder: {DATA_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
