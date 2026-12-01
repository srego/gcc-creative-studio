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
"""Vertex AI Paper Volcano EAP service supporting all 10 interactive modes."""

from collections import OrderedDict
import asyncio
import base64
import io
import json
import logging
import os
import re
import threading
import time
import uuid
import zipfile
from typing import Any

from fastapi import HTTPException, status
from google.genai import types
from PIL import Image
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.common.base_dto import AspectRatioEnum, MimeTypeEnum
from src.common.schema.media_item_model import JobStatusEnum, MediaItem
from src.common.storage_service import GcsService
from src.config.config_service import config_service
from src.custom import get_custom_genai_client, get_custom_model_labels
from src.custom.paper_volcano.paper_volcano_dto import (
    GeneratedArtifactDTO,
    GroundingSourceDTO,
    InputImageDTO,
    PaperVolcanoJobStatusDTO,
    PaperVolcanoRequestDTO,
    PaperVolcanoResponseDTO,
)

logger = logging.getLogger(__name__)

PAPER_VOLCANO_LOCATION = "global"
MAX_RUN_CACHE = 40
MAX_SESSION_CACHE = 64
MAX_TURNS_PER_SESSION = 16
MAX_INLINE_IMAGE_BYTES = 25 * 1024 * 1024  # 25 MB upload limit per image

VALID_ASPECT_RATIOS = {
    "1:1",
    "3:2",
    "2:3",
    "3:4",
    "4:3",
    "1:4",
    "4:1",
    "4:5",
    "5:4",
    "1:8",
    "8:1",
    "9:16",
    "16:9",
    "21:9",
}
VALID_NAMED_SIZES = {"1K", "2K", "4K", "8K"}
EXACT_SIZE_RE = re.compile(r"^(\d{3,4})x(\d{3,4})$", re.IGNORECASE)
HEX_COLOR_RE = re.compile(r"^#?[0-9A-Fa-f]{6}$")
ALL_MODES = [
    "layers",
    "transparency",
    "resolution",
    "spatial",
    "color-font",
    "segmentation",
    "mask-edit",
    "multiturn",
    "url-context",
    "gcs-output",
]


def _deep_merge(base: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    """Recursively merges `updates` into `base` without mutating inputs."""
    merged = dict(base)
    for k, v in updates.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        else:
            merged[k] = v
    return merged


def _normalize_mime(mime_type: str | None) -> str:
    cleaned = (mime_type or "image/png").strip().lower()
    if cleaned == "image/jpg":
        return "image/jpeg"
    if cleaned in ("image/png", "image/jpeg", "image/webp", "image/gif"):
        return cleaned
    return "image/png"


def _decode_base64_image(raw_data: str, fallback_mime: str = "image/png") -> tuple[bytes, str]:
    """Decodes either a data URL (`data:image/png;base64,...`) or raw base64 string."""
    mime = _normalize_mime(fallback_mime)
    payload = raw_data.strip()
    if payload.startswith("data:"):
        header, _, b64_part = payload.partition(",")
        mime_match = re.match(r"data:([^;]+);base64", header, re.IGNORECASE)
        if mime_match:
            mime = _normalize_mime(mime_match.group(1))
        payload = b64_part
    try:
        decoded = base64.b64decode(payload, validate=False)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid base64 image payload: {exc}",
        ) from exc
    if not decoded:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Decoded image payload is empty.",
        )
    if len(decoded) > MAX_INLINE_IMAGE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Input image exceeds 25 MB limit.",
        )
    return decoded, mime


def _inspect_image_dimensions(img_bytes: bytes) -> tuple[int | None, int | None]:
    try:
        with Image.open(io.BytesIO(img_bytes)) as img:
            return int(img.width), int(img.height)
    except Exception:
        return None, None


def _to_data_url(img_bytes: bytes, mime_type: str) -> str:
    b64 = base64.b64encode(img_bytes).decode("ascii")
    return f"data:{_normalize_mime(mime_type)};base64,{b64}"


def _extract_binary_mask_from_rgba(img_bytes: bytes) -> str | None:
    """Computes a crisp binary mask PNG (white=subject, black=bg) from RGBA alpha."""
    try:
        with Image.open(io.BytesIO(img_bytes)) as img:
            if "A" not in img.getbands():
                return None
            alpha = img.convert("RGBA").getchannel("A")
            # Check that alpha actually carries transparency before returning a mask.
            extrema = alpha.getextrema()
            if not extrema or (extrema[0] == 255 and extrema[1] == 255):
                return None
            binary = alpha.point(lambda a: 255 if a > 24 else 0, mode="L")
            buf = io.BytesIO()
            binary.save(buf, format="PNG")
            return _to_data_url(buf.getvalue(), "image/png")
    except Exception as exc:
        logger.debug("Binary mask extraction skipped: %s", exc)
        return None


def _compute_unmasked_pixel_drift(
    base_bytes: bytes,
    mask_bytes: bytes,
    output_bytes: bytes,
) -> float | None:
    """Empirically measures mean absolute RGB drift (0..255) outside the white mask."""
    try:
        with (
            Image.open(io.BytesIO(base_bytes)) as base_im,
            Image.open(io.BytesIO(mask_bytes)) as mask_im,
            Image.open(io.BytesIO(output_bytes)) as out_im,
        ):
            base_rgb = base_im.convert("RGB")
            out_rgb = out_im.convert("RGB")
            if out_rgb.size != base_rgb.size:
                out_rgb = out_rgb.resize(base_rgb.size, Image.Resampling.BILINEAR)
            mask_l = mask_im.convert("L")
            if mask_l.size != base_rgb.size:
                mask_l = mask_l.resize(base_rgb.size, Image.Resampling.NEAREST)

            # Downsample very large images for fast sub-second drift measurement
            max_dim = 512
            if max(base_rgb.size) > max_dim:
                scale = max_dim / max(base_rgb.size)
                target = (
                    max(1, int(base_rgb.width * scale)),
                    max(1, int(base_rgb.height * scale)),
                )
                base_rgb = base_rgb.resize(target, Image.Resampling.BILINEAR)
                out_rgb = out_rgb.resize(target, Image.Resampling.BILINEAR)
                mask_l = mask_l.resize(target, Image.Resampling.NEAREST)

            base_px = base_rgb.tobytes()
            out_px = out_rgb.tobytes()
            mask_px = mask_l.tobytes()

            total_diff = 0
            unmasked_channels = 0
            for idx, m_val in enumerate(mask_px):
                if m_val < 128:  # Outside the white edit mask
                    offset = idx * 3
                    total_diff += (
                        abs(base_px[offset] - out_px[offset])
                        + abs(base_px[offset + 1] - out_px[offset + 1])
                        + abs(base_px[offset + 2] - out_px[offset + 2])
                    )
                    unmasked_channels += 3

            if unmasked_channels == 0:
                return None
            return round(total_diff / unmasked_channels, 2)
    except Exception as exc:
        logger.debug("Unmasked pixel drift computation skipped: %s", exc)
        return None


def _normalize_aspect_ratio_enum(raw_ratio: str | None) -> str:
    if raw_ratio:
        for member in AspectRatioEnum:
            if member.value == raw_ratio:
                return member.value
    return AspectRatioEnum.RATIO_1_1.value


def _prepare_transparent_mask_edit_inputs(
    base_bytes: bytes, mask_bytes: bytes
) -> tuple[bytes, bytes, Image.Image | None]:
    """Converts transparent RGBA base images to neutral-matted 3-channel RGB for Vertex AI
    `BASE_IMAGE`+`MASK` editing and returns the original alpha channel to restore on output."""
    try:
        with Image.open(io.BytesIO(base_bytes)) as raw_base:
            if "A" not in raw_base.getbands():
                return base_bytes, mask_bytes, None
            rgba = raw_base.convert("RGBA")
            alpha = rgba.getchannel("A")
            lo, _hi = alpha.getextrema()
            if lo >= 255:
                # Fully opaque RGBA — convert cleanly to 3-channel RGB so Vertex AI accepts it
                rgb_buf = io.BytesIO()
                rgba.convert("RGB").save(rgb_buf, format="PNG")
                return rgb_buf.getvalue(), mask_bytes, None

            # Real transparency detected (e.g. an isolated foreground layer/cutout).
            # Matte onto neutral gray RGB so Vertex AI preserves crisp edges with zero dark/white halo.
            matte = Image.new("RGBA", rgba.size, (180, 180, 180, 255))
            flat_rgb = Image.alpha_composite(matte, rgba).convert("RGB")
            rgb_buf = io.BytesIO()
            flat_rgb.save(rgb_buf, format="PNG")

            # Intersect painted mask with the layer's opaque silhouette when overlapping so edits
            # stay cleanly inside the layer's anti-aliased boundary without gray matte bleed.
            effective_mask_bytes = mask_bytes
            try:
                with Image.open(io.BytesIO(mask_bytes)) as raw_mask:
                    mask_l = raw_mask.convert("L")
                    if mask_l.size != rgba.size:
                        mask_l = mask_l.resize(rgba.size, Image.Resampling.NEAREST)
                    a_data = alpha.tobytes()
                    m_data = mask_l.tobytes()
                    clipped = bytes(
                        255 if (m > 127 and a > 16) else 0
                        for m, a in zip(m_data, a_data)
                    )
                    if any(clipped):
                        clipped_im = Image.frombytes("L", rgba.size, clipped)
                        m_buf = io.BytesIO()
                        clipped_im.save(m_buf, format="PNG")
                        effective_mask_bytes = m_buf.getvalue()
            except Exception:
                pass

            return rgb_buf.getvalue(), effective_mask_bytes, alpha.copy()
    except Exception:
        return base_bytes, mask_bytes, None


