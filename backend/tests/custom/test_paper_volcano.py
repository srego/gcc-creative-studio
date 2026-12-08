# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Unit tests for the Paper Volcano Lab custom module."""

import base64
import io
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException
from google.genai import types
from PIL import Image
import pytest

from src.custom import include_custom_routers
from src.custom.paper_volcano.paper_volcano_dto import (
    InputImageDTO,
    PaperVolcanoRequestDTO,
)
from src.custom.paper_volcano.paper_volcano_service import (
    ALL_MODES,
    PaperVolcanoService,
    _compute_unmasked_pixel_drift,
    _extract_binary_mask_from_rgba,
    _prepare_transparent_mask_edit_inputs,
)


def _make_png_bytes(
    color: tuple[int, ...],
    size: tuple[int, int] = (32, 32),
    mode: str = "RGB",
) -> bytes:
    im = Image.new(mode, size, color)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _make_b64_png(
    color: tuple[int, ...],
    size: tuple[int, int] = (32, 32),
    mode: str = "RGB",
) -> str:
    raw = _make_png_bytes(color=color, size=size, mode=mode)
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


def test_custom_router_auto_discovery(api_client, monkeypatch):
    """Verify include_custom_routers mounts paper_volcano automatically on main app."""
    monkeypatch.delenv("NANO_BANANA_3_MODEL_ID", raising=False)
    monkeypatch.delenv("PAPER_VOLCANO_MODEL_ID", raising=False)
    monkeypatch.setattr(
        "src.custom.paper_volcano.paper_volcano_service.os.path.isfile",
        lambda _: False,
    )
    app = FastAPI()
    mounted = include_custom_routers(app)
    assert "paper_volcano" in mounted
    openapi_paths = set(app.openapi().get("paths", {}).keys())
    assert "/api/v1/custom/paper-volcano/health" in openapi_paths
    assert "/api/v1/custom/paper-volcano/generate" in openapi_paths
    assert "/api/v1/custom/paper-volcano/save-to-gallery" in openapi_paths
    assert "/api/v1/custom/paper-volcano/runs/{run_id}/download-zip" in openapi_paths
    assert "/api/v1/custom/paper-volcano/runs/{run_id}/labels" in openapi_paths
    assert "/api/v1/custom/paper-volcano/runs/compose" in openapi_paths
    assert "/api/v1/custom/paper-volcano/gallery-item/{media_item_id}" in openapi_paths

    # Verify live HTTP route through Creative Studio's main FastAPI app
    resp = api_client.get("/api/v1/custom/paper-volcano/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["model"] == "gemini-nano-banana-3"
    assert body["location"] == "global"
    assert len(body["modes"]) == 10


def test_model_id_defaults_to_ga_and_respects_env_overrides(monkeypatch):
    """Verify model_id defaults to gemini-nano-banana-3 and honors env overrides."""
    monkeypatch.delenv("NANO_BANANA_3_MODEL_ID", raising=False)
    monkeypatch.delenv("PAPER_VOLCANO_MODEL_ID", raising=False)
    monkeypatch.setattr(
        "src.custom.paper_volcano.paper_volcano_service.os.path.isfile",
        lambda _: False,
    )
    svc = PaperVolcanoService()
    assert svc.model_id == "gemini-nano-banana-3"

    monkeypatch.setenv("PAPER_VOLCANO_MODEL_ID", "legacy-override")
    assert svc.model_id == "legacy-override"

    monkeypatch.setenv("NANO_BANANA_3_MODEL_ID", "ga-override")
    assert svc.model_id == "ga-override"


def test_extract_binary_mask_from_rgba():
    """Verify transparent RGBA image yields a crisp binary mask PNG data URL."""
    im = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    for x in range(4, 12):
        for y in range(4, 12):
            im.putpixel((x, y), (200, 100, 50, 255))
    buf = io.BytesIO()
    im.save(buf, format="PNG")

    mask_url = _extract_binary_mask_from_rgba(buf.getvalue())
    assert mask_url is not None
    assert mask_url.startswith("data:image/png;base64,")

    mask_bytes = base64.b64decode(mask_url.split(",", 1)[1])
    with Image.open(io.BytesIO(mask_bytes)) as mask_im:
        assert mask_im.getpixel((0, 0)) == 0
        assert mask_im.getpixel((8, 8)) == 255


def test_compute_unmasked_pixel_drift():
    """Verify empirical unmasked pixel drift equals 0.0 when unmasked pixels match."""
    base = Image.new("RGB", (16, 16), (100, 120, 140))
    out = base.copy()
    mask = Image.new("L", (16, 16), 0)
    # Paint white mask in center and drastically change output ONLY inside mask
    for x in range(4, 12):
        for y in range(4, 12):
            mask.putpixel((x, y), 255)
            out.putpixel((x, y), (250, 10, 10))

    b_buf, m_buf, o_buf = io.BytesIO(), io.BytesIO(), io.BytesIO()
    base.save(b_buf, format="PNG")
    mask.save(m_buf, format="PNG")
    out.save(o_buf, format="PNG")

    drift = _compute_unmasked_pixel_drift(
        b_buf.getvalue(), m_buf.getvalue(), o_buf.getvalue()
    )
    assert drift == 0.0


def test_gcs_allowlist_blocks_foreign_bucket(monkeypatch):
    """Verify GCS input allowlist rejects buckets outside GENMEDIA_BUCKET."""
    monkeypatch.setenv("PAPER_VOLCANO_GCS_BUCKET", "my-studio-bucket")
    svc = PaperVolcanoService()
    assert (
        svc._validate_gcs_uri("gs://my-studio-bucket/foo/bar.png")
        == "gs://my-studio-bucket/foo/bar.png"
    )
    with pytest.raises(HTTPException) as exc_info:
        svc._validate_gcs_uri("gs://foreign-unauthorized-bucket/secret.png")
    assert exc_info.value.status_code == 403


def test_exact_pixel_sizing_and_upscale_payloads(monkeypatch):
    """Verify exact WxH and UPSCALE configs match Nano Banana 3 schema."""
    monkeypatch.setenv("PAPER_VOLCANO_PROJECT_ID", "test-project-id")
    svc = PaperVolcanoService()

    # Exact pixel sizing
    exact_req = PaperVolcanoRequestDTO(
        mode="resolution",
        prompt="Oceanfront luxury pool hero banner",
        image_size="1920x640",
        aspect_ratio="16:9",  # Should be omitted when exact WxH is provided
        thinking_level="MEDIUM",
    )
    bundle = svc._build_request_bundle(exact_req, "run123")
    assert bundle["norm_ratio"] is None
    assert bundle["config"].http_options.extra_body["generationConfig"]["imageConfig"]["imageSize"] == "1920x640"

    # Reject out-of-range exact pixel dimensions
    bad_req = PaperVolcanoRequestDTO(
        mode="resolution",
        prompt="Too wide",
        image_size="4000x500",
    )
    with pytest.raises(HTTPException) as exc_info:
        svc._build_request_bundle(bad_req, "runbad")
    assert exc_info.value.status_code == 400

    # Dedicated UPSCALE mode
    upscale_req = PaperVolcanoRequestDTO(
        mode="resolution",
        prompt="",
        task="UPSCALE",
        image_size="4K",
        images=[InputImageDTO(data_base64=_make_b64_png((10, 20, 30)), role="base")],
    )
    up_bundle = svc._build_request_bundle(upscale_req, "runup")
    assert up_bundle["config"].response_modalities == ["IMAGE"]
    assert up_bundle["config"].http_options.extra_body["generationConfig"]["imageConfig"]["task"] == "UPSCALE"


def test_transparency_and_mask_edit_payloads(monkeypatch):
    """Verify background=TRANSPARENT and BASE_IMAGE+MASK referenceType extra_body."""
    monkeypatch.setenv("PAPER_VOLCANO_PROJECT_ID", "test-project-id")
    svc = PaperVolcanoService()

    trans_req = PaperVolcanoRequestDTO(
        mode="transparency",
        prompt="Luxury amber bath serum bottle on transparent background",
        aspect_ratio="1:1",
        image_size="1K",
    )
    t_bundle = svc._build_request_bundle(trans_req, "runtr")
    assert t_bundle["config"].http_options.extra_body["generationConfig"]["imageConfig"]["background"] == "TRANSPARENT"

    mask_req = PaperVolcanoRequestDTO(
        mode="mask-edit",
        prompt="Replace masked area with ceramic vase",
        images=[
            InputImageDTO(data_base64=_make_b64_png((100, 100, 100)), role="base"),
            InputImageDTO(data_base64=_make_b64_png((255, 255, 255)), role="mask"),
            InputImageDTO(data_base64=_make_b64_png((50, 90, 200)), role="reference"),
        ],
    )
    m_bundle = svc._build_request_bundle(mask_req, "runmk")
    parts = m_bundle["config"].http_options.extra_body["contents"][0]["parts"]
    assert parts[0]["imageMetadata"] == {"referenceType": "BASE_IMAGE"}
    assert parts[1]["imageMetadata"] == {"referenceType": "MASK"}
    assert "imageMetadata" not in parts[2]
    assert parts[3] == {"text": "Replace masked area with ceramic vase"}


def test_url_context_and_gcs_output_payloads(monkeypatch):
    """Verify GoogleSearch grounding tool and outputUriPrefix direct GCS config."""
    monkeypatch.setenv("PAPER_VOLCANO_PROJECT_ID", "test-project-id")
    monkeypatch.setenv("PAPER_VOLCANO_GCS_BUCKET", "test-genmedia-bucket")
    svc = PaperVolcanoService()

    url_req = PaperVolcanoRequestDTO(
        mode="url-context",
        prompt="Create brand hero banner",
        source_url="https://example.com/",
        enable_web_search=True,
        enable_image_search=True,
    )
    u_bundle = svc._build_request_bundle(url_req, "runurl")
    assert u_bundle["config"].tools is not None
    assert len(u_bundle["config"].tools) == 1
    assert "https://example.com/" in u_bundle["prompt"]

    gcs_req = PaperVolcanoRequestDTO(
        mode="gcs-output",
        prompt="4K architectural resort lobby",
        image_size="4K",
        output_gcs_subfolder="demo_campaign",
    )
    g_bundle = svc._build_request_bundle(gcs_req, "rungcs")
    assert g_bundle["gcs_prefix"] == "gs://test-genmedia-bucket/paper_volcano_outputs/demo_campaign/rungcs/"
    assert g_bundle["config"].generation_output_config.output_uri_prefix == g_bundle["gcs_prefix"]


def test_multiturn_session_and_error_translation(monkeypatch):
    """Verify multi-turn history persistence and 429/404 HTTP error mapping."""
    monkeypatch.delenv("NANO_BANANA_3_MODEL_ID", raising=False)
    monkeypatch.delenv("PAPER_VOLCANO_MODEL_ID", raising=False)
    monkeypatch.setattr(
        "src.custom.paper_volcano.paper_volcano_service.os.path.isfile",
        lambda _: False,
    )
    monkeypatch.setenv("PAPER_VOLCANO_PROJECT_ID", "test-project-id")
    svc = PaperVolcanoService()

    calls = []
    out_png = _make_png_bytes((30, 60, 90))

    class StubModels:
        def generate_content(self, model, contents, config):
            calls.append((model, contents, config))
            model_content = types.Content(
                role="model",
                parts=[types.Part.from_bytes(data=out_png, mime_type="image/png")],
            )
            return SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        finish_reason=types.FinishReason.STOP,
                        content=model_content,
                        grounding_metadata=None,
                    )
                ],
                usage_metadata=SimpleNamespace(total_token_count=1234),
            )

    monkeypatch.setattr(
        "src.custom.paper_volcano.paper_volcano_service.get_custom_genai_client",
        lambda **kwargs: SimpleNamespace(models=StubModels()),
    )

    res1 = svc._call_vertex_sync(
        PaperVolcanoRequestDTO(mode="multiturn", prompt="Turn 1 poolside morning")
    )
    assert calls[0][0] == "gemini-nano-banana-3"
    assert res1.model == "gemini-nano-banana-3"
    assert res1.api_config_summary["model"] == "Nano Banana 3"
    assert res1.session_id is not None
    assert res1.turn_index == 1
    assert len(res1.artifacts) == 1

    res2 = svc._call_vertex_sync(
        PaperVolcanoRequestDTO(
            mode="multiturn",
            prompt="Turn 2 shift to twilight",
            session_id=res1.session_id,
        )
    )
    assert res2.turn_index == 2
    assert len(calls[1][1]) == 3  # turn1 user + turn1 model + turn2 user
    assert svc.reset_session(res1.session_id) is True

    # 429 error translation
    class QuotaModels:
        def generate_content(self, model, contents, config):
            raise RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded")

    monkeypatch.setattr(
        "src.custom.paper_volcano.paper_volcano_service.get_custom_genai_client",
        lambda **kwargs: SimpleNamespace(models=QuotaModels()),
    )
    with pytest.raises(HTTPException) as exc_info:
        svc._call_vertex_sync(
            PaperVolcanoRequestDTO(mode="transparency", prompt="Spa bottle")
        )
    assert exc_info.value.status_code == 429
    assert "Early Access" not in exc_info.value.detail

    # 404/403 error translation
    class NotFoundModels:
        def generate_content(self, model, contents, config):
            raise RuntimeError("404 NOT_FOUND: model not found")

    monkeypatch.setattr(
        "src.custom.paper_volcano.paper_volcano_service.get_custom_genai_client",
        lambda **kwargs: SimpleNamespace(models=NotFoundModels()),
    )
    with pytest.raises(HTTPException) as nf_exc:
        svc._call_vertex_sync(
            PaperVolcanoRequestDTO(mode="transparency", prompt="Spa bottle")
        )
    assert nf_exc.value.status_code == 403
    assert svc.model_id in nf_exc.value.detail
    assert "Early Access" not in nf_exc.value.detail
    assert len(ALL_MODES) == 10


