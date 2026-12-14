"""Backend calls use S3_ENDPOINT, browsers use S3_ENDPOINT_UPLOAD/DOWNLOAD."""

import pytest
from app import s3
from app.config import Settings

S3 = "https://s3.amazonaws.com"
ACCELERATE = "https://s3-accelerate.amazonaws.com"
CDN = "https://cdn.example.com"


def _settings(monkeypatch, **endpoints) -> Settings:
    for name in ("S3_ENDPOINT", "S3_ENDPOINT_UPLOAD", "S3_ENDPOINT_DOWNLOAD"):
        monkeypatch.delenv(name, raising=False)
    return Settings(_env_file=None, **endpoints)


def test_single_endpoint_is_used_everywhere(monkeypatch):
    cfg = _settings(monkeypatch, S3_ENDPOINT="http://rustfs:9000")

    assert cfg.S3_ENDPOINT == "http://rustfs:9000"
    assert cfg.S3_ENDPOINT_UPLOAD == "http://rustfs:9000"
    assert cfg.S3_ENDPOINT_DOWNLOAD == "http://rustfs:9000"


def test_all_three_endpoints_are_kept_when_set(monkeypatch):
    cfg = _settings(
        monkeypatch,
        S3_ENDPOINT=S3,
        S3_ENDPOINT_UPLOAD=ACCELERATE,
        S3_ENDPOINT_DOWNLOAD=CDN,
    )

    assert cfg.S3_ENDPOINT == S3
    assert cfg.S3_ENDPOINT_UPLOAD == ACCELERATE
    assert cfg.S3_ENDPOINT_DOWNLOAD == CDN


def test_upload_only_config_keeps_working(monkeypatch):
    cfg = _settings(
        monkeypatch, S3_ENDPOINT_UPLOAD=ACCELERATE, S3_ENDPOINT_DOWNLOAD=CDN
    )

    assert cfg.S3_ENDPOINT == ACCELERATE
    assert cfg.S3_ENDPOINT_UPLOAD == ACCELERATE
    assert cfg.S3_ENDPOINT_DOWNLOAD == CDN


def test_empty_strings_are_treated_as_unset(monkeypatch):
    cfg = _settings(
        monkeypatch,
        S3_ENDPOINT="http://localhost:9000",
        S3_ENDPOINT_UPLOAD="",
        S3_ENDPOINT_DOWNLOAD="",
    )

    assert cfg.S3_ENDPOINT_UPLOAD == "http://localhost:9000"
    assert cfg.S3_ENDPOINT_DOWNLOAD == "http://localhost:9000"


@pytest.fixture
def split_endpoints(monkeypatch):
    monkeypatch.setattr(s3.settings, "S3_ENDPOINT", S3)
    monkeypatch.setattr(s3.settings, "S3_ENDPOINT_UPLOAD", ACCELERATE)
    monkeypatch.setattr(s3.settings, "S3_ENDPOINT_DOWNLOAD", CDN)
    monkeypatch.setattr(s3.settings, "S3_ACCESS_KEY", "key")
    monkeypatch.setattr(s3.settings, "S3_SECRET_KEY", "secret")
    create_client = s3._create_client
    create_client.cache_clear()
    yield
    create_client.cache_clear()


def test_backend_client_uses_plain_s3(split_endpoints):
    assert s3.s3_client()._base_url.host == "s3.amazonaws.com"


class _RecordingClient:
    """Avoids minio's network region lookup when presigning."""

    def __init__(self, endpoint):
        self.endpoint = endpoint

    def presigned_get_object(self, *args, **kwargs):
        return self.endpoint


def test_internal_presigned_get_uses_plain_s3(split_endpoints, monkeypatch):
    monkeypatch.setattr(s3, "_create_client", _RecordingClient)

    url = s3.generate_presigned_get_url(
        "dronetm-prod", "projects/a/dem.tif", internal=True
    )

    assert url == S3
