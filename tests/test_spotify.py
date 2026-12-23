import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from spotipy.exceptions import SpotifyException
from spotipy.oauth2 import SpotifyOauthError

from app.routers import spotify


def _track() -> dict:
    return {
        "id": "track-id",
        "name": "Test Track",
        "is_local": False,
        "artists": [{"id": "artist-id", "name": "Test Artist"}],
        "album": {"name": "Test Album", "images": [{"url": "image-url"}]},
        "external_urls": {"spotify": "spotify-url"},
        "duration_ms": 185000,
    }


def setup_function():
    spotify._playlist_total_cache.clear()
    spotify._artist_genres_cache.clear()


def test_fetch_random_track_retries_local_tracks():
    client = MagicMock()
    client.playlist_tracks.side_effect = [
        {"total": 2},
        {"items": [{"track": {"id": None, "is_local": True}}]},
        {"items": [{"track": _track()}]},
    ]
    client.artist.return_value = {"genres": ["pop"]}

    with (
        patch("app.routers.spotify._get_client", return_value=client),
        patch("app.routers.spotify.random.sample", return_value=[0, 1]),
    ):
        result = spotify._fetch_random_track("playlist-id")

    assert result == {
        "name": "Test Track",
        "artists": "Test Artist",
        "album": "Test Album",
        "url": "spotify-url",
        "image": "image-url",
        "duration": "3:05",
        "genres": ["pop"],
    }
    assert client.playlist_tracks.call_count == 3


def test_fetch_random_track_keeps_track_when_genres_fail():
    client = MagicMock()
    client.playlist_tracks.side_effect = [
        {"total": 1},
        {"items": [{"track": _track()}]},
    ]
    client.artist.side_effect = RuntimeError("genre lookup failed")

    with patch("app.routers.spotify._get_client", return_value=client):
        result = spotify._fetch_random_track("playlist-id")

    assert result is not None
    assert result["name"] == "Test Track"
    assert result["genres"] == []


def test_fetch_random_track_returns_actionable_error_when_spotify_fails():
    client = MagicMock()
    client.playlist_tracks.side_effect = RuntimeError("request failed")

    with patch("app.routers.spotify._get_client", return_value=client):
        result = spotify._fetch_random_track("playlist-id")

    assert result == {
        "error": "Spotify API 요청에 실패했습니다. API 서버 로그에서 원인을 확인해주세요."
    }


def test_fetch_random_track_reports_when_playlist_has_no_playable_tracks():
    client = MagicMock()
    client.playlist_tracks.side_effect = [
        {"total": 1},
        {"items": [{"track": {"id": None, "is_local": True}}]},
    ]

    with patch("app.routers.spotify._get_client", return_value=client):
        result = spotify._fetch_random_track("playlist-id")

    assert result == {
        "error": (
            "재생목록에서 재생 가능한 곡을 찾지 못했습니다. "
            "재생목록에 공개된 Spotify 곡이 있는지 확인해주세요."
        )
    }


def test_fetch_random_track_falls_back_when_refresh_token_is_revoked():
    revoked_client = MagicMock()
    revoked_client.playlist_tracks.side_effect = SpotifyOauthError(
        "Spotify refresh failed",
        error="invalid_grant",
        error_description="Refresh token revoked",
    )
    app_client = MagicMock()
    app_client.playlist_tracks.side_effect = [
        {"total": 1},
        {"items": [{"track": _track()}]},
    ]
    app_client.artist.return_value = {"genres": ["pop"]}

    with (
        patch.object(spotify, "_client", revoked_client),
        patch.object(spotify, "_create_client_credentials", return_value=app_client),
        patch.object(spotify.settings, "SPOTIFY_CLIENT_ID", "client-id"),
        patch.object(spotify.settings, "SPOTIFY_CLIENT_SECRET", "client-secret"),
        patch("app.routers.spotify.random.sample", return_value=[0]),
    ):
        result = spotify._fetch_random_track("playlist-id")

    assert result is not None
    assert result["name"] == "Test Track"
    assert app_client.playlist_tracks.call_count == 2


@pytest.mark.parametrize("http_status", [403, 404])
def test_fetch_random_track_skips_unavailable_playlist(http_status):
    client = MagicMock()
    client.playlist_tracks.side_effect = SpotifyException(http_status, -1, "not found")

    with patch("app.routers.spotify._get_client", return_value=client):
        result = spotify._fetch_random_track("playlist-id")

    assert result is None


def test_random_track_tries_another_playlist_when_one_is_unavailable():
    track = {"name": "Test Track", "url": "spotify-url"}

    async def run():
        with (
            patch.object(spotify.settings, "SPOTIFY_PLAYLIST_ID", ["missing", "available"]),
            patch("app.routers.spotify.random.sample", return_value=["missing", "available"]),
            patch(
                "app.routers.spotify.asyncio.to_thread",
                new_callable=AsyncMock,
                side_effect=[None, track],
            ) as to_thread,
        ):
            result = await spotify.random_track()

        assert to_thread.await_count == 2
        return result

    assert asyncio.run(run()) == track