def test_zip_download_and_idempotent_gallery_save(monkeypatch, tmp_path):
    """Verify multi-layer ZIP bundling and duplicate-free Gallery save."""
    import asyncio
    import zipfile

    svc = PaperVolcanoService()
    p1 = tmp_path / "l1.png"
    p2 = tmp_path / "l2.png"
    p1.write_bytes(_make_png_bytes((20, 40, 60)))
    p2.write_bytes(_make_png_bytes((120, 140, 160)))
    svc._store_run(
        run_id="runzip123",
        mode="layers",
        prompt="Split layers",
        aspect_ratio="16:9",
        artifact_entries=[
            {"index": 0, "label": "Torii Corridor", "path": str(p1), "filename": "l1.png", "mime_type": "image/png", "gcs_uri": None},
            {"index": 1, "label": "Headline Text", "path": str(p2), "filename": "l2.png", "mime_type": "image/png", "gcs_uri": None},
        ],
    )

    bundled = svc.get_cached_zip("runzip123")
    assert bundled is not None
    zip_bytes, zip_name = bundled
    assert zip_name.endswith(".zip")
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = zf.namelist()
        assert names == ["01_torii_corridor.png", "02_headline_text.png"]

    # Idempotent save_run_to_gallery: second call returns already_saved=True without re-uploading
    uploads = []

    class FakeGcs:
        def __init__(self, bucket_name=None):
            pass

        def upload_file_to_gcs(self, local_path, blob_name, mime_type):
            uploads.append(blob_name)
            return f"gs://test-bucket/{blob_name}"

    class FakeDb:
        def __init__(self):
            self.added = []

        async def execute(self, *args, **kwargs):
            return SimpleNamespace(scalar_one_or_none=lambda: 1)

        def add(self, obj):
            obj.id = 777
            self.added.append(obj)

        async def commit(self):
            pass

        async def refresh(self, obj):
            pass

        async def rollback(self):
            pass

    monkeypatch.setattr(
        "src.custom.paper_volcano.paper_volcano_service.GcsService", FakeGcs
    )
    fake_db = FakeDb()

    id1, uris1, already1, folder1 = asyncio.run(
        svc.save_run_to_gallery("runzip123", 1, 1, "sergio@google.com", fake_db)
    )
    assert id1 == 777
    assert already1 is False
    assert folder1 is None
    assert len(uris1) == 2
    assert len(uploads) == 2

    id2, uris2, already2, folder2 = asyncio.run(
        svc.save_run_to_gallery("runzip123", 1, 1, "sergio@google.com", fake_db)
    )
    assert id2 == 777
    assert already2 is True
    assert folder2 is None
    assert uris2 == uris1
    assert len(uploads) == 2  # Zero duplicate uploads
    assert len(fake_db.added) == 1  # Zero duplicate MediaItem rows


