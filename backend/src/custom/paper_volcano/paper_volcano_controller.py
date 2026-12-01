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
"""FastAPI router controller for the Paper Volcano EAP Lab custom module."""

import logging

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.auth.auth_guard import RoleChecker, get_current_user
from src.custom.paper_volcano.paper_volcano_dto import (
    ComposeLayersRunRequestDTO,
    PaperVolcanoHealthResponseDTO,
    PaperVolcanoJobStatusDTO,
    PaperVolcanoRequestDTO,
    PaperVolcanoResponseDTO,
    SavePaperVolcanoToGalleryRequestDTO,
    SavePaperVolcanoToGalleryResponseDTO,
    UpdateLayerLabelsRequestDTO,
    UpdateLayerLabelsResponseDTO,
)
from src.custom.paper_volcano.paper_volcano_service import (
    ALL_MODES,
    PAPER_VOLCANO_LOCATION,
    paper_volcano_service,
)
from src.database import get_db
from src.users.user_model import UserModel, UserRoleEnum
from src.workspaces.workspace_auth_guard import WorkspaceAuth

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/custom/paper-volcano",
    tags=["Custom: Paper Volcano Lab"],
    dependencies=[
        Depends(
            RoleChecker(allowed_roles=[UserRoleEnum.USER, UserRoleEnum.ADMIN])
        )
    ],
)


@router.get(
    "/health",
    response_model=PaperVolcanoHealthResponseDTO,
    status_code=status.HTTP_200_OK,
    summary="Paper Volcano Lab health and endpoint metadata",
)
async def get_health() -> PaperVolcanoHealthResponseDTO:
    """Returns active model ID, global location, project ID, and supported modes."""
    return PaperVolcanoHealthResponseDTO(
        status="ok",
        model=paper_volcano_service.model_id,
        location=PAPER_VOLCANO_LOCATION,
        project_id=paper_volcano_service.project_id,
        gcs_bucket=paper_volcano_service.gcs_bucket,
        modes=ALL_MODES,
    )


@router.post(
    "/generate",
    response_model=PaperVolcanoResponseDTO,
    status_code=status.HTTP_200_OK,
    summary="Run any of the 10 Paper Volcano EAP interactive capabilities",
)
async def generate_paper_volcano(
    request_dto: PaperVolcanoRequestDTO,
) -> PaperVolcanoResponseDTO:
    """Executes a live Vertex AI `paper-volcano` call on the `global` endpoint."""
    return await paper_volcano_service.generate(request_dto)


@router.post(
    "/jobs",
    response_model=PaperVolcanoJobStatusDTO,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Submit an asynchronous Paper Volcano generation job",
)
async def submit_paper_volcano_job(
    request_dto: PaperVolcanoRequestDTO,
    current_user: UserModel = Depends(get_current_user),
) -> PaperVolcanoJobStatusDTO:
    """Starts a background generation job and returns immediately to avoid 60s proxy timeouts."""
    return paper_volcano_service.start_job(
        request_dto, owner_id=str(current_user.id)
    )


@router.get(
    "/jobs/{job_id}",
    response_model=PaperVolcanoJobStatusDTO,
    status_code=status.HTTP_200_OK,
    summary="Poll status/result of an asynchronous Paper Volcano job",
)
async def get_paper_volcano_job(
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
) -> PaperVolcanoJobStatusDTO:
    """Reads job status from shared container storage across Gunicorn workers."""
    return paper_volcano_service.get_job(job_id, owner_id=str(current_user.id))


@router.get(
    "/runs/{run_id}/artifacts/{index}",
    status_code=status.HTTP_200_OK,
    summary="Download full-resolution generated PNG artifact from a Paper Volcano run",
)
async def download_artifact(run_id: str, index: int) -> Response:
    """Streams the original full-resolution artifact bytes for download."""
    cached = paper_volcano_service.get_cached_artifact(run_id, index)
    if not cached:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Artifact {index} for run '{run_id}' was not found.",
        )
    data, mime_type, filename = cached
    return Response(
        content=data,
        media_type=mime_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@router.get(
    "/runs/{run_id}/download-zip",
    status_code=status.HTTP_200_OK,
    summary="Download all generated artifacts from a run as a single ZIP archive",
)
async def download_run_zip(run_id: str) -> Response:
    """Streams a ZIP containing all generated layers/cutouts from the given run."""
    bundled = paper_volcano_service.get_cached_zip(run_id)
    if not bundled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No downloadable artifacts found for run '{run_id}'.",
        )
    zip_bytes, zip_filename = bundled
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{zip_filename}"',
        },
    )


@router.delete(
    "/sessions/{session_id}",
    status_code=status.HTTP_200_OK,
    summary="Reset a Multi-Step Consistent Editing session",
)
async def reset_session(session_id: str) -> dict[str, bool]:
    """Clears stored multi-turn history for the given session ID."""
    existed = paper_volcano_service.reset_session(session_id)
    return {"reset": True, "existed": existed}


