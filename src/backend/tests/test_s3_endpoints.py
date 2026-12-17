"""Backend calls use S3_ENDPOINT, browsers use S3_ENDPOINT_UPLOAD/DOWNLOAD."""

import pytest
from app import s3
from app.config import Settings

S3 = "https://s3.amazonaws.com"
ACCELERATE = "https://s3-accelerate.amazonaws.com"
CDN = "https://cdn.example.com"


@pytest.mark.parametrize(
    ("endpoint", "upload", "download", "expected"),
    [
        (S3, "", "", (S3, S3, S3)),
        (S3, ACCELERATE, "", (S3, ACCELERATE, ACCELERATE)),
        (S3, ACCELERATE, CDN, (S3, ACCELERATE, CDN)),
        # Deployments from before S3_ENDPOINT existed
        ("", ACCELERATE, CDN, (ACCELERATE, ACCELERATE, CDN)),
    ],
)
def test_endpoint_fallbacks(endpoint, upload, download, expected):
    cfg = Settings(
        S3_ENDPOINT=endpoint,
        S3_ENDPOINT_UPLOAD=upload,
        S3_ENDPOINT_DOWNLOAD=download,
    )

    assert (
        cfg.S3_ENDPOINT,
        cfg.S3_ENDPOINT_UPLOAD,
        cfg.S3_ENDPOINT_DOWNLOAD,
    ) == expected


def test_backend_and_browser_uploads_use_their_own_endpoint(monkeypatch):
    monkeypatch.setattr(s3.settings, "S3_ENDPOINT", S3)
    monkeypatch.setattr(s3.settings, "S3_ENDPOINT_UPLOAD", ACCELERATE)
    monkeypatch.setattr(s3, "_create_client", lambda endpoint: endpoint)

    assert s3.s3_client() == S3
    assert s3._presign_client_for_upload() == ACCELERATE