def test_load_gallery_item_authorizes_before_download_and_preserves_layers(monkeypatch):
    """Verify Gallery -> Nano Banana 3 round-trip checks workspace auth first, restores labels/masks, and prevents duplicate re-save."""
    import asyncio

    svc = PaperVolcanoService()
    layer1_bytes = _make_png_bytes((20, 40, 60, 255), mode="RGBA")
    layer2_im = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
    for x in range(8, 24):
        for y in range(8, 24):
            layer2_im.putpixel((x, y), (220, 180, 60, 255))
    layer2_buf = io.BytesIO()
    layer2_im.save(layer2_buf, format="PNG")
    layer2_bytes = layer2_buf.getvalue()
    gcs_downloads = []

    class FakeGcs:
        def __init__(self, bucket_name=None):
            pass

        def download_bytes_from_gcs(self, uri):
            gcs_downloads.append(uri)
            return layer1_bytes if uri.endswith("1.png") else layer2_bytes

        def upload_file_to_gcs(self, local_path, blob_name, mime_type):
            raise AssertionError("Should not re-upload already-saved Gallery item")

    fake_item = SimpleNamespace(
        id=42,
        workspace_id=9,
        model="nano-banana-3",
        prompt="Split Kyoto torii banner into layers",
        aspect_ratio="16:9",
        titles=["Torii Background", "Headline Text"],
        gcs_uris=[
            "gs://test-bucket/paper_volcano_outputs/r1/layer_1.png",
            "gs://test-bucket/paper_volcano_outputs/r1/layer_2.png",
        ],
        raw_data={
            "mode": "layers",
            "custom_module": "paper_volcano",
            "layer_labels": ["Torii Background", "Headline Text"],
        },
    )

    class FakeDb:
        async def execute(self, *args, **kwargs):
            return SimpleNamespace(scalar_one_or_none=lambda: fake_item)

    monkeypatch.setattr(
        "src.custom.paper_volcano.paper_volcano_service.GcsService", FakeGcs
    )

    # 1. Unauthorized workspace must fail BEFORE touching GCS
    async def deny_ws(wid):
        assert wid == 9
        raise HTTPException(status_code=403, detail="Forbidden workspace")

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            svc.load_gallery_item_as_run(
                media_item_id=42, db=FakeDb(), authorize_workspace=deny_ws
            )
        )
    assert exc_info.value.status_code == 403
    assert gcs_downloads == []

    # 2. Authorized workspace restores layers, labels, binary masks, and idempotent saved state
    authorized_wids = []

    async def allow_ws(wid):
        authorized_wids.append(wid)

    restored = asyncio.run(
        svc.load_gallery_item_as_run(
            media_item_id=42, db=FakeDb(), authorize_workspace=allow_ws
        )
    )
    assert authorized_wids == [9]
    assert len(gcs_downloads) == 2
    assert restored.mode == "layers"
    assert restored.api_config_summary["isNanoBanana3"] is True
    assert restored.api_config_summary["galleryMediaId"] == 42
    assert [a.label for a in restored.artifacts] == [
        "Torii Background",
        "Headline Text",
    ]
    assert restored.artifacts[0].is_background is True
    assert restored.artifacts[1].is_background is False
    assert restored.artifacts[1].mask_data_url is not None

    # 3. Calling save_run_to_gallery on restored run returns already_saved=True without re-uploading
    saved_id, saved_uris, already_saved, _folder_id = asyncio.run(
        svc.save_run_to_gallery(
            restored.run_id, 9, 1, "sergio@google.com", FakeDb()
        )
    )
    assert saved_id == 42
    assert already_saved is True
    assert len(saved_uris) == 2