def _read_dotenv_fallback(key: str) -> str:
    """Reads `key` from `os.environ`, falling back to `backend/.env` for local dev."""
    env_val = os.environ.get(key, "").strip()
    if env_val:
        return env_val
    backend_root = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "..", "..")
    )
    dotenv_path = os.path.join(backend_root, ".env")
    if not os.path.isfile(dotenv_path):
        return ""
    try:
        with open(dotenv_path, encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                if k.strip() == key:
                    return v.strip().strip('"').strip("'")
    except OSError:
        return ""
    return ""


_SAFE_CACHE_ID_RE = re.compile(r"^[a-zA-Z0-9_\-]{3,80}$")
_JOB_TTL_SECONDS = 1800  # 30 minutes


def _atomic_write_json(path: str, payload: dict[str, Any] | list[Any]) -> None:
    """Atomically writes JSON to disk so sibling Gunicorn workers never read partial files."""
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    tmp_path = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f)
    os.replace(tmp_path, path)


class PaperVolcanoService:
    """Orchestrates live Vertex AI `paper-volcano` requests, runs, sessions, and Gallery saves."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._runs: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._sessions: OrderedDict[str, list[types.Content]] = OrderedDict()
        self._run_root = "/tmp/paper_volcano_runs"
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        os.makedirs(self._run_root, exist_ok=True)

    @property
    def model_id(self) -> str:
        return (
            _read_dotenv_fallback("NANO_BANANA_3_MODEL_ID")
            or _read_dotenv_fallback("PAPER_VOLCANO_MODEL_ID")
            or "paper-volcano"
        )

    @property
    def project_id(self) -> str:
        return (
            _read_dotenv_fallback("NANO_BANANA_3_PROJECT_ID")
            or _read_dotenv_fallback("PAPER_VOLCANO_PROJECT_ID")
            or getattr(config_service, "PROJECT_ID", "").strip()
            or os.environ.get("PROJECT_ID", "").strip()
            or os.environ.get("GOOGLE_CLOUD_PROJECT", "").strip()
        )

    @property
    def gcs_bucket(self) -> str:
        return (
            _read_dotenv_fallback("NANO_BANANA_3_GCS_BUCKET")
            or _read_dotenv_fallback("PAPER_VOLCANO_GCS_BUCKET")
            or getattr(config_service, "GENMEDIA_BUCKET", "").strip()
            or os.environ.get("GENMEDIA_BUCKET", "").strip()
        )

    def _allowed_gcs_buckets(self) -> set[str]:
        buckets = {"cloud-samples-data"}
        if self.gcs_bucket:
            buckets.add(self.gcs_bucket)
        cfg_bucket = getattr(config_service, "GENMEDIA_BUCKET", "").strip()
        if cfg_bucket:
            buckets.add(cfg_bucket)
        return buckets

    def _validate_gcs_uri(self, gcs_uri: str) -> str:
        cleaned = gcs_uri.strip()
        if not cleaned.startswith("gs://"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cloud Storage URI must start with 'gs://'.",
            )
        without_scheme = cleaned[5:]
        bucket, _, obj = without_scheme.partition("/")
        if not bucket or not obj or ".." in obj:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid Cloud Storage URI path.",
            )
        allowed = self._allowed_gcs_buckets()
        if allowed and bucket not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Bucket '{bucket}' is not in the configured Creative Studio bucket allowlist.",
            )
        return cleaned

    def _load_input_image_bytes(
        self, img_dto: InputImageDTO
    ) -> tuple[bytes, str]:
        if img_dto.data_base64:
            return _decode_base64_image(img_dto.data_base64, img_dto.mime_type)
        if img_dto.gcs_uri:
            validated_uri = self._validate_gcs_uri(img_dto.gcs_uri)
            gcs = GcsService(bucket_name=self.gcs_bucket or None)
            raw = gcs.download_bytes_from_gcs(validated_uri)
            if not raw:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Could not read image from {validated_uri}.",
                )
            mime = _normalize_mime(img_dto.mime_type)
            if validated_uri.lower().endswith((".jpg", ".jpeg")):
                mime = "image/jpeg"
            elif validated_uri.lower().endswith(".webp"):
                mime = "image/webp"
            elif validated_uri.lower().endswith(".png"):
                mime = "image/png"
            return raw, mime
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Each input image must specify either 'data_base64' or 'gcs_uri'.",
        )

    def _validate_image_size(
        self, image_size: str | None
    ) -> tuple[str | None, bool]:
        """Validates named (`1K`..`8K`) or exact pixel (`512..2048` x `512..2048`) size.

        Returns `(normalized_size, is_exact_pixels)`.
        """
        if not image_size:
            return None, False
        cleaned = image_size.strip()
        upper = cleaned.upper()
        if upper in VALID_NAMED_SIZES:
            return upper, False
        match = EXACT_SIZE_RE.match(cleaned)
        if match:
            w, h = int(match.group(1)), int(match.group(2))
            if not (512 <= w <= 2048 and 512 <= h <= 2048):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Exact pixel dimensions must be between 512x512 and 2048x2048.",
                )
            return f"{w}x{h}", True
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported image_size '{image_size}'. Use 1K, 2K, 4K, 8K, or WxH (512..2048).",
        )

    def _validate_aspect_ratio(self, aspect_ratio: str | None) -> str | None:
        if not aspect_ratio:
            return None
        cleaned = aspect_ratio.strip()
        if cleaned not in VALID_ASPECT_RATIOS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported aspect_ratio '{aspect_ratio}'. Valid ratios: {sorted(VALID_ASPECT_RATIOS)}",
            )
        return cleaned

    def _build_prompt(self, req: PaperVolcanoRequestDTO) -> str:
        prompt = (req.prompt or "").strip()

        if req.mode == "layers":
            if not prompt:
                if req.layer_names:
                    joined = ", ".join(req.layer_names)
                    prompt = (
                        f"Decompose the layers in this image into separate clean visual layers "
                        f"({joined}). Display only each individual layer."
                    )
                else:
                    prompt = (
                        "Decompose the layers in this image into separate clean visual layers. "
                        "Display only each individual layer."
                    )
            elif req.layer_names and "decompose" not in prompt.lower():
                joined = ", ".join(req.layer_names)
                prompt = (
                    f"{prompt}\n\nDecompose into these separate individual transparent layers "
                    f"({joined}). Display only each individual layer."
                )

        if req.target_hex:
            raw_hex = req.target_hex.strip()
            if not HEX_COLOR_RE.match(raw_hex):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid hex color '{raw_hex}'. Expected format #RRGGBB.",
                )
            norm_hex = raw_hex if raw_hex.startswith("#") else f"#{raw_hex}"
            norm_hex = norm_hex.upper()
            if norm_hex.lower() not in prompt.lower():
                prompt = (
                    f"{prompt} Use exact brand hex color {norm_hex}. "
                    "Preserve lighting, texture, shadows, and all other elements completely unchanged."
                ).strip()

        if req.mode == "segmentation":
            if not prompt:
                if req.object_names:
                    joined = ", ".join(req.object_names)
                    prompt = (
                        f"Segment each requested object ({joined}) at its exact pixel position "
                        "and generate clean transparent RGBA cutouts for each object individually."
                    )
                else:
                    prompt = (
                        "Segment the primary distinct objects in this photo at their exact pixel "
                        "positions and generate a clean transparent cutout for each object."
                    )

        if req.source_url:
            url = req.source_url.strip()
            if not (url.startswith("http://") or url.startswith("https://")):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="source_url must start with http:// or https://.",
                )
            if url not in prompt:
                prompt = (
                    f"Reference brand webpage: {url}\n\n"
                    f"Match the visual style, color palette, typography feel, and key facts from {url}.\n"
                    f"{prompt}"
                ).strip()

        return prompt

    def _build_gcs_prefix(
        self, run_id: str, subfolder: str | None = None
    ) -> str:
        bucket = self.gcs_bucket
        if not bucket:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="GENMEDIA_BUCKET is not configured for direct Cloud Storage output.",
            )
        safe_sub = ""
        if subfolder:
            cleaned = re.sub(r"[^a-zA-Z0-9_\-/]", "", subfolder).strip("/")
            if cleaned and ".." not in cleaned:
                safe_sub = f"{cleaned}/"
        return f"gs://{bucket}/paper_volcano_outputs/{safe_sub}{run_id}/"

    def _manifest_path(self, run_id: str) -> str | None:
        if not run_id or not _SAFE_CACHE_ID_RE.match(run_id):
            return None
        return os.path.join(self._run_root, run_id, "manifest.json")

    def _session_path(self, session_id: str) -> str | None:
        if not session_id or not _SAFE_CACHE_ID_RE.match(session_id):
            return None
        return os.path.join(self._run_root, "_sessions", f"{session_id}.json")

    def _job_path(self, job_id: str) -> str | None:
        if not job_id or not _SAFE_CACHE_ID_RE.match(job_id):
            return None
        return os.path.join(self._run_root, "_jobs", f"{job_id}.json")

    def _persist_run_manifest_locked(self, rec: dict[str, Any]) -> None:
        run_id = str(rec.get("run_id") or "")
        path = self._manifest_path(run_id)
        if not path:
            return
        raw_saved = rec.get("saved_gallery_map") or {}
        serialized_saved: dict[str, Any] = {}
        for k, v in raw_saved.items():
            key_str = (
                ",".join(str(i) for i in k)
                if isinstance(k, (tuple, list))
                else str(k)
            )
            serialized_saved[key_str] = v
        payload = {
            "run_id": run_id,
            "mode": rec.get("mode"),
            "prompt": rec.get("prompt"),
            "aspect_ratio": rec.get("aspect_ratio"),
            "artifact_files": rec.get("artifact_files", []),
            "created_at": rec.get("created_at", time.time()),
            "saved_gallery_map": serialized_saved,
        }
        try:
            _atomic_write_json(path, payload)
            rec["_manifest_mtime"] = os.path.getmtime(path)
        except OSError as exc:
            logger.warning("Failed to persist manifest for run %s: %s", run_id, exc)

    def _get_run_locked(self, run_id: str) -> dict[str, Any] | None:
        """Returns run metadata from RAM or shared disk (synced across Gunicorn workers)."""
        cached = self._runs.get(run_id)
        path = self._manifest_path(run_id)
        if path and os.path.isfile(path):
            try:
                disk_mtime = os.path.getmtime(path)
                if cached is None or disk_mtime > cached.get("_manifest_mtime", 0.0):
                    with open(path, encoding="utf-8") as f:
                        data = json.load(f)
                    raw_saved = data.get("saved_gallery_map") or {}
                    restored_saved: dict[tuple[int, ...], Any] = {}
                    for k_str, v in raw_saved.items():
                        parts = [p for p in str(k_str).split(",") if p != ""]
                        try:
                            restored_saved[tuple(int(p) for p in parts)] = v
                        except ValueError:
                            continue
                    data["saved_gallery_map"] = restored_saved
                    data["_manifest_mtime"] = disk_mtime
                    self._runs[run_id] = data
                    self._runs.move_to_end(run_id)
                    return data
            except (OSError, ValueError) as exc:
                logger.warning("Failed to read manifest for run %s: %s", run_id, exc)
        return cached

    def _load_session_locked(self, session_id: str) -> list[types.Content]:
        path = self._session_path(session_id)
        if path and os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, list):
                    history = [types.Content.model_validate(item) for item in raw]
                    self._sessions[session_id] = history
                    return list(history)
            except Exception as exc:
                logger.warning("Failed to load session %s from disk: %s", session_id, exc)
        return list(self._sessions.get(session_id, []))

    def _save_session_locked(
        self, session_id: str, history: list[types.Content]
    ) -> None:
        self._sessions[session_id] = history
        self._sessions.move_to_end(session_id)
        path = self._session_path(session_id)
        if path:
            try:
                serialized = [c.model_dump(mode="json") for c in history]
                _atomic_write_json(path, serialized)
            except Exception as exc:
                logger.warning("Failed to persist session %s: %s", session_id, exc)
        while len(self._sessions) > MAX_SESSION_CACHE:
            old_sid, _ = self._sessions.popitem(last=False)
            old_path = self._session_path(old_sid)
            if old_path and os.path.isfile(old_path):
                try:
                    os.remove(old_path)
                except OSError:
                    pass

    def _prune_old_jobs(self) -> None:
        jobs_dir = os.path.join(self._run_root, "_jobs")
        if not os.path.isdir(jobs_dir):
            return
        cutoff = time.time() - _JOB_TTL_SECONDS
        try:
            for fname in os.listdir(jobs_dir):
                fpath = os.path.join(jobs_dir, fname)
                if os.path.isfile(fpath) and os.path.getmtime(fpath) < cutoff:
                    try:
                        os.remove(fpath)
                    except OSError:
                        pass
        except OSError:
            pass

    def start_job(
        self, req: PaperVolcanoRequestDTO, owner_id: str
    ) -> PaperVolcanoJobStatusDTO:
        """Queues a generation run asynchronously to avoid 60s reverse-proxy timeouts."""
        self._prune_old_jobs()
        job_id = uuid.uuid4().hex[:16]
        job_path = self._job_path(job_id)
        assert job_path is not None
        _atomic_write_json(
            job_path,
            {
                "job_id": job_id,
                "owner_id": owner_id,
                "status": "running",
                "created_at": time.time(),
            },
        )
        task = asyncio.create_task(self._execute_job(job_id, owner_id, req))
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return PaperVolcanoJobStatusDTO(job_id=job_id, status="running")

    async def _execute_job(
        self, job_id: str, owner_id: str, req: PaperVolcanoRequestDTO
    ) -> None:
        job_path = self._job_path(job_id)
        if not job_path:
            return
        try:
            result = await self.generate(req)
            _atomic_write_json(
                job_path,
                {
                    "job_id": job_id,
                    "owner_id": owner_id,
                    "status": "completed",
                    "result": result.model_dump(mode="json"),
                    "finished_at": time.time(),
                },
            )
        except HTTPException as exc:
            _atomic_write_json(
                job_path,
                {
                    "job_id": job_id,
                    "owner_id": owner_id,
                    "status": "failed",
                    "status_code": exc.status_code,
                    "error": str(exc.detail),
                    "finished_at": time.time(),
                },
            )
        except Exception as exc:
            logger.error("Async Paper Volcano job %s failed: %s", job_id, exc, exc_info=True)
            _atomic_write_json(
                job_path,
                {
                    "job_id": job_id,
                    "owner_id": owner_id,
                    "status": "failed",
                    "status_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                    "error": str(exc),
                    "finished_at": time.time(),
                },
            )

    def get_job(self, job_id: str, owner_id: str) -> PaperVolcanoJobStatusDTO:
        """Returns the current job state for the owning authenticated user."""
        job_path = self._job_path(job_id)
        if not job_path or not os.path.isfile(job_path):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Job '{job_id}' was not found or expired.",
            )
        try:
            with open(job_path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Could not read job '{job_id}': {exc}",
            ) from exc
        if str(data.get("owner_id", "")) != str(owner_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Job '{job_id}' was not found or expired.",
            )
        result_dto = (
            PaperVolcanoResponseDTO.model_validate(data["result"])
            if data.get("result") is not None
            else None
        )
        return PaperVolcanoJobStatusDTO(
            job_id=job_id,
            status=data["status"],
            result=result_dto,
            error=data.get("error"),
            status_code=data.get("status_code"),
        )

    def reset_session(self, session_id: str) -> bool:
        with self._lock:
            existed = self._sessions.pop(session_id, None) is not None
            path = self._session_path(session_id)
            if path and os.path.isfile(path):
                try:
                    os.remove(path)
                    existed = True
                except OSError:
                    pass
            return existed

    def get_cached_artifact(
        self, run_id: str, index: int
    ) -> tuple[bytes, str, str] | None:
        with self._lock:
            run = self._get_run_locked(run_id)
        if not run:
            return None
        artifacts = run.get("artifact_files", [])
        if index < 0 or index >= len(artifacts):
            return None
        entry = artifacts[index]
        path = entry.get("path")
        if not path or not os.path.exists(path):
            return None
        with open(path, "rb") as f:
            data = f.read()
        return data, entry.get("mime_type", "image/png"), entry.get("filename", f"nano_banana_3_{index}.png")

    def get_cached_zip(self, run_id: str) -> tuple[bytes, str] | None:
        """Bundles all generated artifacts for a run into an in-memory ZIP archive."""
        with self._lock:
            run = self._get_run_locked(run_id)
        if not run:
            return None
        artifacts = run.get("artifact_files", [])
        if not artifacts:
            return None

        buf = io.BytesIO()
        added = 0
        with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for idx, entry in enumerate(artifacts):
                path = entry.get("path")
                if not path or not os.path.exists(path):
                    continue
                label = str(entry.get("label") or f"layer_{idx + 1}")
                safe_label = re.sub(r"[^a-zA-Z0-9_\-]+", "_", label.strip().lower()).strip("_") or f"asset_{idx + 1}"
                ext = os.path.splitext(entry.get("filename", ".png"))[1] or ".png"
                arcname = f"{idx + 1:02d}_{safe_label}{ext}"
                zf.write(path, arcname=arcname)
                added += 1

        if added == 0:
            return None
        mode = str(run.get("mode") or "assets").replace("-", "_")
        return buf.getvalue(), f"nano_banana_3_{mode}_{run_id}.zip"

    def _store_run(
        self,
        run_id: str,
        mode: str,
        prompt: str,
        aspect_ratio: str | None,
        artifact_entries: list[dict[str, Any]],
    ) -> None:
        with self._lock:
            rec = {
                "run_id": run_id,
                "mode": mode,
                "prompt": prompt,
                "aspect_ratio": aspect_ratio,
                "artifact_files": artifact_entries,
                "created_at": time.time(),
            }
            self._runs[run_id] = rec
            self._persist_run_manifest_locked(rec)
            self._runs.move_to_end(run_id)
            while len(self._runs) > MAX_RUN_CACHE:
                old_id, _ = self._runs.popitem(last=False)
                old_dir = os.path.join(self._run_root, old_id)
                if os.path.isdir(old_dir):
                    try:
                        for fname in os.listdir(old_dir):
                            os.remove(os.path.join(old_dir, fname))
                        os.rmdir(old_dir)
                    except OSError:
                        pass

    def _build_request_bundle(
        self, req: PaperVolcanoRequestDTO, run_id: str
    ) -> dict[str, Any]:
        """Builds exact Vertex AI `contents`, `config`, and telemetry summary for any mode."""
        prompt = self._build_prompt(req)
        norm_size, is_exact_size = self._validate_image_size(req.image_size)
        norm_ratio = None if is_exact_size else self._validate_aspect_ratio(req.aspect_ratio)

        is_upscale = req.mode == "resolution" and req.task == "UPSCALE"
        if not is_upscale and not prompt:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Prompt is required for this mode.",
            )

        if req.mode in ("layers", "spatial", "segmentation") and not req.images:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Mode '{req.mode}' requires at least one input image.",
            )
        if is_upscale and not req.images:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Clean Upscale mode requires a source image.",
            )

        # Decode / load all input images once
        loaded_images: list[dict[str, Any]] = []
        for img_dto in req.images:
            raw_bytes, mime = self._load_input_image_bytes(img_dto)
            loaded_images.append(
                {
                    "bytes": raw_bytes,
                    "mime": mime,
                    "role": img_dto.role,
                    "label": img_dto.label,
                }
            )

        extra_body: dict[str, Any] = {}
        image_cfg_kwargs: dict[str, Any] = {
            "output_mime_type": "image/png",
        }
        if norm_ratio:
            image_cfg_kwargs["aspect_ratio"] = norm_ratio
        if norm_size and not is_exact_size:
            image_cfg_kwargs["image_size"] = norm_size
        elif norm_size and is_exact_size:
            # Exact WxH pixel sizing passed in imageConfig.imageSize via extra_body for broad SDK compatibility
            extra_body = _deep_merge(
                extra_body,
                {"generationConfig": {"imageConfig": {"imageSize": norm_size}}},
            )

        if req.prominent_people and hasattr(types, "ProminentPeople"):
            try:
                image_cfg_kwargs["prominent_people"] = getattr(
                    types.ProminentPeople, req.prominent_people
                )
            except AttributeError:
                pass

        # Mode-specific background / task flags
        effective_bg = req.background
        if req.mode in ("transparency", "segmentation") and not effective_bg:
            effective_bg = "TRANSPARENT"
        if effective_bg and effective_bg != "AUTO":
            extra_body = _deep_merge(
                extra_body,
                {
                    "generationConfig": {
                        "imageConfig": {"background": effective_bg}
                    }
                },
            )

        if is_upscale:
            extra_body = _deep_merge(
                extra_body,
                {"generationConfig": {"imageConfig": {"task": "UPSCALE"}}},
            )

        # Modalities & ThinkingConfig
        response_modalities = ["IMAGE"] if is_upscale else ["TEXT", "IMAGE"]
        thinking_cfg = None
        if not is_upscale:
            level_enum = getattr(
                types.ThinkingLevel, req.thinking_level, types.ThinkingLevel.HIGH
            )
            thinking_cfg = types.ThinkingConfig(
                include_thoughts=req.include_thoughts,
                thinking_level=level_enum,
            )

        # Direct GCS output for Mode 10 (`gcs-output`) or 8K upscales when bucket configured
        gcs_prefix: str | None = None
        gen_output_cfg = None
        if req.mode == "gcs-output" or (norm_size == "8K" and self.gcs_bucket):
            gcs_prefix = self._build_gcs_prefix(run_id, req.output_gcs_subfolder)
            if hasattr(types, "GenerationOutputConfig"):
                gen_output_cfg = types.GenerationOutputConfig(
                    output_uri_prefix=gcs_prefix
                )
            else:
                extra_body = _deep_merge(
                    extra_body,
                    {"generationOutputConfig": {"outputUriPrefix": gcs_prefix}},
                )

        # Web / Image Search Grounding (Mode 9 or explicit toggle)
        tools: list[types.Tool] | None = None
        want_web = req.enable_web_search or (
            req.mode == "url-context" and not req.enable_image_search
        )
        want_img = req.enable_image_search
        if want_web or want_img:
            search_types_kwargs: dict[str, Any] = {}
            if want_web:
                search_types_kwargs["web_search"] = types.WebSearch()
            if want_img:
                search_types_kwargs["image_search"] = types.ImageSearch()
            tools = [
                types.Tool(
                    google_search=types.GoogleSearch(
                        search_types=types.SearchTypes(**search_types_kwargs)
                    )
                )
            ]

        # Build contents (Binary Mask mode uses explicit imageMetadata.referenceType via extra_body)
        base_img_bytes: bytes | None = None
        mask_img_bytes: bytes | None = None
        restore_alpha: Image.Image | None = None
        contents: Any

        if req.mode == "mask-edit":
            base_entry = next(
                (i for i in loaded_images if i["role"] == "base"),
                loaded_images[0] if loaded_images else None,
            )
            mask_entry = next(
                (i for i in loaded_images if i["role"] == "mask"),
                loaded_images[1] if len(loaded_images) > 1 else None,
            )
            if not base_entry or not mask_entry:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Binary Mask Editing requires both a base image (role='base') and a binary mask (role='mask').",
                )
            base_img_bytes, mask_img_bytes, restore_alpha = (
                _prepare_transparent_mask_edit_inputs(
                    base_entry["bytes"], mask_entry["bytes"]
                )
            )
            base_mime = "image/png" if restore_alpha is not None else base_entry["mime"]

            rest_parts: list[dict[str, Any]] = [
                {
                    "inlineData": {
                        "mimeType": base_mime,
                        "data": base64.b64encode(base_img_bytes).decode("ascii"),
                    },
                    "imageMetadata": {"referenceType": "BASE_IMAGE"},
                },
                {
                    "inlineData": {
                        "mimeType": "image/png",
                        "data": base64.b64encode(mask_img_bytes).decode("ascii"),
                    },
                    "imageMetadata": {"referenceType": "MASK"},
                },
            ]
            for img in loaded_images:
                if img is base_entry or img is mask_entry:
                    continue
                rest_parts.append(
                    {
                        "inlineData": {
                            "mimeType": img["mime"],
                            "data": base64.b64encode(img["bytes"]).decode("ascii"),
                        }
                    }
                )
            rest_parts.append({"text": prompt})
            extra_body = _deep_merge(
                extra_body,
                {"contents": [{"role": "user", "parts": rest_parts}]},
            )
            contents = prompt
        else:
            parts: list[types.Part] = []
            for img in loaded_images:
                parts.append(
                    types.Part.from_bytes(
                        data=img["bytes"], mime_type=img["mime"]
                    )
                )
            if prompt:
                parts.append(types.Part.from_text(text=prompt))
            user_content = types.Content(role="user", parts=parts)
            contents = [user_content]

        config_kwargs: dict[str, Any] = {
            "response_modalities": response_modalities,
            "image_config": types.ImageConfig(**image_cfg_kwargs),
            "labels": get_custom_model_labels("paper-volcano"),
        }
        if thinking_cfg is not None:
            config_kwargs["thinking_config"] = thinking_cfg
        if gen_output_cfg is not None:
            config_kwargs["generation_output_config"] = gen_output_cfg
        if tools:
            config_kwargs["tools"] = tools
        if extra_body:
            config_kwargs["http_options"] = types.HttpOptions(
                extra_body=extra_body
            )

        config = types.GenerateContentConfig(**config_kwargs)

        api_config_summary: dict[str, Any] = {
            "model": "Nano Banana 3 (Early Access)",
            "location": PAPER_VOLCANO_LOCATION,
            "projectId": self.project_id,
            "responseModalities": response_modalities,
            "imageConfig": {
                k: v
                for k, v in {
                    "aspectRatio": norm_ratio,
                    "imageSize": norm_size,
                    "background": effective_bg,
                    "task": "UPSCALE" if is_upscale else None,
                    "outputMimeType": "image/png",
                }.items()
                if v is not None
            },
            "thinkingLevel": None if is_upscale else req.thinking_level,
            "tools": [
                t
                for t, enabled in (
                    ("google_search.web_search", want_web),
                    ("google_search.image_search", want_img),
                )
                if enabled
            ],
            "outputUriPrefix": gcs_prefix,
            "referenceTypes": (
                ["BASE_IMAGE", "MASK"]
                + (["REFERENCE"] * max(0, len(loaded_images) - 2))
                if req.mode == "mask-edit"
                else [i["role"] for i in loaded_images]
            ),
        }

        return {
            "contents": contents,
            "config": config,
            "prompt": prompt,
            "norm_ratio": norm_ratio,
            "gcs_prefix": gcs_prefix,
            "base_img_bytes": base_img_bytes,
            "mask_img_bytes": mask_img_bytes,
            "restore_alpha": restore_alpha,
            "api_config_summary": api_config_summary,
        }

    def _extract_grounding(
        self, candidate: Any
    ) -> tuple[list[GroundingSourceDTO], list[str]]:
        sources: list[GroundingSourceDTO] = []
        queries: list[str] = []
        gm = getattr(candidate, "grounding_metadata", None)
        if not gm:
            return sources, queries

        web_q = getattr(gm, "web_search_queries", None) or []
        img_q = getattr(gm, "image_search_queries", None) or []
        queries.extend([str(q) for q in web_q if q])
        queries.extend([str(q) for q in img_q if q])

        for chunk in getattr(gm, "grounding_chunks", None) or []:
            image = getattr(chunk, "image", None)
            web = getattr(chunk, "web", None) or getattr(
                chunk, "retrieved_context", None
            )
            if image:
                sources.append(
                    GroundingSourceDTO(
                        title=getattr(image, "title", None) or "Image Source",
                        uri=getattr(image, "source_uri", None) or "",
                        domain=getattr(image, "domain", None),
                        image_uri=getattr(image, "image_uri", None),
                    )
                )
            elif web:
                uri = getattr(web, "uri", None) or ""
                sources.append(
                    GroundingSourceDTO(
                        title=getattr(web, "title", None) or uri or "Web Source",
                        uri=uri,
                    )
                )
        return sources, queries

    def _call_vertex_sync(
        self, req: PaperVolcanoRequestDTO
    ) -> PaperVolcanoResponseDTO:
        if not self.project_id:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="PROJECT_ID (or PAPER_VOLCANO_PROJECT_ID) is not configured.",
            )

        run_id = uuid.uuid4().hex[:12]
        bundle = self._build_request_bundle(req, run_id)

        # Multi-turn history management
        session_id: str | None = None
        turn_index: int | None = None
        call_contents = bundle["contents"]
        if req.mode == "multiturn":
            session_id = (req.session_id or "").strip() or uuid.uuid4().hex[:12]
            with self._lock:
                if req.reset_session:
                    self._sessions.pop(session_id, None)
                    old_sp = self._session_path(session_id)
                    if old_sp and os.path.isfile(old_sp):
                        try:
                            os.remove(old_sp)
                        except OSError:
                            pass
                history = self._load_session_locked(session_id)
            call_contents = history + list(bundle["contents"])
            turn_index = (len(history) // 2) + 1

        client = get_custom_genai_client(
            module_slug="paper-volcano",
            project_id=self.project_id,
            location=PAPER_VOLCANO_LOCATION,
        )

        t0 = time.perf_counter()
        try:
            response = client.models.generate_content(
                model=self.model_id,
                contents=call_contents,
                config=bundle["config"],
            )
        except Exception as exc:
            err_str = str(exc)
            upper = err_str.upper()
            logger.error("Paper Volcano Vertex AI call failed: %s", exc, exc_info=True)
            if "429" in err_str or "RESOURCE_EXHAUSTED" in upper or "QUOTA" in upper:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=(
                        "Nano Banana 3 Early Access rate limit reached (<20 RPM per project). "
                        f"Please wait a moment and try again. Details: {err_str}"
                    ),
                ) from exc
            if "403" in err_str or "PERMISSION_DENIED" in upper or "404" in err_str or "NOT_FOUND" in upper:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=(
                        f"Vertex AI rejected Nano Banana 3 on project '{self.project_id}' "
                        f"(location='{PAPER_VOLCANO_LOCATION}'). Verify the project is allowlisted for "
                        f"Nano Banana 3 Early Access. Details: {err_str}"
                    ),
                ) from exc
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Nano Banana 3 generation failed: {err_str}",
            ) from exc

        latency_ms = int((time.perf_counter() - t0) * 1000)

        candidates = getattr(response, "candidates", None) or []
        if not candidates:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Paper Volcano returned no candidates.",
            )

        candidate = candidates[0]
        finish_reason = getattr(candidate, "finish_reason", None)
        finish_reason_str = str(finish_reason or "")
        if (
            finish_reason is not None
            and "STOP" not in finish_reason_str.upper()
            and finish_reason != types.FinishReason.STOP
        ):
            finish_msg = getattr(candidate, "finish_message", None) or ""
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Generation halted ({finish_reason_str}). {finish_msg}".strip(),
            )

        content_obj = getattr(candidate, "content", None)
        parts = getattr(content_obj, "parts", None) or []

        thoughts: list[str] = []
        thought_images: list[str] = []
        text_chunks: list[str] = []
        artifacts: list[GeneratedArtifactDTO] = []
        artifact_files: list[dict[str, Any]] = []

        run_dir = os.path.join(self._run_root, run_id)
        os.makedirs(run_dir, exist_ok=True)

        custom_labels = req.layer_names or req.object_names or []
        img_idx = 0
        first_output_bytes: bytes | None = None

        for part in parts:
            is_thought = bool(getattr(part, "thought", False))
            inline_data = getattr(part, "inline_data", None)
            file_data = getattr(part, "file_data", None)
            part_text = getattr(part, "text", None)

            if is_thought:
                if part_text:
                    thoughts.append(part_text.strip())
                elif inline_data and getattr(inline_data, "data", None):
                    t_mime = _normalize_mime(getattr(inline_data, "mime_type", "image/png"))
                    thought_images.append(_to_data_url(inline_data.data, t_mime))
                continue

            if part_text:
                text_chunks.append(part_text.strip())

            img_bytes: bytes | None = None
            mime = "image/png"
            gcs_uri: str | None = None

            if inline_data and getattr(inline_data, "data", None):
                img_bytes = inline_data.data
                mime = _normalize_mime(getattr(inline_data, "mime_type", "image/png"))
            elif file_data and getattr(file_data, "file_uri", None):
                gcs_uri = str(file_data.file_uri)
                mime = _normalize_mime(getattr(file_data, "mime_type", "image/png"))
                if gcs_uri.startswith("gs://"):
                    try:
                        gcs = GcsService(bucket_name=self.gcs_bucket or None)
                        img_bytes = gcs.download_bytes_from_gcs(gcs_uri)
                    except Exception as dl_exc:
                        logger.warning(
                            "Could not download GCS output %s for preview: %s",
                            gcs_uri,
                            dl_exc,
                        )

            if img_bytes is not None or gcs_uri is not None:
                if first_output_bytes is None and img_bytes is not None:
                    first_output_bytes = img_bytes

                # If Mask Edit ran on a transparent RGBA layer/cutout, restore its crisp
                # alpha channel so the edited output stays a true transparent RGBA layer PNG.
                restore_alpha = bundle.get("restore_alpha")
                if (
                    req.mode == "mask-edit"
                    and restore_alpha is not None
                    and img_bytes is not None
                ):
                    try:
                        with Image.open(io.BytesIO(img_bytes)) as raw_out:
                            out_rgba = raw_out.convert("RGBA")
                            if out_rgba.size != restore_alpha.size:
                                out_rgba = out_rgba.resize(
                                    restore_alpha.size, Image.Resampling.LANCZOS
                                )
                            out_rgba.putalpha(restore_alpha)
                            alpha_buf = io.BytesIO()
                            out_rgba.save(alpha_buf, format="PNG")
                            img_bytes = alpha_buf.getvalue()
                            mime = "image/png"
                    except Exception as alpha_exc:
                        logger.warning("Could not restore RGBA alpha on mask-edit: %s", alpha_exc)

                width, height = (
                    _inspect_image_dimensions(img_bytes)
                    if img_bytes is not None
                    else (None, None)
                )
                size_bytes = len(img_bytes) if img_bytes is not None else None

                ext = "png" if mime == "image/png" else ("webp" if mime == "image/webp" else "jpg")
                filename = f"{req.mode}_{run_id}_{img_idx + 1}.{ext}"
                local_path = os.path.join(run_dir, filename)
                if img_bytes is not None:
                    with open(local_path, "wb") as f:
                        f.write(img_bytes)

                # For huge images (>8MB, e.g., 8K PNG), produce a crisp 2048px preview data URL
                # while keeping the full-resolution file on disk / GCS for download & Gallery save.
                preview_data_url: str | None = None
                if img_bytes is not None:
                    if len(img_bytes) > 8 * 1024 * 1024:
                        try:
                            with Image.open(io.BytesIO(img_bytes)) as big_im:
                                big_im.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
                                preview_buf = io.BytesIO()
                                big_im.save(preview_buf, format="PNG", optimize=True)
                                preview_data_url = _to_data_url(preview_buf.getvalue(), "image/png")
                        except Exception:
                            preview_data_url = _to_data_url(img_bytes, mime)
                    else:
                        preview_data_url = _to_data_url(img_bytes, mime)

                mask_data_url = (
                    _extract_binary_mask_from_rgba(img_bytes)
                    if img_bytes is not None and req.mode in ("segmentation", "layers")
                    else None
                )

                if img_idx < len(custom_labels) and custom_labels[img_idx].strip():
                    label = custom_labels[img_idx].strip()
                elif req.mode == "layers":
                    label = (
                        "Layer 1 (Background)"
                        if img_idx == 0
                        else f"Layer {img_idx + 1}"
                    )
                elif req.mode == "segmentation":
                    label = f"Object {img_idx + 1}"
                else:
                    label = f"Output {img_idx + 1}"

                artifacts.append(
                    GeneratedArtifactDTO(
                        index=img_idx,
                        label=label,
                        mime_type=mime,
                        width=width,
                        height=height,
                        size_bytes=size_bytes,
                        data_url=preview_data_url,
                        gcs_uri=gcs_uri,
                        mask_data_url=mask_data_url,
                        is_background=(req.mode == "layers" and img_idx == 0),
                    )
                )
                artifact_files.append(
                    {
                        "index": img_idx,
                        "label": label,
                        "path": local_path if img_bytes is not None else None,
                        "filename": filename,
                        "mime_type": mime,
                        "gcs_uri": gcs_uri,
                    }
                )
                img_idx += 1

        # Empirical unmasked pixel drift for Binary Mask Editing
        drift: float | None = None
        if (
            req.mode == "mask-edit"
            and bundle["base_img_bytes"]
            and bundle["mask_img_bytes"]
            and first_output_bytes
        ):
            drift = _compute_unmasked_pixel_drift(
                bundle["base_img_bytes"],
                bundle["mask_img_bytes"],
                first_output_bytes,
            )

        # Persist multi-turn conversation history when successful
        if req.mode == "multiturn" and session_id and content_obj is not None:
            with self._lock:
                updated_history = self._load_session_locked(session_id)
                updated_history.extend(bundle["contents"])
                updated_history.append(content_obj)
                if len(updated_history) > MAX_TURNS_PER_SESSION * 2:
                    updated_history = updated_history[-(MAX_TURNS_PER_SESSION * 2) :]
                self._save_session_locked(session_id, updated_history)

        self._store_run(
            run_id=run_id,
            mode=req.mode,
            prompt=bundle["prompt"],
            aspect_ratio=bundle["norm_ratio"],
            artifact_entries=artifact_files,
        )

        grounding_sources, search_queries = self._extract_grounding(candidate)

        usage_dict: dict[str, Any] | None = None
        usage = getattr(response, "usage_metadata", None)
        if usage is not None:
            usage_dict = {
                k: getattr(usage, k, None)
                for k in (
                    "prompt_token_count",
                    "candidates_token_count",
                    "thoughts_token_count",
                    "total_token_count",
                )
                if getattr(usage, k, None) is not None
            }

        return PaperVolcanoResponseDTO(
            run_id=run_id,
            mode=req.mode,
            model=self.model_id,
            location=PAPER_VOLCANO_LOCATION,
            project_id=self.project_id,
            latency_ms=latency_ms,
            artifacts=artifacts,
            text_output="\n\n".join(text_chunks) if text_chunks else None,
            thoughts=thoughts,
            thought_images=thought_images,
            grounding_sources=grounding_sources,
            search_queries=search_queries,
            session_id=session_id,
            turn_index=turn_index,
            unmasked_pixel_drift=drift,
            gcs_output_prefix=bundle["gcs_prefix"],
            api_config_summary=bundle["api_config_summary"],
            usage_metadata=usage_dict,
        )

    async def generate(
        self, req: PaperVolcanoRequestDTO
    ) -> PaperVolcanoResponseDTO:
        return await asyncio.to_thread(self._call_vertex_sync, req)

    async def save_run_to_gallery(
        self,
        run_id: str,
        workspace_id: int | None,
        user_id: int | None,
        user_email: str | None,
        db: AsyncSession,
        title: str | None = None,
        artifact_indices: list[int] | None = None,
        prompt_override: str | None = None,
        mode_override: str | None = None,
        layer_labels_override: list[str] | None = None,
        folder_id: int | None = None,
        parent_media_item_id: int | None = None,
    ) -> tuple[int, list[str], bool, int | None]:
        """Uploads cached artifacts to GCS and registers a MediaItem (idempotent per run+selection)."""
        with self._lock:
            run = self._get_run_locked(run_id)
        if not run:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Run '{run_id}' was not found or expired.",
            )

        all_files = run.get("artifact_files", [])
        if layer_labels_override:
            with self._lock:
                for idx_i, entry in enumerate(all_files):
                    if idx_i < len(layer_labels_override):
                        cleaned = layer_labels_override[idx_i].strip()
                        if cleaned:
                            entry["label"] = cleaned
                self._persist_run_manifest_locked(run)
        if artifact_indices is not None:
            selected = [
                f for f in all_files if f.get("index") in set(artifact_indices)
            ]
        else:
            selected = list(all_files)

        if not selected:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No generated image artifacts available to save.",
            )

        sel_key = tuple(sorted(int(f.get("index", 0)) for f in selected))
        with self._lock:
            saved_map = run.setdefault("saved_gallery_map", {})
            existing = saved_map.get(sel_key)
        if existing:
            return (
                int(existing["media_item_id"]),
                list(existing["gcs_uris"]),
                True,
                existing.get("folder_id"),
            )

        gcs_service = GcsService(bucket_name=self.gcs_bucket or None)
        gcs_uris: list[str] = []
        titles: list[str] = []
        layer_labels: list[str] = []

        for idx_pos, entry in enumerate(selected):
            lbl = entry.get("label") or f"Layer {idx_pos + 1}"
            existing_uri = entry.get("gcs_uri")
            if existing_uri and existing_uri.startswith("gs://"):
                gcs_uris.append(existing_uri)
                titles.append(lbl if len(selected) > 1 else (title or lbl))
                layer_labels.append(lbl)
                continue

            local_path = entry.get("path")
            if not local_path or not os.path.exists(local_path):
                continue
            blob_name = f"paper_volcano_outputs/{run_id}/{entry['filename']}"
            uploaded_uri = await asyncio.to_thread(
                gcs_service.upload_file_to_gcs,
                local_path,
                blob_name,
                entry.get("mime_type", "image/png"),
            )
            if uploaded_uri:
                gcs_uris.append(uploaded_uri)
                titles.append(lbl if len(selected) > 1 else (title or lbl))
                layer_labels.append(lbl)

        if not gcs_uris:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to upload Paper Volcano artifacts to Cloud Storage.",
            )

        # Validate workspace_id, user_id, optional folder_id, and parent lineage against PostgreSQL FKs
        validated_ws_id = int(workspace_id) if workspace_id else 1
        validated_user_id = int(user_id) if user_id else None
        validated_folder_id: int | None = int(folder_id) if folder_id else None
        validated_parent_id: int | None = (
            int(parent_media_item_id) if parent_media_item_id else None
        )
        parent_folder_id: int | None = None

        try:
            ws_res = await db.execute(
                text("SELECT id FROM workspaces WHERE id = :wid"),
                {"wid": validated_ws_id},
            )
            if ws_res.scalar_one_or_none() is None:
                ws_first = await db.execute(
                    text("SELECT id FROM workspaces ORDER BY id LIMIT 1")
                )
                first_id = ws_first.scalar_one_or_none()
                if first_id is not None:
                    validated_ws_id = int(first_id)

            if validated_user_id is not None:
                u_res = await db.execute(
                    text("SELECT id FROM users WHERE id = :uid"),
                    {"uid": validated_user_id},
                )
                if u_res.scalar_one_or_none() is None:
                    validated_user_id = None

            if validated_parent_id is not None:
                p_res = await db.execute(
                    text(
                        "SELECT id, folder_id FROM media_items "
                        "WHERE id = :pid AND workspace_id = :wid"
                    ),
                    {"pid": validated_parent_id, "wid": validated_ws_id},
                )
                p_row = p_res.first() if hasattr(p_res, "first") else None
                if p_row is None:
                    # Fallback for simple unit-test DB stubs exposing only scalar_one_or_none
                    p_scalar = (
                        p_res.scalar_one_or_none()
                        if hasattr(p_res, "scalar_one_or_none")
                        else None
                    )
                    if p_scalar is None:
                        validated_parent_id = None
                else:
                    parent_folder_id = (
                        int(p_row[1]) if len(p_row) > 1 and p_row[1] is not None else None
                    )

            if validated_folder_id is None and parent_folder_id is not None:
                validated_folder_id = parent_folder_id

            if validated_folder_id is not None:
                f_res = await db.execute(
                    text(
                        "SELECT id FROM folders "
                        "WHERE id = :fid AND workspace_id = :wid AND deleted_at IS NULL"
                    ),
                    {"fid": validated_folder_id, "wid": validated_ws_id},
                )
                if f_res.scalar_one_or_none() is None:
                    validated_folder_id = None
        except Exception as fk_exc:
            logger.debug("FK validation skipped: %s", fk_exc)
            try:
                await db.rollback()
            except Exception:
                pass

        effective_mode = mode_override or run.get("mode") or "multiturn"
        effective_prompt = (
            prompt_override
            or run.get("prompt")
            or f"Nano Banana 3 ({effective_mode})"
        )
        source_media_links = (
            [
                {
                    "media_item_id": validated_parent_id,
                    "media_index": 0,
                    "role": "input",
                }
            ]
            if validated_parent_id is not None
            else []
        )

        media_item = MediaItem(
            workspace_id=validated_ws_id,
            folder_id=validated_folder_id,
            user_id=validated_user_id,
            user_email=user_email or "developer@creative-studio.local",
            mime_type=MimeTypeEnum.IMAGE_PNG.value,
            model="nano-banana-3",
            prompt=effective_prompt,
            original_prompt=effective_prompt,
            titles=titles,
            aspect_ratio=_normalize_aspect_ratio_enum(run.get("aspect_ratio")),
            status=JobStatusEnum.COMPLETED.value,
            gcs_uris=gcs_uris,
            thumbnail_uris=gcs_uris,
            source_assets=[],
            source_media_items=source_media_links,
            raw_data={
                "run_id": run_id,
                "mode": effective_mode,
                "layer_labels": layer_labels,
                "parent_media_item_id": validated_parent_id,
                "custom_module": "paper_volcano",
                "created_via": "nano_banana_3_studio",
                "location": PAPER_VOLCANO_LOCATION,
            },
        )
        db.add(media_item)
        await db.commit()
        await db.refresh(media_item)

        with self._lock:
            run_rec = self._get_run_locked(run_id)
            if run_rec is not None:
                run_rec.setdefault("saved_gallery_map", {})[sel_key] = {
                    "media_item_id": int(media_item.id),
                    "folder_id": validated_folder_id,
                    "gcs_uris": list(gcs_uris),
                }
                self._persist_run_manifest_locked(run_rec)

        return int(media_item.id), gcs_uris, False, validated_folder_id

    async def load_gallery_item_as_run(
        self,
        media_item_id: int,
        db: AsyncSession,
        authorize_workspace: Any = None,
    ) -> PaperVolcanoResponseDTO:
        """Re-hydrates a saved Media Gallery item from GCS back into Nano Banana 3 Studio."""
        result = await db.execute(
            select(MediaItem).where(MediaItem.id == media_item_id)
        )
        item = result.scalar_one_or_none()
        if item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Gallery item #{media_item_id} not found.",
            )

        if authorize_workspace is not None:
            await authorize_workspace(int(item.workspace_id))

        gcs_uris = list(item.gcs_uris or [])
        if not gcs_uris:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Gallery item #{media_item_id} has no image files.",
            )

        raw_data = item.raw_data if isinstance(item.raw_data, dict) else {}
        is_nb3 = (
            raw_data.get("custom_module") == "paper_volcano"
            or item.model in ("nano-banana-3", "paper-volcano")
        )
        saved_mode = str(raw_data.get("mode") or "")
        if saved_mode not in ALL_MODES:
            saved_mode = "layers" if len(gcs_uris) > 1 else "multiturn"

        explicit_layer_labels = raw_data.get("layer_labels")
        if isinstance(explicit_layer_labels, list) and explicit_layer_labels:
            raw_labels = explicit_layer_labels
        else:
            candidate_titles = list(item.titles or [])
            # Legacy saves repeated the same generic title across all layers; fall back
            # to clean numbered layer labels instead of showing identical duplicate names.
            distinct_titles = {
                str(t).strip() for t in candidate_titles if str(t).strip()
            }
            if len(candidate_titles) > 1 and len(distinct_titles) <= 1:
                raw_labels = []
            else:
                raw_labels = candidate_titles
        run_id = f"gal_{media_item_id}_{uuid.uuid4().hex[:6]}"
        run_dir = os.path.join(self._run_root, run_id)
        os.makedirs(run_dir, exist_ok=True)

        gcs_service = GcsService(bucket_name=self.gcs_bucket or None)
        artifacts: list[GeneratedArtifactDTO] = []
        artifact_files: list[dict[str, Any]] = []

        t0 = time.perf_counter()
        for idx, uri in enumerate(gcs_uris):
            if not isinstance(uri, str) or not uri.startswith("gs://"):
                continue
            img_bytes = await asyncio.to_thread(
                gcs_service.download_bytes_from_gcs, uri
            )
            if not img_bytes:
                continue

            mime = "image/png"
            lower = uri.lower()
            if lower.endswith((".jpg", ".jpeg")):
                mime = "image/jpeg"
            elif lower.endswith(".webp"):
                mime = "image/webp"

            width, height = _inspect_image_dimensions(img_bytes)
            ext = "png" if mime == "image/png" else ("webp" if mime == "image/webp" else "jpg")
            filename = f"{saved_mode}_{run_id}_{idx + 1}.{ext}"
            local_path = os.path.join(run_dir, filename)
            with open(local_path, "wb") as f:
                f.write(img_bytes)

            if len(img_bytes) > 8 * 1024 * 1024:
                try:
                    with Image.open(io.BytesIO(img_bytes)) as big_im:
                        big_im.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
                        preview_buf = io.BytesIO()
                        big_im.save(preview_buf, format="PNG", optimize=True)
                        preview_data_url = _to_data_url(
                            preview_buf.getvalue(), "image/png"
                        )
                except Exception:
                    preview_data_url = _to_data_url(img_bytes, mime)
            else:
                preview_data_url = _to_data_url(img_bytes, mime)

            label = (
                str(raw_labels[idx]).strip()
                if idx < len(raw_labels) and str(raw_labels[idx]).strip()
                else (
                    "Layer 1 (Background)"
                    if saved_mode == "layers" and idx == 0
                    else f"Layer {idx + 1}"
                    if saved_mode == "layers"
                    else f"Image {idx + 1}"
                )
            )
            mask_data_url = (
                _extract_binary_mask_from_rgba(img_bytes)
                if saved_mode in ("segmentation", "layers")
                else None
            )

            artifacts.append(
                GeneratedArtifactDTO(
                    index=len(artifacts),
                    label=label,
                    mime_type=mime,
                    width=width,
                    height=height,
                    size_bytes=len(img_bytes),
                    data_url=preview_data_url,
                    gcs_uri=uri,
                    mask_data_url=mask_data_url,
                    is_background=(saved_mode == "layers" and len(artifacts) == 0),
                )
            )
            artifact_files.append(
                {
                    "index": len(artifact_files),
                    "label": label,
                    "path": local_path,
                    "filename": filename,
                    "mime_type": mime,
                    "gcs_uri": uri,
                }
            )

        if not artifacts:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Could not download saved images for Gallery item #{media_item_id}.",
            )

        self._store_run(
            run_id=run_id,
            mode=saved_mode,
            prompt=item.prompt or "",
            aspect_ratio=item.aspect_ratio,
            artifact_entries=artifact_files,
        )
        # Pre-mark as already saved to prevent re-saving duplicates
        sel_key = tuple(range(len(artifact_files)))
        with self._lock:
            run_rec = self._get_run_locked(run_id)
            if run_rec is not None:
                run_rec.setdefault("saved_gallery_map", {})[sel_key] = {
                    "media_item_id": int(media_item_id),
                    "gcs_uris": list(gcs_uris),
                }
                self._persist_run_manifest_locked(run_rec)

        latency_ms = int((time.perf_counter() - t0) * 1000)
        resp = PaperVolcanoResponseDTO(
            run_id=run_id,
            mode=saved_mode,  # type: ignore[arg-type]
            model="nano-banana-3",
            location=PAPER_VOLCANO_LOCATION,
            project_id=self.project_id,
            latency_ms=latency_ms,
            artifacts=artifacts,
            text_output=item.prompt,
            thoughts=[],
            thought_images=[],
            grounding_sources=[],
            search_queries=[],
            api_config_summary={
                "source": f"Media Gallery #{media_item_id}",
                "galleryMediaId": int(media_item_id),
                "folderId": getattr(item, "folder_id", None),
                "isNanoBanana3": is_nb3,
                "mode": saved_mode,
                "restoredAssets": len(artifacts),
            },
        )
        return resp

    def compose_layers_run(
        self,
        layer_sources: list[dict[str, Any]],
        prompt: str | None = None,
        aspect_ratio: str | None = None,
    ) -> PaperVolcanoResponseDTO:
        """Composes a fresh layers run from existing cached artifacts (e.g. Apply Mask Edit to Layers)."""
        t0 = time.perf_counter()
        new_run_id = f"comp_{uuid.uuid4().hex[:10]}"
        run_dir = os.path.join(self._run_root, new_run_id)
        os.makedirs(run_dir, exist_ok=True)

        artifacts: list[GeneratedArtifactDTO] = []
        artifact_files: list[dict[str, Any]] = []
        resolved_ratio = aspect_ratio

        for pos, src in enumerate(layer_sources):
            src_run_id = str(src["run_id"])
            src_index = int(src["artifact_index"])
            cached = self.get_cached_artifact(src_run_id, src_index)
            if not cached:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Source artifact {src_index} from run '{src_run_id}' was not found or expired.",
                )
            img_bytes, mime, _orig_filename = cached
            if not resolved_ratio:
                with self._lock:
                    src_run = self._get_run_locked(src_run_id)
                    if src_run and src_run.get("aspect_ratio"):
                        resolved_ratio = src_run["aspect_ratio"]

            width, height = _inspect_image_dimensions(img_bytes)
            ext = "png" if mime == "image/png" else ("webp" if mime == "image/webp" else "jpg")
            filename = f"layers_{new_run_id}_{pos + 1}.{ext}"
            local_path = os.path.join(run_dir, filename)
            with open(local_path, "wb") as f:
                f.write(img_bytes)

            if len(img_bytes) > 8 * 1024 * 1024:
                try:
                    with Image.open(io.BytesIO(img_bytes)) as big_im:
                        big_im.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
                        preview_buf = io.BytesIO()
                        big_im.save(preview_buf, format="PNG", optimize=True)
                        preview_data_url = _to_data_url(
                            preview_buf.getvalue(), "image/png"
                        )
                except Exception:
                    preview_data_url = _to_data_url(img_bytes, mime)
            else:
                preview_data_url = _to_data_url(img_bytes, mime)

            label = str(src.get("label") or "").strip() or (
                "Layer 1 (Background)" if pos == 0 else f"Layer {pos + 1}"
            )
            is_bg = bool(src.get("is_background", False))
            mask_data_url = _extract_binary_mask_from_rgba(img_bytes)

            artifacts.append(
                GeneratedArtifactDTO(
                    index=pos,
                    label=label,
                    mime_type=mime,
                    width=width,
                    height=height,
                    size_bytes=len(img_bytes),
                    data_url=preview_data_url,
                    gcs_uri=None,
                    mask_data_url=mask_data_url,
                    is_background=is_bg,
                )
            )
            artifact_files.append(
                {
                    "index": pos,
                    "label": label,
                    "path": local_path,
                    "filename": filename,
                    "mime_type": mime,
                    "gcs_uri": None,
                }
            )

        self._store_run(
            run_id=new_run_id,
            mode="layers",
            prompt=prompt or "Composed Layers Stack",
            aspect_ratio=resolved_ratio,
            artifact_entries=artifact_files,
        )

        latency_ms = int((time.perf_counter() - t0) * 1000)
        return PaperVolcanoResponseDTO(
            run_id=new_run_id,
            mode="layers",
            model="nano-banana-3",
            location=PAPER_VOLCANO_LOCATION,
            project_id=self.project_id,
            latency_ms=latency_ms,
            artifacts=artifacts,
            text_output=prompt,
            thoughts=[],
            thought_images=[],
            grounding_sources=[],
            search_queries=[],
            api_config_summary={
                "source": "Composed Layers Stack",
                "mode": "layers",
                "layerCount": len(artifacts),
            },
        )

    async def update_run_labels(
        self,
        run_id: str,
        labels: list[str],
        db: AsyncSession,
        media_item_id: int | None = None,
        authorize_workspace: Any = None,
    ) -> tuple[list[str], int | None, bool]:
        """Updates layer/cutout names in memory (for ZIP/PNG downloads) and syncs to Gallery if saved."""
        cleaned = [str(lbl).strip() for lbl in labels]
        resolved_media_id = media_item_id

        with self._lock:
            run = self._get_run_locked(run_id)
            if run is not None:
                artifact_files = run.get("artifact_files", [])
                for idx, entry in enumerate(artifact_files):
                    if idx < len(cleaned) and cleaned[idx]:
                        entry["label"] = cleaned[idx]
                self._persist_run_manifest_locked(run)
                if resolved_media_id is None:
                    saved_map = run.get("saved_gallery_map") or {}
                    full_key = tuple(range(len(artifact_files)))
                    rec = saved_map.get(full_key) or next(
                        iter(saved_map.values()), None
                    )
                    if rec and rec.get("media_item_id"):
                        resolved_media_id = int(rec["media_item_id"])

        synced = False
        if resolved_media_id is not None:
            result = await db.execute(
                select(MediaItem).where(MediaItem.id == resolved_media_id)
            )
            item = result.scalar_one_or_none()
            if item is not None:
                if authorize_workspace is not None:
                    await authorize_workspace(int(item.workspace_id))
                existing_titles = list(item.titles or [])
                merged_labels: list[str] = []
                total = max(len(item.gcs_uris or []), len(cleaned))
                for idx in range(total):
                    if idx < len(cleaned) and cleaned[idx]:
                        merged_labels.append(cleaned[idx])
                    elif idx < len(existing_titles) and existing_titles[idx]:
                        merged_labels.append(str(existing_titles[idx]))
                    else:
                        merged_labels.append(
                            "Layer 1 (Background)" if idx == 0 else f"Layer {idx + 1}"
                        )
                item.titles = list(merged_labels)
                updated_raw = (
                    dict(item.raw_data) if isinstance(item.raw_data, dict) else {}
                )
                updated_raw["layer_labels"] = list(merged_labels)
                item.raw_data = updated_raw
                await db.commit()
                cleaned = merged_labels
                synced = True

        return cleaned, resolved_media_id, synced


paper_volcano_service = PaperVolcanoService()