@router.post(
    "/save-to-gallery",
    response_model=SavePaperVolcanoToGalleryResponseDTO,
    status_code=status.HTTP_200_OK,
    summary="Save Nano Banana 3 generated artifact(s) to Creative Studio Gallery",
)
async def save_to_gallery(
    request_dto: SavePaperVolcanoToGalleryRequestDTO,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SavePaperVolcanoToGalleryResponseDTO:
    """Uploads selected outputs to GCS and inserts a MediaItem (idempotent)."""
    try:
        default_ws = getattr(current_user, "default_workspace_id", None)
        target_workspace_id = (
            request_dto.workspace_id
            if request_dto.workspace_id
            else (default_ws or 1)
        )
        media_item_id, gcs_uris, already_saved, saved_folder_id = (
            await paper_volcano_service.save_run_to_gallery(
                run_id=request_dto.run_id,
                workspace_id=target_workspace_id,
                user_id=getattr(current_user, "id", None),
                user_email=getattr(current_user, "email", None),
                db=db,
                title=request_dto.title,
                artifact_indices=request_dto.artifact_indices,
                prompt_override=request_dto.prompt,
                mode_override=request_dto.mode,
                layer_labels_override=request_dto.layer_labels,
                folder_id=request_dto.folder_id,
                parent_media_item_id=request_dto.parent_media_item_id,
            )
        )
        msg = (
            f"Already saved to Media Gallery ({len(gcs_uris)} asset(s), item #{media_item_id})."
            if already_saved
            else f"Saved {len(gcs_uris)} Nano Banana 3 asset(s) to Media Gallery."
        )
        return SavePaperVolcanoToGalleryResponseDTO(
            success=True,
            already_saved=already_saved,
            media_item_id=media_item_id,
            folder_id=saved_folder_id,
            gcs_uris=gcs_uris,
            saved_count=len(gcs_uris),
            message=msg,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed saving run %s to Media Gallery: %s", request_dto.run_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Could not save to Media Gallery: {exc}",
        ) from exc


@router.get(
    "/gallery-item/{media_item_id}",
    response_model=PaperVolcanoResponseDTO,
    status_code=status.HTTP_200_OK,
    summary="Re-hydrate a saved Media Gallery item back into Nano Banana 3 Studio",
)
async def load_gallery_item(
    media_item_id: int,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    workspace_auth: WorkspaceAuth = Depends(),
) -> PaperVolcanoResponseDTO:
    """Loads saved layers or images from a Media Gallery item without re-generating."""
    try:
        return await paper_volcano_service.load_gallery_item_as_run(
            media_item_id=media_item_id,
            db=db,
            authorize_workspace=lambda wid: workspace_auth.authorize(
                workspace_id=wid, user=current_user
            ),
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(
            "Failed loading Gallery item #%s into Nano Banana 3: %s",
            media_item_id,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Could not restore Gallery item #{media_item_id}: {exc}",
        ) from exc


@router.post(
    "/runs/compose",
    response_model=PaperVolcanoResponseDTO,
    status_code=status.HTTP_200_OK,
    summary="Compose a new layers run from existing cached artifacts (e.g. Apply Mask Edit to Layers)",
)
async def compose_layers_run(
    request_dto: ComposeLayersRunRequestDTO,
) -> PaperVolcanoResponseDTO:
    """Combines cached run artifacts into a fresh layers run ready for ZIP download or Gallery save."""
    try:
        return paper_volcano_service.compose_layers_run(
            layer_sources=[s.model_dump() for s in request_dto.layers],
            prompt=request_dto.prompt,
            aspect_ratio=request_dto.aspect_ratio,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed composing layers run: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Could not apply edited output to layers: {exc}",
        ) from exc


@router.patch(
    "/runs/{run_id}/labels",
    response_model=UpdateLayerLabelsResponseDTO,
    status_code=status.HTTP_200_OK,
    summary="Rename layers/cutouts and persist labels to Media Gallery",
)
async def update_layer_labels(
    run_id: str,
    request_dto: UpdateLayerLabelsRequestDTO,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    workspace_auth: WorkspaceAuth = Depends(),
) -> UpdateLayerLabelsResponseDTO:
    """Updates layer names for downloads and syncs them into the saved Gallery item."""
    try:
        labels, media_id, synced = await paper_volcano_service.update_run_labels(
            run_id=run_id,
            labels=request_dto.labels,
            db=db,
            media_item_id=request_dto.media_item_id,
            authorize_workspace=lambda wid: workspace_auth.authorize(
                workspace_id=wid, user=current_user
            ),
        )
        return UpdateLayerLabelsResponseDTO(
            success=True,
            labels=labels,
            media_item_id=media_id,
            synced_to_gallery=synced,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed updating labels for run %s: %s", run_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Could not update layer names: {exc}",
        ) from exc
