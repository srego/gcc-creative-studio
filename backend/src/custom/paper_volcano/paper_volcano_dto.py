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
"""Pydantic DTOs for the Paper Volcano Lab custom module."""

from typing import Any, Literal

from pydantic import BaseModel, Field

FeatureMode = Literal[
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

ThinkingLevelOption = Literal["MINIMAL", "MEDIUM", "HIGH"]
BackgroundOption = Literal["AUTO", "TRANSPARENT", "OPAQUE"]
TaskOption = Literal["GENERATE", "UPSCALE"]
ProminentPeopleOption = Literal[
    "ALLOW_PROMINENT_PEOPLE",
    "BLOCK_PROMINENT_PEOPLE",
]
ImageRoleOption = Literal[
    "base",
    "mask",
    "reference",
    "layout",
    "font_ref",
]


class InputImageDTO(BaseModel):
    """Image input passed either as base64 data or an allowed gs:// URI."""

    data_base64: str | None = Field(
        default=None,
        description="Raw base64 or data:image/...;base64,... string.",
    )
    gcs_uri: str | None = Field(
        default=None,
        description="Cloud Storage URI (gs://<bucket>/<object>).",
    )
    mime_type: str = Field(default="image/png")
    role: ImageRoleOption = Field(default="reference")
    label: str | None = Field(default=None)


class PaperVolcanoRequestDTO(BaseModel):
    """Unified request payload supporting all 10 Paper Volcano showcase modes."""

    mode: FeatureMode = Field(
        ...,
        description="Which Paper Volcano capability workspace invoked this run.",
    )
    prompt: str = Field(
        default="",
        description="Creative prompt (optional only for UPSCALE task).",
    )
    images: list[InputImageDTO] = Field(
        default_factory=list,
        max_length=14,
        description="Up to 14 input/base/mask/reference images.",
    )
    aspect_ratio: str | None = Field(
        default=None,
        description="Standard aspect ratio (e.g. 1:1, 16:9, 4:3, 4:5, 9:16).",
    )
    image_size: str | None = Field(
        default=None,
        description="1K, 2K, 4K, 8K, or exact WxH pixel dimensions (512..2048).",
    )
    thinking_level: ThinkingLevelOption = Field(default="HIGH")
    include_thoughts: bool = Field(default=True)
    background: BackgroundOption | None = Field(default=None)
    task: TaskOption | None = Field(default=None)
    target_hex: str | None = Field(
        default=None,
        description="Exact #HEX color code for object-level brand recoloring.",
    )
    layer_names: list[str] | None = Field(
        default=None,
        description="Optional explicit layer names for Editable Layers mode.",
    )
    object_names: list[str] | None = Field(
        default=None,
        description="Optional object labels for Multi-Object Selection mode.",
    )
    source_url: str | None = Field(
        default=None,
        description="Brand or product webpage URL for Web Link grounding mode.",
    )
    enable_web_search: bool = Field(default=False)
    enable_image_search: bool = Field(default=False)
    prominent_people: ProminentPeopleOption | None = Field(default=None)
    session_id: str | None = Field(
        default=None,
        description="Multi-turn session ID for consistent iterative editing.",
    )
    reset_session: bool = Field(default=False)
    output_gcs_subfolder: str | None = Field(
        default=None,
        description="Optional subfolder inside GENMEDIA_BUCKET for direct GCS output.",
    )


class GeneratedArtifactDTO(BaseModel):
    """Single generated image/layer/cutout returned by Paper Volcano."""

    index: int
    label: str
    mime_type: str = "image/png"
    width: int | None = None
    height: int | None = None
    size_bytes: int | None = None
    data_url: str | None = None
    gcs_uri: str | None = None
    mask_data_url: str | None = None
    is_background: bool = False


class GroundingSourceDTO(BaseModel):
    """Web or Image search grounding citation."""

    title: str
    uri: str
    domain: str | None = None
    image_uri: str | None = None


class PaperVolcanoResponseDTO(BaseModel):
    """Response payload for any Paper Volcano Lab generation."""

    run_id: str
    mode: FeatureMode
    model: str
    location: str = "global"
    project_id: str
    latency_ms: int
    artifacts: list[GeneratedArtifactDTO] = Field(default_factory=list)
    text_output: str | None = None
    thoughts: list[str] = Field(default_factory=list)
    thought_images: list[str] = Field(default_factory=list)
    grounding_sources: list[GroundingSourceDTO] = Field(default_factory=list)
    search_queries: list[str] = Field(default_factory=list)
    session_id: str | None = None
    turn_index: int | None = None
    unmasked_pixel_drift: float | None = Field(
        default=None,
        description="Empirical mean RGB drift (0-255) outside the binary mask.",
    )
    gcs_output_prefix: str | None = None
    api_config_summary: dict[str, Any] = Field(default_factory=dict)
    usage_metadata: dict[str, Any] | None = None


class SavePaperVolcanoToGalleryRequestDTO(BaseModel):
    """Request to persist Paper Volcano output(s) into Creative Studio Gallery."""

    run_id: str
    workspace_id: int | None = None
    folder_id: int | None = None
    parent_media_item_id: int | None = None
    title: str | None = None
    artifact_indices: list[int] | None = None
    prompt: str | None = None
    mode: str | None = None
    layer_labels: list[str] | None = None


class SavePaperVolcanoToGalleryResponseDTO(BaseModel):
    """Result of saving Paper Volcano outputs to GCS and Media Gallery."""

    success: bool
    already_saved: bool = False
    media_item_id: int | None = None
    folder_id: int | None = None
    gcs_uris: list[str] = Field(default_factory=list)
    saved_count: int = 0
    message: str


class ComposeLayerSourceDTO(BaseModel):
    """Reference to an existing cached run artifact to include in a composed layer stack."""

    run_id: str
    artifact_index: int = Field(ge=0)
    label: str
    is_background: bool = False


class ComposeLayersRunRequestDTO(BaseModel):
    """Creates a fresh cached layers run from existing cached artifacts (e.g., Apply Mask Edit back to Layers)."""

    layers: list[ComposeLayerSourceDTO] = Field(..., min_length=1, max_length=20)
    prompt: str | None = None
    aspect_ratio: str | None = None


class UpdateLayerLabelsRequestDTO(BaseModel):
    """Request to rename generated layers/cutouts and sync to Media Gallery."""

    labels: list[str] = Field(..., min_length=1, max_length=20)
    media_item_id: int | None = None


class UpdateLayerLabelsResponseDTO(BaseModel):
    """Result of renaming layers/cutouts."""

    success: bool
    labels: list[str] = Field(default_factory=list)
    media_item_id: int | None = None
    synced_to_gallery: bool = False


class PaperVolcanoHealthResponseDTO(BaseModel):
    """Health & configuration metadata for the Paper Volcano Lab."""

    status: str
    model: str
    location: str
    project_id: str
    gcs_bucket: str
    modes: list[str]


class PaperVolcanoJobStatusDTO(BaseModel):
    """Async execution job status used to avoid 60s reverse-proxy timeouts."""

    job_id: str
    status: Literal["running", "completed", "failed"]
    result: PaperVolcanoResponseDTO | None = None
    error: str | None = None
    status_code: int | None = None