def test_update_layer_labels_and_legacy_duplicate_titles(monkeypatch, tmp_path):
    """Verify inline layer renames persist to MediaItem & ZIP filenames, and legacy duplicate titles fall back cleanly."""
    import asyncio
    import zipfile

    svc = PaperVolcanoService()
    p1 = tmp_path / "a.png"
    p2 = tmp_path / "b.png"
    p1.write_bytes(_make_png_bytes((20, 40, 60, 255), mode="RGBA"))
    p2.write_bytes(_make_png_bytes((200, 120, 40, 255), mode="RGBA"))

    class FakeGcs:
        def __init__(self, bucket_name=None):
            pass

        def download_bytes_from_gcs(self, uri):
            return p1.read_bytes() if uri.endswith("1.png") else p2.read_bytes()

    legacy_item = SimpleNamespace(
        id=99,
        workspace_id=3,
        model="paper-volcano",
        prompt="Legacy layers",
        aspect_ratio="16:9",
        titles=["Nano Banana 3 · Layers & Cutouts", "Nano Banana 3 · Layers & Cutouts"],
        gcs_uris=[
            "gs://test-bucket/legacy/layer_1.png",
            "gs://test-bucket/legacy/layer_2.png",
        ],
        raw_data={"mode": "layers", "custom_module": "paper_volcano"},
    )

    class FakeDb:
        def __init__(self):
            self.committed = False

        async def execute(self, *args, **kwargs):
            return SimpleNamespace(scalar_one_or_none=lambda: legacy_item)

        async def commit(self):
            self.committed = True

    monkeypatch.setattr(
        "src.custom.paper_volcano.paper_volcano_service.GcsService", FakeGcs
    )

    # 1. Legacy repeated titles should fall back to distinct numbered labels
    restored = asyncio.run(
        svc.load_gallery_item_as_run(media_item_id=99, db=FakeDb())
    )
    assert [a.label for a in restored.artifacts] == ["Layer 1 (Background)", "Layer 2"]

    # 2. Unauthorized rename must be rejected before mutating MediaItem
    async def deny_ws(wid):
        raise HTTPException(status_code=403, detail="Denied")

    db_deny = FakeDb()
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            svc.update_run_labels(
                restored.run_id,
                ["Torii Gates", "Headline Text"],
                db=db_deny,
                media_item_id=99,
                authorize_workspace=deny_ws,
            )
        )
    assert exc_info.value.status_code == 403
    assert db_deny.committed is False

    # 3. Authorized rename persists to MediaItem titles + raw_data.layer_labels AND ZIP archive
    async def allow_ws(wid):
        assert wid == 3

    db_ok = FakeDb()
    labels, media_id, synced = asyncio.run(
        svc.update_run_labels(
            restored.run_id,
            ["Torii Gates", "Headline Text"],
            db=db_ok,
            media_item_id=99,
            authorize_workspace=allow_ws,
        )
    )
    assert synced is True
    assert media_id == 99
    assert db_ok.committed is True
    assert labels == ["Torii Gates", "Headline Text"]
    assert legacy_item.titles == ["Torii Gates", "Headline Text"]
    assert legacy_item.raw_data["layer_labels"] == ["Torii Gates", "Headline Text"]

    bundled = svc.get_cached_zip(restored.run_id)
    assert bundled is not None
    with zipfile.ZipFile(io.BytesIO(bundled[0]), "r") as zf:
        assert zf.namelist() == ["01_torii_gates.png", "02_headline_text.png"]


