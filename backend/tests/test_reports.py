"""End-to-end tests for POST /api/v1/reports and image validation."""

import io
import random

from PIL import Image


def _make_valid_image_bytes() -> bytes:
    """A 300x300 RGB PNG with enough noise to pass the blur/tiny/screenshot checks."""
    img = Image.new("RGB", (300, 300))
    pixels = [
        (random.randrange(256), random.randrange(256), random.randrange(256))
        for _ in range(300 * 300)
    ]
    img.putdata(pixels)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_tiny_image_bytes() -> bytes:
    """A 10x10 PNG that should be rejected as too small."""
    img = Image.new("RGB", (10, 10), (255, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


_BASE_FORM = {
    "lat": "8.91",
    "lon": "76.63",
    "obstacle_type": "waterlogging",
    "reported_severity": "ankle",
}


# ---------------------------------------------------------------------------
# POST /api/v1/reports
# ---------------------------------------------------------------------------


async def test_submit_report_valid(client):
    files = {"image": ("report.png", _make_valid_image_bytes(), "image/png")}
    data = dict(_BASE_FORM, taken_at="2026-01-01T12:00:00+00:00")
    resp = await client.post("/api/v1/reports", data=data, files=files)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert "report_id" in body and body["report_id"]
    assert "cluster_id" in body and body["cluster_id"]
    assert "trust" in body
    assert "cnn_prob" in body
    assert "image_url" in body


async def test_submit_report_no_image(client):
    """A report without an image should still be accepted."""
    resp = await client.post("/api/v1/reports", data=dict(_BASE_FORM))
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["image_url"] is None


async def test_submit_report_invalid_image_type(client):
    files = {"image": ("report.txt", b"this is not an image", "text/plain")}
    resp = await client.post("/api/v1/reports", data=dict(_BASE_FORM), files=files)
    assert resp.status_code == 400, resp.text
    assert "Unsupported image type" in resp.json().get("detail", "")


async def test_submit_report_image_too_small(client):
    files = {"image": ("tiny.png", _make_tiny_image_bytes(), "image/png")}
    resp = await client.post("/api/v1/reports", data=dict(_BASE_FORM), files=files)
    assert resp.status_code == 400, resp.text


async def test_submit_report_missing_fields(client):
    resp = await client.post("/api/v1/reports", data={"lon": "76.63"})
    assert resp.status_code == 422, resp.text


async def test_submit_report_missing_required_field_lat(client):
    data = dict(_BASE_FORM)
    del data["lat"]
    resp = await client.post("/api/v1/reports", data=data)
    assert resp.status_code == 422, resp.text


async def test_submit_report_invalid_severity_still_accepted(client):
    """Severity is a free-form string; odd values are not rejected at ingest."""
    files = {"image": ("report.png", _make_valid_image_bytes(), "image/png")}
    data = dict(_BASE_FORM, reported_severity="knee-deep")
    resp = await client.post("/api/v1/reports", data=data, files=files)
    assert resp.status_code == 201, resp.text