def test_compose_layers_and_folder_lineage_save(monkeypatch, tmp_path):
    """Verify Apply-to-Layers compose run + saving with folder_id and native source_media_items lineage."""
    import asyncio
    import zipfile

    svc = PaperVolcanoService()
    bg_path = tmp_path / "bg.png"
    text_path = tmp_path / "text.png"
    mask_out_path = tmp_path / "edited.png"
    bg_path.write_bytes(_make_png_bytes((200, 80, 40, 255), mode="RGBA"))
    text_path.write_bytes(_make_png_bytes((255, 255, 255, 255), mode="RGBA"))
    mask_out_path.write_bytes(_make_png_bytes((27, 54, 93, 255), mode="RGBA"))

    svc._store_run(
        run_id="layers_orig",
        mode="layers",
        prompt="Original Kyoto layers",
        aspect_ratio="16:9",
        artifact_entries=[
            {"index": 0, "label": "Torii Gates", "path": str(bg_path), "filename": "bg.png", "mime_type": "image/png", "gcs_uri": None},
            {"index": 1, "label": "Headline Text", "path": str(text_path), "filename": "text.png", "mime_type": "image/png", "gcs_uri": None},
        ],
    )
    svc._store_run(
        run_id="mask_edit_run",
        mode="mask-edit",
        prompt="Navy umbrella",
        aspect_ratio="16:9",
        artifact_entries=[
            {"index": 0, "label": "Output 1", "path": str(mask_out_path), "filename": "edited.png", "mime_type": "image/png", "gcs_uri": None},
        ],
    )

    composed = svc.compose_layers_run(
        layer_sources=[
            {"run_id": "mask_edit_run", "artifact_index": 0, "label": "Torii + Navy Umbrella", "is_background": True},
            {"run_id": "layers_orig", "artifact_index": 1, "label": "Headline Text", "is_background": False},
        ],
        prompt="Kyoto Navy Umbrella v2",
    )
    assert composed.run_id.startswith("comp_")
    assert [a.label for a in composed.artifacts] == [
        "Torii + Navy Umbrella",
        "Headline Text",
    ]
    bundled = svc.get_cached_zip(composed.run_id)
    assert bundled is not None
    with zipfile.ZipFile(io.BytesIO(bundled[0]), "r") as zf:
        assert zf.namelist() == [
            "01_torii_navy_umbrella.png",
            "02_headline_text.png",
        ]

    # Save composed v2 run into folder #5 linked to parent MediaItem #1
    class FakeGcs:
        def __init__(self, bucket_name=None):
            pass

        def upload_file_to_gcs(self, local_path, blob_name, mime_type):
            return f"gs://test-bucket/{blob_name}"

    class FakeDb:
        def __init__(self):
            self.added = []

        async def execute(self, stmt, params=None):
            sql = str(stmt)
            if "FROM media_items" in sql:
                return SimpleNamespace(first=lambda: (1, None))
            if "FROM folders" in sql:
                return SimpleNamespace(scalar_one_or_none=lambda: 5)
            return SimpleNamespace(scalar_one_or_none=lambda: 1)

        def add(self, obj):
            obj.id = 888
            self.added.append(obj)

        async def commit(self):
            pass

        async def refresh(self, obj):
            pass

        async def rollback(self):
            pass

    monkeypatch.setattr(
        "src.custom.paper_volcano.paper_volcano_service.GcsService", FakeGcs
    )
    db = FakeDb()
    mid, uris, already, saved_folder = asyncio.run(
        svc.save_run_to_gallery(
            composed.run_id,
            workspace_id=1,
            user_id=2,
            user_email="sergio@google.com",
            db=db,
            folder_id=5,
            parent_media_item_id=1,
        )
    )
    assert mid == 888
    assert already is False
    assert saved_folder == 5
    assert len(uris) == 2
    saved_item = db.added[0]
    assert saved_item.folder_id == 5
    assert saved_item.source_media_items == [
        {"media_item_id": 1, "media_index": 0, "role": "input"}
    ]
    assert saved_item.raw_data["parent_media_item_id"] == 1


def test_transparent_layer_mask_edit_preserves_rgba_alpha(monkeypatch):
    """Verify solo transparent RGBA layer mask-edit sends 3-channel RGB matte to Vertex AI and restores true RGBA alpha on output."""
    monkeypatch.setenv("PAPER_VOLCANO_PROJECT_ID", "test-project-id")
    svc = PaperVolcanoService()

    # Build a transparent 32x32 RGBA layer with an opaque center subject
    base_im = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
    for x in range(8, 24):
        for y in range(8, 24):
            base_im.putpixel((x, y), (220, 80, 120, 255))
    b_buf = io.BytesIO()
    base_im.save(b_buf, format="PNG")

    # Loose mask extending beyond the opaque center
    mask_im = Image.new("L", (32, 32), 0)
    for x in range(4, 28):
        for y in range(4, 28):
            mask_im.putpixel((x, y), 255)
    m_buf = io.BytesIO()
    mask_im.save(m_buf, format="PNG")

    rgb_bytes, clipped_mask_bytes, alpha = _prepare_transparent_mask_edit_inputs(
        b_buf.getvalue(), m_buf.getvalue()
    )
    assert alpha is not None
    with Image.open(io.BytesIO(rgb_bytes)) as matte_im:
        assert matte_im.mode == "RGB"
        assert matte_im.getpixel((0, 0)) == (180, 180, 180)
    with Image.open(io.BytesIO(clipped_mask_bytes)) as cm:
        assert cm.getpixel((5, 5)) == 0  # Outside transparent cutout clipped cleanly
        assert cm.getpixel((16, 16)) == 255  # Inside opaque subject preserved

    # End-to-end _call_vertex_sync restores RGBA alpha onto the returned RGB image
    edited_rgb = _make_png_bytes((27, 54, 93), size=(32, 32), mode="RGB")

    class StubModels:
        def generate_content(self, model, contents, config):
            # Verify BASE_IMAGE sent to Vertex AI is 3-channel RGB (no 400 INVALID_ARGUMENT)
            parts = config.http_options.extra_body["contents"][0]["parts"]
            sent_base = base64.b64decode(parts[0]["inlineData"]["data"])
            with Image.open(io.BytesIO(sent_base)) as sb:
                assert sb.mode == "RGB"
            model_content = types.Content(
                role="model",
                parts=[types.Part.from_bytes(data=edited_rgb, mime_type="image/png")],
            )
            return SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        finish_reason=types.FinishReason.STOP,
                        content=model_content,
                        grounding_metadata=None,
                    )
                ],
                usage_metadata=None,
            )

    monkeypatch.setattr(
        "src.custom.paper_volcano.paper_volcano_service.get_custom_genai_client",
        lambda **kwargs: SimpleNamespace(models=StubModels()),
    )

    res = svc._call_vertex_sync(
        PaperVolcanoRequestDTO(
            mode="mask-edit",
            prompt="Change umbrella to deep navy",
            images=[
                InputImageDTO(
                    data_base64="data:image/png;base64," + base64.b64encode(b_buf.getvalue()).decode("ascii"),
                    role="base",
                ),
                InputImageDTO(
                    data_base64="data:image/png;base64," + base64.b64encode(m_buf.getvalue()).decode("ascii"),
                    role="mask",
                ),
            ],
        )
    )
    out_bytes = base64.b64decode(res.artifacts[0].data_url.split(",", 1)[1])
    with Image.open(io.BytesIO(out_bytes)) as out_im:
        assert out_im.mode == "RGBA"
        assert out_im.getpixel((0, 0))[3] == 0  # Transparent outside subject
        assert out_im.getpixel((16, 16)) == (27, 54, 93, 255)  # Edited navy inside subject!


@pytest.mark.asyncio
async def test_async_jobs_and_cross_worker_manifest_sharing(tmp_path):
    """Async jobs and run manifests persist atomically across sibling Gunicorn worker instances."""
    import asyncio
    import zipfile
    from fastapi import HTTPException
    from src.custom.paper_volcano.paper_volcano_dto import (
        GeneratedArtifactDTO,
        PaperVolcanoRequestDTO,
        PaperVolcanoResponseDTO,
    )
    from src.custom.paper_volcano.paper_volcano_service import PaperVolcanoService

    worker_a = PaperVolcanoService()
    worker_b = PaperVolcanoService()
    worker_a._run_root = str(tmp_path)
    worker_b._run_root = str(tmp_path)

    # 1. Cross-worker run manifest & ZIP download (created on worker_a, read on worker_b)
    run_dir = tmp_path / "run_xworker"
    run_dir.mkdir()
    img_path = run_dir / "layer_1.png"
    img_path.write_bytes(b"\x89PNG\r\n\x1a\nfake-layer")
    worker_a._store_run(
        run_id="run_xworker",
        mode="layers",
        prompt="Cross worker test",
        aspect_ratio="16:9",
        artifact_entries=[
            {
                "index": 0,
                "label": "Background Layer",
                "path": str(img_path),
                "filename": "layer_1.png",
                "mime_type": "image/png",
                "gcs_uri": None,
            }
        ],
    )
    zipped = worker_b.get_cached_zip("run_xworker")
    assert zipped is not None
    zip_bytes, _ = zipped
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        assert zf.namelist() == ["01_background_layer.png"]

    # 2. Async job submission on worker_a polled from worker_b + owner check
    async def fake_generate(req):
        await asyncio.sleep(0.02)
        return PaperVolcanoResponseDTO(
            run_id="run_xworker",
            mode="layers",
            model="nano-banana-3",
            location="global",
            project_id="test-project-id",
            latency_ms=20,
            artifacts=[
                GeneratedArtifactDTO(
                    index=0,
                    label="Background Layer",
                    mime_type="image/png",
                    filename="layer_1.png",
                    data_url="data:image/png;base64,iVBORw0KGgo=",
                    width=16,
                    height=16,
                    size_bytes=8,
                )
            ],
            thoughts=[],
            thought_images=[],
            grounding_sources=[],
            search_queries=[],
            api_config_summary={},
        )

    worker_a.generate = fake_generate  # type: ignore[method-assign]
    submitted = worker_a.start_job(
        PaperVolcanoRequestDTO(mode="layers", prompt="Split test"),
        owner_id="user-42",
    )
    assert submitted.status == "running"

    # Cross-user poll must be rejected with 404
    with pytest.raises(HTTPException) as exc_info:
        worker_b.get_job(submitted.job_id, owner_id="user-99")
    assert exc_info.value.status_code == 404

    # Wait for background task to complete and verify read from sibling worker_b
    for _ in range(50):
        polled = worker_b.get_job(submitted.job_id, owner_id="user-42")
        if polled.status != "running":
            break
        await asyncio.sleep(0.01)

    assert polled.status == "completed"
    assert polled.result is not None
    assert polled.result.run_id == "run_xworker"
