/**
 * Copyright 2026 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

import {CommonModule, isPlatformBrowser} from '@angular/common';
import {HttpErrorResponse} from '@angular/common/http';
import {
  Component,
  DestroyRef,
  ElementRef,
  HostListener,
  Inject,
  OnDestroy,
  OnInit,
  PLATFORM_ID,
  ViewChild,
  computed,
  inject,
  signal,
} from '@angular/core';
import {takeUntilDestroyed} from '@angular/core/rxjs-interop';
import {FormsModule} from '@angular/forms';
import {MatButtonModule} from '@angular/material/button';
import {MatDialog, MatDialogModule} from '@angular/material/dialog';
import {MatIconModule} from '@angular/material/icon';
import {MatProgressSpinnerModule} from '@angular/material/progress-spinner';
import {MatTooltipModule} from '@angular/material/tooltip';
import {ActivatedRoute, Router, RouterModule} from '@angular/router';
import {AssetTypeEnum} from '../../admin/source-assets-management/source-asset.model';
import {ImageSelectorComponent} from '../../common/components/image-selector/image-selector.component';
import {FolderTreeNode} from '../../common/models/folder.model';
import {FolderService} from '../../common/services/folder.service';
import {WorkspaceStateService} from '../../services/workspace/workspace-state.service';
import {
  LayerBackdropMode,
  PaperVolcanoStateService,
  SavedRunRecord,
  TurnEntry,
} from './paper-volcano-state.service';
import {
  ASPECT_RATIO_OPTIONS,
  BRAND_HEX_SWATCHES,
  BackgroundOption,
  ComposeLayerSource,
  EXACT_PIXEL_PRESETS,
  FeatureMode,
  GeneratedArtifact,
  ImageRole,
  InputImagePayload,
  LocalInputImage,
  PaperVolcanoHealthResponse,
  PaperVolcanoRequest,
  PaperVolcanoResponse,
  STUDIO_TOOLS,
  StudioTool,
} from './paper-volcano.models';
import {PaperVolcanoService} from './paper-volcano.service';

@Component({
  selector: 'app-paper-volcano',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    MatButtonModule,
    MatDialogModule,
    MatIconModule,
    MatProgressSpinnerModule,
    MatTooltipModule,
    RouterModule,
  ],
  templateUrl: './paper-volcano.component.html',
  styleUrls: ['./paper-volcano.component.scss'],
})
export class PaperVolcanoComponent implements OnInit, OnDestroy {
  private readonly destroyRef = inject(DestroyRef);
  private readonly state = inject(PaperVolcanoStateService);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly folderService = inject(FolderService);

  @ViewChild('maskCanvas') maskCanvasRef?: ElementRef<HTMLCanvasElement>;
  @ViewChild('maskBaseImg') maskBaseImgRef?: ElementRef<HTMLImageElement>;

  constructor(
    private readonly pvService: PaperVolcanoService,
    private readonly dialog: MatDialog,
    private readonly workspaceStateService: WorkspaceStateService,
    @Inject(PLATFORM_ID) private readonly platformId: object,
  ) {}

  // Static config exports
  readonly studioTools = STUDIO_TOOLS;
  readonly aspectRatios = ASPECT_RATIO_OPTIONS;
  readonly exactPixelPresets = EXACT_PIXEL_PRESETS;
  readonly brandSwatches = BRAND_HEX_SWATCHES;

  // Persistent workspace state (root-scoped singleton so Gallery round-trips keep all work!)
  readonly activeTool = this.state.activeTool;
  readonly labTheme = this.state.labTheme;
  readonly healthInfo = signal<PaperVolcanoHealthResponse | null>(null);

  // Core prompt & model settings
  readonly prompt = this.state.prompt;
  readonly aspectRatio = this.state.aspectRatio;
  readonly sizeMode = this.state.sizeMode;
  readonly exactWidth = this.state.exactWidth;
  readonly exactHeight = this.state.exactHeight;
  readonly thinkingLevel = this.state.thinkingLevel;
  readonly transparentBg = this.state.transparentBg;
  readonly blockProminentPeople = this.state.blockProminentPeople;

  // Optional precision controls inside Generate & Refine
  readonly enableHexColor = this.state.enableHexColor;
  readonly targetHex = this.state.targetHex;
  readonly enableGrounding = this.state.enableGrounding;
  readonly sourceUrl = this.state.sourceUrl;
  readonly enableWebSearch = this.state.enableWebSearch;
  readonly enableImageSearch = this.state.enableImageSearch;

  // Sub-options for Layers & Cutouts / Clean Upscale
  readonly layersToolMode = this.state.layersToolMode;
  readonly layerNamesInput = this.state.layerNamesInput;
  readonly objectNamesInput = this.state.objectNamesInput;
  readonly upscaleTarget = this.state.upscaleTarget;

  // Per-tool isolated source images (switching tabs NEVER clobbers another tool's image!)
  readonly maskBaseImage = this.state.maskBaseImage;
  readonly maskImage = this.state.maskImage;
  readonly layersSourceImage = this.state.layersSourceImage;
  readonly upscaleSourceImage = this.state.upscaleSourceImage;
  readonly referenceImages = this.state.referenceImages;

  // Per-tool isolated responses (switching tabs preserves all layers, masks, turns & upscales!)
  readonly generateResponse = this.state.generateResponse;
  readonly maskResponse = this.state.maskResponse;
  readonly layersResponse = this.state.layersResponse;
  readonly upscaleResponse = this.state.upscaleResponse;

  // Stage inspection controls
  readonly genBackdrop = this.state.genBackdrop;
  readonly genBackdropColor = this.state.genBackdropColor;
  readonly compareInputMode = this.state.compareInputMode;
  readonly compareInputVal = this.state.compareInputVal;

  readonly sessionId = this.state.sessionId;
  readonly turnHistory = this.state.turnHistory;
  readonly activeTurnIdx = this.state.activeTurnIdx;
  readonly compareWithTurn1 = this.state.compareWithTurn1;

  readonly layersStageMode = this.state.layersStageMode;
  readonly layersBackdrop = this.state.layersBackdrop;
  readonly layersBackdropColor = this.state.layersBackdropColor;
  readonly hiddenLayerIndices = this.state.hiddenLayerIndices;
  readonly segSelectedIdx = this.state.segSelectedIdx;
  readonly segSideMode = this.state.segSideMode;

  readonly maskStageMode = this.state.maskStageMode;
  readonly maskSplitPct = this.state.maskSplitPct;
  readonly maskBrushSize = this.state.maskBrushSize;
  readonly maskOverlayColor = this.state.maskOverlayColor;
  readonly maskPreviewDataUrl = this.state.maskPreviewDataUrl;
  readonly maskSourceMode = this.state.maskSourceMode;
  readonly maskIncludedLayerIndices = this.state.maskIncludedLayerIndices;
  readonly maskLayerBackdrop = this.state.maskLayerBackdrop;
  readonly maskLayerBackdropColor = this.state.maskLayerBackdropColor;
  readonly maskLayerPickerOpen = this.state.maskLayerPickerOpen;

  readonly upscaleSplitPct = this.state.upscaleSplitPct;
  readonly upscaleZoom4x = this.state.upscaleZoom4x;
  readonly upscaleSourceMode = this.state.upscaleSourceMode;
  readonly upscaleIncludedLayerIndices = this.state.upscaleIncludedLayerIndices;
  readonly upscaleLayerBackdrop = this.state.upscaleLayerBackdrop;
  readonly upscaleLayerBackdropColor = this.state.upscaleLayerBackdropColor;
  readonly upscaleLayerPickerOpen = this.state.upscaleLayerPickerOpen;

  // Inline layer rename state
  readonly editingLayerIdx = signal<number | null>(null);
  readonly editingLayerDraft = signal<string>('');
  readonly isSyncingLabels = signal<boolean>(false);

  // Execution & Idempotent Gallery status
  readonly isGenerating = signal<boolean>(false);
  readonly isLoadingFromGallery = signal<boolean>(false);
  readonly elapsedSeconds = signal<number>(0);
  readonly errorMessage = signal<string | null>(null);
  readonly isSavingToGallery = signal<boolean>(false);
  readonly confirmResetAll = signal<boolean>(false);
  readonly savedRunMap = this.state.savedRunMap;

  // Save Folder Picker & Apply-to-Layers UI
  readonly selectedSaveFolderId = this.state.selectedSaveFolderId;
  readonly selectedSaveFolderName = this.state.selectedSaveFolderName;
  readonly activeParentMediaItemId = this.state.activeParentMediaItemId;
  readonly folderOptions = signal<
    Array<{id: number; name: string; depth: number; path: string}>
  >([]);
  readonly folderMenuOpen = signal<boolean>(false);
  readonly newFolderName = signal<string>('');
  readonly isCreatingFolder = signal<boolean>(false);
  readonly applyToLayersMenuOpen = signal<boolean>(false);
  readonly isApplyingToLayers = signal<boolean>(false);

  // Lightbox
  readonly lightboxSrc = signal<string | null>(null);
  readonly lightboxCaption = signal<string>('');

  // Internals
  private elapsedTimer: ReturnType<typeof setInterval> | null = null;
  private resetAllConfirmTimer: ReturnType<typeof setTimeout> | null = null;
  private activeDragKind: 'upscale' | 'compare' | 'mask' | null = null;
  private activeDragEl: HTMLElement | null = null;
  private isPaintingMask = false;
  private lastLoadedMediaId: number | null = null;

  private get maskStrokes(): Array<{
    size: number;
    points: Array<{x: number; y: number}>;
  }> {
    return this.state.maskStrokes;
  }

  private set maskStrokes(
    value: Array<{size: number; points: Array<{x: number; y: number}>}>,
  ) {
    this.state.maskStrokes = value;
  }

  private get maskInverted(): boolean {
    return this.state.maskInverted;
  }

  private set maskInverted(value: boolean) {
    this.state.maskInverted = value;
  }

  // Derived per-tool accessors
  readonly primaryImage = computed<LocalInputImage | null>(() => {
    switch (this.activeTool()) {
      case 'mask-edit':
        return this.maskBaseImage();
      case 'layers':
        return this.layersSourceImage();
      case 'upscale':
        return this.upscaleSourceImage();
      default:
        return null;
    }
  });

  readonly lastResponse = computed<PaperVolcanoResponse | null>(() => {
    switch (this.activeTool()) {
      case 'generate':
        return this.generateResponse();
      case 'mask-edit':
        return this.maskResponse();
      case 'layers':
        return this.layersResponse();
      case 'upscale':
        return this.upscaleResponse();
    }
  });

  readonly primaryArtifact = computed<GeneratedArtifact | null>(() => {
    const res = this.lastResponse();
    if (!res || !res.artifacts.length) return null;
    return res.artifacts[0];
  });

  readonly activeTurnEntry = computed<TurnEntry | null>(() => {
    const hist = this.turnHistory();
    if (!hist.length) return null;
    const idx = Math.min(this.activeTurnIdx(), hist.length - 1);
    return hist[Math.max(0, idx)];
  });

  readonly displayedGenerateArtifact = computed<GeneratedArtifact | null>(() => {
    const turn = this.activeTurnEntry();
    if (turn) return turn.artifact;
    return this.generateResponse()?.artifacts[0] || null;
  });

  readonly displayedGenerateIsTransparent = computed<boolean>(() => {
    const turn = this.activeTurnEntry();
    if (turn) return Boolean(turn.hasTransparentBg);
    const res = this.generateResponse();
    if (!res?.artifacts.length) return false;
    const imgCfg = res.api_config_summary?.['imageConfig'] as
      | Record<string, unknown>
      | undefined;
    return (
      res.mode === 'transparency' || imgCfg?.['background'] === 'TRANSPARENT'
    );
  });

  readonly turn1IsTransparent = computed<boolean>(() =>
    Boolean(this.turnHistory()[0]?.hasTransparentBg),
  );

  readonly activeSegArtifact = computed<GeneratedArtifact | null>(() => {
    const res = this.layersResponse();
    if (!res || !res.artifacts.length) return null;
    const idx = Math.min(this.segSelectedIdx(), res.artifacts.length - 1);
    return res.artifacts[Math.max(0, idx)];
  });

  readonly activeRunId = computed<string | null>(() => {
    if (this.activeTool() === 'generate') {
      return (
        this.activeTurnEntry()?.runId ||
        this.generateResponse()?.run_id ||
        null
      );
    }
    return this.lastResponse()?.run_id || null;
  });

  readonly activeArtifactCount = computed<number>(() => {
    if (this.activeTool() === 'generate') {
      return this.displayedGenerateArtifact() ? 1 : 0;
    }
    return this.lastResponse()?.artifacts.length || 0;
  });

  readonly activeSavedRecord = computed<SavedRunRecord | null>(() => {
    const rid = this.activeRunId();
    if (!rid) return null;
    return this.savedRunMap()[rid] || null;
  });

  readonly availableLayers = computed<GeneratedArtifact[]>(() => {
    return this.layersResponse()?.artifacts || [];
  });

  readonly activeLayerPickerSourceMode = computed<'file' | 'layers'>(() => {
    return this.activeTool() === 'mask-edit'
      ? this.maskSourceMode()
      : this.upscaleSourceMode();
  });

  readonly activeLayerPickerOpen = computed<boolean>(() => {
    return this.activeTool() === 'mask-edit'
      ? this.maskLayerPickerOpen()
      : this.upscaleLayerPickerOpen();
  });

  readonly activeLayerPickerIncludedIndices = computed<Record<number, boolean>>(
    () => {
      return this.activeTool() === 'mask-edit'
        ? this.maskIncludedLayerIndices()
        : this.upscaleIncludedLayerIndices();
    },
  );

  readonly activeLayerPickerIncludedCount = computed<number>(() => {
    const layers = this.availableLayers();
    const map = this.activeLayerPickerIncludedIndices();
    return layers.filter(l => Boolean(map[l.index])).length;
  });

  readonly activeLayerPickerBackdrop = computed<LayerBackdropMode>(() => {
    return this.activeTool() === 'mask-edit'
      ? this.maskLayerBackdrop()
      : this.upscaleLayerBackdrop();
  });

  readonly activeLayerPickerCustomColor = computed<string>(() => {
    return this.activeTool() === 'mask-edit'
      ? this.maskLayerBackdropColor()
      : this.upscaleLayerBackdropColor();
  });

  readonly canResetCurrentSection = computed<boolean>(() => {
    switch (this.activeTool()) {
      case 'generate':
        return Boolean(
          this.generateResponse() ||
            this.turnHistory().length ||
            this.referenceImages().length ||
            this.prompt().trim(),
        );
      case 'mask-edit':
        return Boolean(
          this.maskBaseImage() ||
            this.maskImage() ||
            this.maskResponse() ||
            this.maskPreviewDataUrl() ||
            this.referenceImages().length ||
            this.prompt().trim(),
        );
      case 'layers':
        return Boolean(
          this.layersSourceImage() ||
            this.layersResponse() ||
            this.layerNamesInput().trim() ||
            this.objectNamesInput().trim() ||
            this.prompt().trim(),
        );
      case 'upscale':
        return Boolean(this.upscaleSourceImage() || this.upscaleResponse());
    }
  });

  readonly canResetAnySection = computed<boolean>(() => {
    return Boolean(
      this.generateResponse() ||
        this.turnHistory().length ||
        this.referenceImages().length ||
        this.prompt().trim() ||
        this.maskBaseImage() ||
        this.maskImage() ||
        this.maskResponse() ||
        this.maskPreviewDataUrl() ||
        this.layersSourceImage() ||
        this.layersResponse() ||
        this.layerNamesInput().trim() ||
        this.objectNamesInput().trim() ||
        this.upscaleSourceImage() ||
        this.upscaleResponse(),
    );
  });

  ngOnInit(): void {
    this.pvService
      .getHealth()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: info => this.healthInfo.set(info),
        error: () => {},
      });

    this.loadWorkspaceFolders();

    this.route.queryParamMap
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe(params => {
        const rawId = params.get('media_id');
        if (!rawId) return;
        const mediaId = Number(rawId);
        if (
          !Number.isInteger(mediaId) ||
          mediaId <= 0 ||
          mediaId === this.lastLoadedMediaId
        ) {
          return;
        }
        this.openMediaItemFromGallery(mediaId);
      });
  }

  private openMediaItemFromGallery(mediaId: number): void {
    this.lastLoadedMediaId = mediaId;

    // Fast path (0ms): already in root-scoped memory from this session
    const match = Object.entries(this.savedRunMap()).find(
      ([, rec]) => rec.mediaItemId === mediaId,
    );
    if (match) {
      const [runId, rec] = match;
      const stillInMemory =
        (rec.tool === 'layers' && this.layersResponse()?.run_id === runId) ||
        (rec.tool === 'mask-edit' && this.maskResponse()?.run_id === runId) ||
        (rec.tool === 'upscale' && this.upscaleResponse()?.run_id === runId) ||
        (rec.tool === 'generate' &&
          (this.generateResponse()?.run_id === runId ||
            this.turnHistory().some(t => t.runId === runId)));
      if (stillInMemory) {
        if (rec.tool === 'generate') {
          const tIdx = this.turnHistory().findIndex(t => t.runId === runId);
          if (tIdx >= 0) this.activeTurnIdx.set(tIdx);
        }
        this.activeTool.set(rec.tool);
        this.errorMessage.set(null);
        return;
      }
    }

    // Cold path: re-hydrate saved assets from GCS without re-generating
    this.errorMessage.set(null);
    this.isLoadingFromGallery.set(true);
    this.pvService
      .loadGalleryItem(mediaId)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: res => {
          this.isLoadingFromGallery.set(false);
          this.hydrateFromGallery(mediaId, res);
        },
        error: (err: HttpErrorResponse | Error) => {
          this.isLoadingFromGallery.set(false);
          this.lastLoadedMediaId = null;
          const detail =
            err instanceof HttpErrorResponse
              ? err.error?.detail || err.message
              : err.message;
          this.errorMessage.set(
            detail || `Could not restore Media Gallery item #${mediaId}.`,
          );
        },
      });
  }

  private hydrateFromGallery(
    mediaId: number,
    res: PaperVolcanoResponse,
  ): void {
    const isNb3 = res.api_config_summary?.['isNanoBanana3'] !== false;
    let targetTool: StudioTool = 'generate';

    if (res.mode === 'layers' || res.mode === 'segmentation') {
      targetTool = 'layers';
      this.layersToolMode.set(res.mode);
      this.layersResponse.set(res);
      this.hiddenLayerIndices.set({});
      this.segSelectedIdx.set(0);
      this.layersStageMode.set(
        res.artifacts.length > 1 ? 'stacked' : 'exploded',
      );
    } else if (res.mode === 'mask-edit') {
      targetTool = 'mask-edit';
      this.maskResponse.set(res);
      this.maskStageMode.set('result');
    } else if (res.mode === 'resolution' && isNb3) {
      targetTool = 'upscale';
      this.upscaleResponse.set(res);
      this.upscaleSplitPct.set(50);
      this.upscaleZoom4x.set(false);
    } else {
      targetTool = 'generate';
      this.generateResponse.set(res);
      this.sessionId.set(null);
      this.compareWithTurn1.set(false);
      if (res.artifacts.length) {
        const firstArt = res.artifacts[0];
        this.turnHistory.set([
          {
            turnIndex: 1,
            prompt: res.text_output || `Gallery Item #${mediaId}`,
            runId: res.run_id,
            artifact: firstArt,
            latencyMs: res.latency_ms,
          },
        ]);
        this.activeTurnIdx.set(0);
        if (!isNb3 && firstArt.data_url) {
          this.referenceImages.set([
            {
              id: `gallery-${mediaId}`,
              role: 'reference',
              label: firstArt.label || `Gallery Item #${mediaId}`,
              mimeType: firstArt.mime_type || 'image/png',
              previewUrl: firstArt.data_url,
              dataBase64: firstArt.data_url,
              gcsUri: firstArt.gcs_uri || undefined,
            },
          ]);
        }
      }
    }

    this.activeParentMediaItemId.set(mediaId);
    const loadedFolderId = res.api_config_summary?.['folderId'];
    if (typeof loadedFolderId === 'number' && loadedFolderId > 0) {
      this.selectedSaveFolderId.set(loadedFolderId);
      const found = this.folderOptions().find(f => f.id === loadedFolderId);
      if (found) {
        this.selectedSaveFolderName.set(found.path);
      } else {
        this.loadWorkspaceFolders(loadedFolderId);
      }
    }

    this.savedRunMap.set({
      ...this.savedRunMap(),
      [res.run_id]: {
        mediaItemId: mediaId,
        folderId: typeof loadedFolderId === 'number' ? loadedFolderId : null,
        count: res.artifacts.length,
        message: `Loaded ${res.artifacts.length} asset(s) from Media Gallery (#${mediaId}).`,
        tool: targetTool,
      },
    });
    this.activeTool.set(targetTool);
  }

  ngOnDestroy(): void {
    this.stopElapsedTimer();
    if (this.resetAllConfirmTimer) {
      clearTimeout(this.resetAllConfirmTimer);
      this.resetAllConfirmTimer = null;
    }
  }

  @HostListener('document:keydown.escape')
  onEscapeKey(): void {
    if (this.lightboxSrc()) this.closeLightbox();
    if (this.folderMenuOpen()) this.folderMenuOpen.set(false);
    if (this.applyToLayersMenuOpen()) this.applyToLayersMenuOpen.set(false);
  }

  @HostListener('document:pointermove', ['$event'])
  onDocumentPointerMove(event: PointerEvent): void {
    if (!this.activeDragKind || !this.activeDragEl) return;
    this.updateSplitFromClientX(
      this.activeDragEl,
      this.activeDragKind,
      event.clientX,
    );
  }

  @HostListener('document:pointerup')
  @HostListener('document:pointercancel')
  onDocumentPointerUp(): void {
    this.activeDragKind = null;
    this.activeDragEl = null;
  }

  // Tool switching (non-destructive: every tool keeps its own images & results!)
  selectTool(tool: StudioTool): void {
    this.activeTool.set(tool);
    this.errorMessage.set(null);
    this.folderMenuOpen.set(false);
    this.applyToLayersMenuOpen.set(false);
  }

  toggleTheme(): void {
    this.labTheme.set(this.labTheme() === 'dark' ? 'light' : 'dark');
  }

  selectExactPreset(width: number, height: number): void {
    this.sizeMode.set('exact');
    this.exactWidth.set(width);
    this.exactHeight.set(height);
  }

  selectBrandSwatch(hex: string): void {
    this.enableHexColor.set(true);
    this.targetHex.set(hex);
  }

  private setPrimaryImageForTool(
    tool: StudioTool,
    img: LocalInputImage | null,
  ): void {
    if (tool === 'mask-edit') {
      this.maskBaseImage.set(img);
      this.resetMaskCanvas();
    } else if (tool === 'layers') {
      this.layersSourceImage.set(img);
    } else if (tool === 'upscale') {
      this.upscaleSourceImage.set(img);
    }
  }

  private setResponseForTool(
    tool: StudioTool,
    res: PaperVolcanoResponse | null,
  ): void {
    if (tool === 'generate') this.generateResponse.set(res);
    else if (tool === 'mask-edit') this.maskResponse.set(res);
    else if (tool === 'layers') this.layersResponse.set(res);
    else if (tool === 'upscale') this.upscaleResponse.set(res);
  }

  // Global 2-click Reset All (clears all 4 tabs; second click confirms to prevent accidental wipes)
  onResetAllClick(): void {
    if (!this.confirmResetAll()) {
      this.confirmResetAll.set(true);
      if (this.resetAllConfirmTimer) clearTimeout(this.resetAllConfirmTimer);
      if (isPlatformBrowser(this.platformId)) {
        this.resetAllConfirmTimer = setTimeout(() => {
          this.confirmResetAll.set(false);
          this.resetAllConfirmTimer = null;
        }, 4000);
      }
      return;
    }
    if (this.resetAllConfirmTimer) {
      clearTimeout(this.resetAllConfirmTimer);
      this.resetAllConfirmTimer = null;
    }
    this.confirmResetAll.set(false);
    this.resetAllSections();
  }

  resetAllSections(): void {
    const current = this.activeTool();
    for (const tab of [
      'generate',
      'mask-edit',
      'layers',
      'upscale',
    ] as StudioTool[]) {
      this.activeTool.set(tab);
      this.resetCurrentSection();
    }
    this.savedRunMap.set({});
    this.activeParentMediaItemId.set(null);
    this.folderMenuOpen.set(false);
    this.applyToLayersMenuOpen.set(false);
    this.activeTool.set(current);
  }

  // Non-destructive per-section reset (clears ONLY the active tab so other tabs stay safe)
  resetCurrentSection(): void {
    const tool = this.activeTool();
    this.errorMessage.set(null);

    if (tool === 'generate') {
      this.resetThread();
      this.referenceImages.set([]);
      this.prompt.set('');
      this.compareInputMode.set('off');
      this.clearMediaIdQueryParam();
    } else if (tool === 'mask-edit') {
      this.maskBaseImage.set(null);
      this.maskImage.set(null);
      this.maskResponse.set(null);
      this.resetMaskCanvas();
      this.maskStageMode.set('paint');
      this.maskSplitPct.set(50);
      this.maskSourceMode.set('file');
      this.maskIncludedLayerIndices.set({});
      this.maskLayerBackdrop.set('original');
      this.maskLayerPickerOpen.set(false);
      this.referenceImages.set([]);
      this.prompt.set('');
    } else if (tool === 'layers') {
      this.layersSourceImage.set(null);
      this.layersResponse.set(null);
      this.hiddenLayerIndices.set({});
      this.segSelectedIdx.set(0);
      this.layersStageMode.set('stacked');
      this.layersBackdrop.set('original');
      this.layerNamesInput.set('');
      this.objectNamesInput.set('');
      this.prompt.set('');
      this.cancelRenameLayer();
      if (this.maskSourceMode() === 'layers') {
        this.maskSourceMode.set('file');
        this.maskIncludedLayerIndices.set({});
        this.maskLayerPickerOpen.set(false);
      }
      if (this.upscaleSourceMode() === 'layers') {
        this.upscaleSourceMode.set('file');
        this.upscaleIncludedLayerIndices.set({});
        this.upscaleLayerPickerOpen.set(false);
      }
      this.clearMediaIdQueryParam();
    } else if (tool === 'upscale') {
      this.upscaleSourceImage.set(null);
      this.upscaleResponse.set(null);
      this.upscaleSplitPct.set(50);
      this.upscaleZoom4x.set(false);
      this.upscaleSourceMode.set('file');
      this.upscaleIncludedLayerIndices.set({});
      this.upscaleLayerBackdrop.set('original');
      this.upscaleLayerPickerOpen.set(false);
    }
  }

  private clearMediaIdQueryParam(): void {
    if (this.route.snapshot.queryParamMap.has('media_id')) {
      this.lastLoadedMediaId = null;
      void this.router.navigate([], {
        relativeTo: this.route,
        queryParams: {media_id: null},
        queryParamsHandling: 'merge',
        replaceUrl: true,
      });
    }
  }

  // Non-destructive 1-click workflow handoff (leaves current tab's layers/outputs untouched!)
  async handoffToTool(
    targetTool: StudioTool,
    explicitArtifact?: GeneratedArtifact | null,
  ): Promise<void> {
    // Dedicated layer-aware handoff into Mask Edit or Clean Upscale so users can keep toggling layers!
    if (
      (targetTool === 'upscale' || targetTool === 'mask-edit') &&
      this.activeTool() === 'layers' &&
      this.availableLayers().length > 0
    ) {
      if (explicitArtifact) {
        await this.soloToolLayer(targetTool, explicitArtifact.index);
      } else {
        await this.syncToolWithLayersTab(targetTool);
      }
      if (targetTool === 'mask-edit') {
        this.maskLayerPickerOpen.set(true);
        this.maskStageMode.set('paint');
      } else {
        this.upscaleLayerPickerOpen.set(true);
      }
      this.errorMessage.set(null);
      this.activeTool.set(targetTool);
      return;
    }

    let imgDataUrl: string | undefined;
    let imgGcsUri: string | undefined;
    let imgLabel = 'Studio Output';
    let imgMime = 'image/png';

    // If handing off from Layers Composite view without an explicit single layer,
    // flatten the currently visible stacked layers onto a real canvas PNG!
    if (
      !explicitArtifact &&
      this.activeTool() === 'layers' &&
      this.layersToolMode() === 'layers' &&
      this.layersStageMode() === 'stacked' &&
      (this.layersResponse()?.artifacts.length || 0) > 1
    ) {
      const visible = (this.layersResponse()?.artifacts || []).filter(
        a => this.isLayerVisible(a) && Boolean(a.data_url),
      );
      const flattened = await this.flattenArtifactsToDataUrl(
        visible,
        this.layersBackdrop(),
        this.layersBackdropColor(),
      );
      if (flattened) {
        imgDataUrl = flattened;
        imgLabel = 'Composite Layers';
      }
    }

    if (!imgDataUrl) {
      const art =
        explicitArtifact ||
        (this.activeTool() === 'generate'
          ? this.displayedGenerateArtifact()
          : this.activeTool() === 'layers' &&
              this.layersToolMode() === 'segmentation'
            ? this.activeSegArtifact()
            : this.primaryArtifact());
      if (!art || (!art.data_url && !art.gcs_uri)) return;
      imgDataUrl = art.data_url || undefined;
      imgGcsUri = art.gcs_uri || undefined;
      imgLabel = art.label || 'Studio Output';
      imgMime = art.mime_type || 'image/png';
    }

    const imgObj: LocalInputImage = {
      id: `handoff-${Date.now()}`,
      role: targetTool === 'mask-edit' ? 'base' : 'reference',
      label: imgLabel,
      mimeType: imgMime,
      previewUrl: imgDataUrl || '',
      dataBase64: imgDataUrl,
      gcsUri: imgGcsUri,
    };

    if (targetTool === 'generate') {
      this.referenceImages.set([imgObj]);
    } else {
      if (targetTool === 'upscale') {
        this.upscaleSourceMode.set('file');
        this.upscaleLayerPickerOpen.set(false);
      } else if (targetTool === 'mask-edit') {
        this.maskSourceMode.set('file');
        this.maskLayerPickerOpen.set(false);
      }
      this.setPrimaryImageForTool(targetTool, imgObj);
      // Clear only the TARGET tool's old output so the newly handed-off source shows clearly,
      // while NEVER touching the source tool's layers/response!
      this.setResponseForTool(targetTool, null);
    }

    this.errorMessage.set(null);
    this.activeTool.set(targetTool);
    if (targetTool === 'mask-edit') {
      this.maskStageMode.set('paint');
    }
  }

  private async flattenArtifactsToDataUrl(
    artifacts: GeneratedArtifact[],
    backdrop: LayerBackdropMode,
    customHex = '#1B365D',
  ): Promise<string | null> {
    if (!isPlatformBrowser(this.platformId)) return null;
    const drawList = artifacts.filter(a => Boolean(a.data_url));
    if (!drawList.length) return null;

    const loadImg = (src: string): Promise<HTMLImageElement> =>
      new Promise((resolve, reject) => {
        const im = new Image();
        im.onload = () => resolve(im);
        im.onerror = reject;
        im.src = src;
      });

    try {
      const loaded = await Promise.all(
        drawList.map(a => loadImg(a.data_url!)),
      );
      const w = loaded[0].naturalWidth || 1024;
      const h = loaded[0].naturalHeight || 1024;
      const canvas = document.createElement('canvas');
      canvas.width = w;
      canvas.height = h;
      const ctx = canvas.getContext('2d');
      if (!ctx) return null;

      if (backdrop === 'white') {
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(0, 0, w, h);
      } else if (backdrop === 'black') {
        ctx.fillStyle = '#000000';
        ctx.fillRect(0, 0, w, h);
      } else if (backdrop === 'custom') {
        ctx.fillStyle = customHex || '#1B365D';
        ctx.fillRect(0, 0, w, h);
      }

      for (const im of loaded) {
        ctx.drawImage(im, 0, 0, w, h);
      }
      return canvas.toDataURL('image/png');
    } catch {
      return null;
    }
  }

  // ==================== INLINE LAYER RENAMING (PERSISTS TO GALLERY) ====================
  startRenameLayer(art: GeneratedArtifact, event?: Event): void {
    event?.preventDefault();
    event?.stopPropagation();
    this.editingLayerIdx.set(art.index);
    this.editingLayerDraft.set(art.label);
  }

  cancelRenameLayer(): void {
    this.editingLayerIdx.set(null);
    this.editingLayerDraft.set('');
  }

  commitRenameLayer(art: GeneratedArtifact): void {
    if (this.editingLayerIdx() !== art.index) return;
    const trimmed = this.editingLayerDraft().trim();
    this.editingLayerIdx.set(null);
    this.editingLayerDraft.set('');
    if (!trimmed || trimmed === art.label) return;

    const cur = this.layersResponse();
    if (!cur) return;

    const updatedArtifacts = cur.artifacts.map(a =>
      a.index === art.index ? {...a, label: trimmed} : a,
    );
    const updatedResp: PaperVolcanoResponse = {
      ...cur,
      artifacts: updatedArtifacts,
    };
    this.layersResponse.set(updatedResp);

    if (this.upscaleSourceMode() === 'layers') {
      void this.rebuildToolCompositeFromLayers('upscale', false);
    }
    if (this.maskSourceMode() === 'layers') {
      void this.rebuildToolCompositeFromLayers('mask-edit', false);
    }

    const savedRec = this.savedRunMap()[cur.run_id];
    const allLabels = updatedArtifacts.map(a => a.label);
    this.isSyncingLabels.set(true);
    this.pvService
      .updateLayerLabels(cur.run_id, allLabels, savedRec?.mediaItemId ?? null)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => this.isSyncingLabels.set(false),
        error: () => this.isSyncingLabels.set(false),
      });
  }

  // ==================== SHARED LAYER SOURCE PICKER (MASK EDIT & CLEAN UPSCALE) ====================
  private activeLayerPickerTarget(): 'mask-edit' | 'upscale' {
    return this.activeTool() === 'mask-edit' ? 'mask-edit' : 'upscale';
  }

  toggleActiveLayerPicker(): void {
    const target = this.activeLayerPickerTarget();
    const openSig =
      target === 'mask-edit'
        ? this.maskLayerPickerOpen
        : this.upscaleLayerPickerOpen;
    const modeSig =
      target === 'mask-edit' ? this.maskSourceMode : this.upscaleSourceMode;
    const nextOpen = !openSig();
    openSig.set(nextOpen);
    if (
      nextOpen &&
      modeSig() !== 'layers' &&
      this.activeLayerPickerIncludedCount() === 0 &&
      this.availableLayers().length > 0
    ) {
      void this.syncToolWithLayersTab(target);
    }
  }

  async toggleActiveToolLayer(index: number): Promise<void> {
    const target = this.activeLayerPickerTarget();
    const idxSig =
      target === 'mask-edit'
        ? this.maskIncludedLayerIndices
        : this.upscaleIncludedLayerIndices;
    const modeSig =
      target === 'mask-edit' ? this.maskSourceMode : this.upscaleSourceMode;
    const next = {...idxSig()};
    next[index] = !next[index];
    idxSig.set(next);
    modeSig.set('layers');
    await this.rebuildToolCompositeFromLayers(target);
  }

  async soloActiveToolLayer(index: number): Promise<void> {
    await this.soloToolLayer(this.activeLayerPickerTarget(), index);
  }

  private async soloToolLayer(
    target: 'mask-edit' | 'upscale',
    index: number,
  ): Promise<void> {
    const layers = this.availableLayers();
    const targetLayer = layers.find(l => l.index === index);
    const next: Record<number, boolean> = {};
    for (const l of layers) {
      next[l.index] = l.index === index;
    }
    const idxSig =
      target === 'mask-edit'
        ? this.maskIncludedLayerIndices
        : this.upscaleIncludedLayerIndices;
    const bgSig =
      target === 'mask-edit'
        ? this.maskLayerBackdrop
        : this.upscaleLayerBackdrop;
    const modeSig =
      target === 'mask-edit' ? this.maskSourceMode : this.upscaleSourceMode;

    idxSig.set(next);
    bgSig.set(targetLayer?.is_background ? 'original' : 'transparent');
    modeSig.set('layers');
    await this.rebuildToolCompositeFromLayers(target);
  }

  async selectAllActiveToolLayers(): Promise<void> {
    const target = this.activeLayerPickerTarget();
    const next: Record<number, boolean> = {};
    for (const l of this.availableLayers()) {
      next[l.index] = true;
    }
    const idxSig =
      target === 'mask-edit'
        ? this.maskIncludedLayerIndices
        : this.upscaleIncludedLayerIndices;
    const bgSig =
      target === 'mask-edit'
        ? this.maskLayerBackdrop
        : this.upscaleLayerBackdrop;
    const modeSig =
      target === 'mask-edit' ? this.maskSourceMode : this.upscaleSourceMode;

    idxSig.set(next);
    bgSig.set('original');
    modeSig.set('layers');
    await this.rebuildToolCompositeFromLayers(target);
  }

  async syncActiveToolWithLayersTab(): Promise<void> {
    await this.syncToolWithLayersTab(this.activeLayerPickerTarget());
  }

  private async syncToolWithLayersTab(
    target: 'mask-edit' | 'upscale',
  ): Promise<void> {
    const layers = this.availableLayers();
    const next: Record<number, boolean> = {};
    for (const l of layers) {
      next[l.index] = this.isLayerVisible(l);
    }
    if (!Object.values(next).some(Boolean)) {
      for (const l of layers) next[l.index] = true;
    }
    const idxSig =
      target === 'mask-edit'
        ? this.maskIncludedLayerIndices
        : this.upscaleIncludedLayerIndices;
    const bgSig =
      target === 'mask-edit'
        ? this.maskLayerBackdrop
        : this.upscaleLayerBackdrop;
    const colorSig =
      target === 'mask-edit'
        ? this.maskLayerBackdropColor
        : this.upscaleLayerBackdropColor;
    const modeSig =
      target === 'mask-edit' ? this.maskSourceMode : this.upscaleSourceMode;

    bgSig.set(this.layersBackdrop());
    colorSig.set(this.layersBackdropColor());
    idxSig.set(next);
    modeSig.set('layers');
    await this.rebuildToolCompositeFromLayers(target);
  }

  async setActiveToolLayerBackdrop(bg: LayerBackdropMode): Promise<void> {
    const target = this.activeLayerPickerTarget();
    const bgSig =
      target === 'mask-edit'
        ? this.maskLayerBackdrop
        : this.upscaleLayerBackdrop;
    const modeSig =
      target === 'mask-edit' ? this.maskSourceMode : this.upscaleSourceMode;
    bgSig.set(bg);
    modeSig.set('layers');
    await this.rebuildToolCompositeFromLayers(target);
  }

  async setActiveToolLayerCustomColor(hex: string): Promise<void> {
    const target = this.activeLayerPickerTarget();
    const bgSig =
      target === 'mask-edit'
        ? this.maskLayerBackdrop
        : this.upscaleLayerBackdrop;
    const colorSig =
      target === 'mask-edit'
        ? this.maskLayerBackdropColor
        : this.upscaleLayerBackdropColor;
    const modeSig =
      target === 'mask-edit' ? this.maskSourceMode : this.upscaleSourceMode;
    colorSig.set(hex);
    bgSig.set('custom');
    modeSig.set('layers');
    await this.rebuildToolCompositeFromLayers(target);
  }

  private async rebuildToolCompositeFromLayers(
    target: 'mask-edit' | 'upscale',
    clearPreviousOutput = true,
  ): Promise<void> {
    const layers = this.availableLayers();
    const includedMap =
      target === 'mask-edit'
        ? this.maskIncludedLayerIndices()
        : this.upscaleIncludedLayerIndices();
    const selected = layers.filter(l => Boolean(includedMap[l.index]));
    if (!selected.length) {
      this.setPrimaryImageForTool(target, null);
      if (clearPreviousOutput) this.setResponseForTool(target, null);
      return;
    }

    const bg =
      target === 'mask-edit'
        ? this.maskLayerBackdrop()
        : this.upscaleLayerBackdrop();
    const customHex =
      target === 'mask-edit'
        ? this.maskLayerBackdropColor()
        : this.upscaleLayerBackdropColor();

    const labelSummary =
      selected.length === 1
        ? `Layer: ${selected[0].label}`
        : selected.length === layers.length
          ? `All ${layers.length} Layers`
          : `${selected.length} of ${layers.length} Layers (${selected.map(s => s.label).join(' + ')})`;

    let dataUrl: string | null = null;
    let gcsUri: string | undefined;
    if (selected.length === 1 && (bg === 'original' || bg === 'transparent')) {
      dataUrl = selected[0].data_url || null;
      gcsUri = selected[0].gcs_uri || undefined;
    } else {
      dataUrl = await this.flattenArtifactsToDataUrl(selected, bg, customHex);
    }

    if (!dataUrl && !gcsUri) return;

    const imgObj: LocalInputImage = {
      id: `${target}-layers-${Date.now()}`,
      role: 'base',
      label: labelSummary,
      mimeType: 'image/png',
      previewUrl: dataUrl || '',
      dataBase64: dataUrl || undefined,
      gcsUri,
    };

    if (target === 'mask-edit') {
      this.maskBaseImage.set(imgObj);
      if (clearPreviousOutput) {
        this.resetMaskCanvas();
        this.maskResponse.set(null);
        this.maskStageMode.set('paint');
      }
    } else {
      this.upscaleSourceImage.set(imgObj);
      if (clearPreviousOutput) {
        this.upscaleResponse.set(null);
      }
    }
  }

  // Layer visibility toggles & synced Backdrop (checkboxes always match what is rendered!)
  toggleLayerVisibility(index: number): void {
    const next = {...this.hiddenLayerIndices()};
    const willHide = !next[index];
    next[index] = willHide;
    this.hiddenLayerIndices.set(next);

    const art = this.layersResponse()?.artifacts.find(a => a.index === index);
    if (art?.is_background) {
      if (willHide && this.layersBackdrop() === 'original') {
        this.layersBackdrop.set('transparent');
      } else if (!willHide) {
        this.layersBackdrop.set('original');
      }
    }
  }

  selectLayersBackdrop(bg: LayerBackdropMode, customHex?: string): void {
    if (customHex) {
      this.layersBackdropColor.set(customHex);
    }
    this.layersBackdrop.set(bg);

    // Keep the Background layer checkbox visibly in sync with Backdrop selection
    const bgArt = this.layersResponse()?.artifacts.find(a => a.is_background);
    if (bgArt) {
      const next = {...this.hiddenLayerIndices()};
      next[bgArt.index] = bg !== 'original';
      this.hiddenLayerIndices.set(next);
    }
  }

  isLayerVisible(artifact: GeneratedArtifact): boolean {
    return !this.hiddenLayerIndices()[artifact.index];
  }

  // Pointer-draggable Split Curtain
  startSplitDrag(
    event: PointerEvent,
    kind: 'upscale' | 'compare' | 'mask',
  ): void {
    const target = event.currentTarget as HTMLElement | null;
    if (!target) return;
    event.preventDefault();
    this.activeDragKind = kind;
    this.activeDragEl = target;
    try {
      target.setPointerCapture(event.pointerId);
    } catch {
      // Ignore if unsupported
    }
    this.updateSplitFromClientX(target, kind, event.clientX);
  }

  private updateSplitFromClientX(
    box: HTMLElement,
    kind: 'upscale' | 'compare' | 'mask',
    clientX: number,
  ): void {
    const rect = box.getBoundingClientRect();
    if (rect.width <= 0) return;
    const pct = Math.max(
      0,
      Math.min(100, Math.round(((clientX - rect.left) / rect.width) * 100)),
    );
    if (kind === 'upscale') this.upscaleSplitPct.set(pct);
    else if (kind === 'compare') this.compareInputVal.set(pct);
    else if (kind === 'mask') this.maskSplitPct.set(pct);
  }

  // File Uploads & Media Gallery Picker
  onFileInputChange(
    event: Event,
    targetSlot: 'primary' | 'mask' | 'reference',
  ): void {
    const input = event.target as HTMLInputElement;
    const files = input.files;
    if (!files || !files.length) return;

    Array.from(files).forEach(file => {
      const reader = new FileReader();
      reader.onload = () => {
        const dataUrl = String(reader.result || '');
        const role: ImageRole =
          targetSlot === 'mask'
            ? 'mask'
            : targetSlot === 'reference'
              ? 'reference'
              : 'base';
        const imgObj: LocalInputImage = {
          id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
          role,
          label: file.name,
          mimeType: file.type || 'image/png',
          previewUrl: dataUrl,
          dataBase64: dataUrl,
        };
        if (targetSlot === 'primary') {
          if (this.activeTool() === 'upscale') {
            this.upscaleSourceMode.set('file');
            this.upscaleLayerPickerOpen.set(false);
          } else if (this.activeTool() === 'mask-edit') {
            this.maskSourceMode.set('file');
            this.maskLayerPickerOpen.set(false);
          }
          this.setPrimaryImageForTool(this.activeTool(), imgObj);
          this.setResponseForTool(this.activeTool(), null);
        } else if (targetSlot === 'mask') {
          this.maskImage.set(imgObj);
          this.maskPreviewDataUrl.set(dataUrl);
        } else {
          const cur = this.referenceImages();
          if (cur.length < 14) {
            this.referenceImages.set([...cur, imgObj]);
          }
        }
      };
      reader.readAsDataURL(file);
    });
    input.value = '';
  }

  openGalleryPicker(targetSlot: 'primary' | 'mask' | 'reference'): void {
    const dialogRef = this.dialog.open(ImageSelectorComponent, {
      width: '90vw',
      height: '80vh',
      maxWidth: '90vw',
      data: {
        mimeType: 'image/*',
        assetType: AssetTypeEnum.GENERIC_IMAGE,
        showFooter: true,
        maxSelection: 1,
      },
      panelClass: 'image-selector-dialog',
    });

    dialogRef
      .afterClosed()
      .subscribe((rawResult: Record<string, unknown> | unknown[] | null) => {
        const result = (
          Array.isArray(rawResult) ? rawResult[0] : rawResult
        ) as Record<string, unknown> | null;
        if (!result) return;

        let title = 'Gallery Image';
        let gcsUri = '';
        let previewUrl = '';

        if ('gcsUri' in result || 'originalFilename' in result) {
          title = String(
            result['originalFilename'] || result['title'] || 'Gallery Image',
          );
          gcsUri = String(result['gcsUri'] || '');
          previewUrl = String(
            result['presignedOriginalUrl'] || result['presignedUrl'] || '',
          );
        } else if ('mediaItem' in result && result['mediaItem']) {
          const item = result['mediaItem'] as Record<string, unknown>;
          const idx =
            typeof result['selectedIndex'] === 'number'
              ? result['selectedIndex']
              : 0;
          const gcsUris = Array.isArray(item['gcsUris'])
            ? (item['gcsUris'] as string[])
            : [];
          const presignedUrls = Array.isArray(item['presignedUrls'])
            ? (item['presignedUrls'] as string[])
            : [];
          const titles = Array.isArray(item['titles'])
            ? (item['titles'] as string[])
            : [];
          title = String(
            titles[idx] || item['prompt'] || item['title'] || 'Gallery Image',
          );
          gcsUri = String(gcsUris[idx] || gcsUris[0] || '');
          previewUrl = String(presignedUrls[idx] || presignedUrls[0] || '');
        } else {
          title = String(result['title'] || 'Gallery Image');
          gcsUri = String(result['gcs_uri'] || result['gcsUri'] || '');
          previewUrl = String(
            result['presigned_url'] ||
              result['presignedUrl'] ||
              result['url'] ||
              '',
          );
        }

        if (!gcsUri && !previewUrl) return;
        const imgObj: LocalInputImage = {
          id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
          role:
            targetSlot === 'mask'
              ? 'mask'
              : targetSlot === 'reference'
                ? 'reference'
                : 'base',
          label: title,
          mimeType: 'image/png',
          previewUrl: previewUrl || gcsUri,
          gcsUri: gcsUri.startsWith('gs://') ? gcsUri : undefined,
        };

        if (targetSlot === 'primary') {
          if (this.activeTool() === 'upscale') {
            this.upscaleSourceMode.set('file');
            this.upscaleLayerPickerOpen.set(false);
          } else if (this.activeTool() === 'mask-edit') {
            this.maskSourceMode.set('file');
            this.maskLayerPickerOpen.set(false);
          }
          this.setPrimaryImageForTool(this.activeTool(), imgObj);
          this.setResponseForTool(this.activeTool(), null);
        } else if (targetSlot === 'mask') {
          this.maskImage.set(imgObj);
          this.maskPreviewDataUrl.set(previewUrl || null);
        } else {
          const cur = this.referenceImages();
          if (cur.length < 14) {
            this.referenceImages.set([...cur, imgObj]);
          }
        }
      });
  }

  removePrimaryImage(): void {
    if (this.activeTool() === 'upscale') {
      this.upscaleSourceMode.set('file');
      this.upscaleIncludedLayerIndices.set({});
    } else if (this.activeTool() === 'mask-edit') {
      this.maskSourceMode.set('file');
      this.maskIncludedLayerIndices.set({});
    }
    this.setPrimaryImageForTool(this.activeTool(), null);
  }

  removeMaskImage(): void {
    this.maskImage.set(null);
    this.resetMaskCanvas();
  }

  removeReferenceImage(id: string): void {
    this.referenceImages.set(this.referenceImages().filter(i => i.id !== id));
  }

  // ==================== BINARY MASK BRUSH CANVAS ====================
  onMaskBaseLoaded(): void {
    if (!isPlatformBrowser(this.platformId)) return;
    const img = this.maskBaseImgRef?.nativeElement;
    const canvas = this.maskCanvasRef?.nativeElement;
    if (!img || !canvas) return;
    const w = img.naturalWidth || img.clientWidth || 1024;
    const h = img.naturalHeight || img.clientHeight || 768;
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }
    this.redrawMaskOverlay();
  }

  onMaskPointerDown(event: PointerEvent): void {
    const canvas = this.maskCanvasRef?.nativeElement;
    if (!canvas) return;
    event.preventDefault();
    try {
      canvas.setPointerCapture(event.pointerId);
    } catch {
      // Ignore if unsupported
    }
    const pt = this.canvasPointFromEvent(canvas, event);
    const scaleFactor =
      canvas.width / Math.max(1, canvas.getBoundingClientRect().width);
    this.isPaintingMask = true;
    this.maskStrokes.push({
      size: Math.max(8, Math.round(this.maskBrushSize() * scaleFactor)),
      points: [pt],
    });
    this.maskImage.set(null);
    this.redrawMaskOverlay();
  }

  onMaskPointerMove(event: PointerEvent): void {
    if (!this.isPaintingMask) return;
    const canvas = this.maskCanvasRef?.nativeElement;
    if (!canvas || !this.maskStrokes.length) return;
    this.maskStrokes[this.maskStrokes.length - 1].points.push(
      this.canvasPointFromEvent(canvas, event),
    );
    this.redrawMaskOverlay();
  }

  onMaskPointerUp(): void {
    if (!this.isPaintingMask) return;
    this.isPaintingMask = false;
    this.maskPreviewDataUrl.set(this.exportBinaryMaskDataUrl());
  }

  undoMaskStroke(): void {
    if (!this.maskStrokes.length) return;
    this.maskStrokes.pop();
    this.redrawMaskOverlay();
    this.maskPreviewDataUrl.set(this.exportBinaryMaskDataUrl());
  }

  invertMask(): void {
    this.maskInverted = !this.maskInverted;
    this.redrawMaskOverlay();
    this.maskPreviewDataUrl.set(this.exportBinaryMaskDataUrl());
  }

  resetMaskCanvas(): void {
    this.maskStrokes = [];
    this.maskInverted = false;
    this.maskPreviewDataUrl.set(null);
    const canvas = this.maskCanvasRef?.nativeElement;
    if (canvas) {
      const ctx = canvas.getContext('2d');
      ctx?.clearRect(0, 0, canvas.width, canvas.height);
    }
  }

  private canvasPointFromEvent(
    canvas: HTMLCanvasElement,
    event: PointerEvent,
  ): {x: number; y: number} {
    const rect = canvas.getBoundingClientRect();
    return {
      x: ((event.clientX - rect.left) / Math.max(1, rect.width)) * canvas.width,
      y: ((event.clientY - rect.top) / Math.max(1, rect.height)) * canvas.height,
    };
  }

  setMaskOverlayColor(color: 'cyan' | 'magenta' | 'lime' | 'white'): void {
    this.maskOverlayColor.set(color);
    this.redrawMaskOverlay();
  }

  private redrawMaskOverlay(): void {
    const canvas = this.maskCanvasRef?.nativeElement;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    if (!this.maskStrokes.length && !this.maskInverted) return;

    const palette: Record<
      'cyan' | 'magenta' | 'lime' | 'white',
      {tint: string; stripe: string; shadow: string}
    > = {
      cyan: {
        tint: 'rgba(6, 182, 212, 0.36)',
        stripe: 'rgba(34, 211, 238, 0.92)',
        shadow: 'rgba(8, 47, 73, 0.55)',
      },
      magenta: {
        tint: 'rgba(236, 72, 153, 0.38)',
        stripe: 'rgba(244, 114, 182, 0.92)',
        shadow: 'rgba(80, 7, 36, 0.55)',
      },
      lime: {
        tint: 'rgba(34, 197, 94, 0.36)',
        stripe: 'rgba(74, 222, 128, 0.92)',
        shadow: 'rgba(5, 46, 22, 0.55)',
      },
      white: {
        tint: 'rgba(255, 255, 255, 0.34)',
        stripe: 'rgba(255, 255, 255, 0.94)',
        shadow: 'rgba(15, 23, 42, 0.65)',
      },
    };
    const colors = palette[this.maskOverlayColor()];

    // 1. Build solid mask silhouette offscreen
    const off = document.createElement('canvas');
    off.width = canvas.width;
    off.height = canvas.height;
    const octx = off.getContext('2d');
    if (!octx) return;

    if (this.maskInverted) {
      octx.fillStyle = '#ffffff';
      octx.fillRect(0, 0, off.width, off.height);
      octx.globalCompositeOperation = 'destination-out';
      this.drawStrokes(octx, '#ffffff');
    } else {
      this.drawStrokes(octx, '#ffffff');
    }

    // 2. Build a crisp diagonal hatch tile scaled to the canvas so strokes pop on ANY photo color
    const step = Math.max(12, Math.round(canvas.width / 64));
    const tile = document.createElement('canvas');
    tile.width = step;
    tile.height = step;
    const tctx = tile.getContext('2d');
    if (tctx) {
      tctx.fillStyle = colors.tint;
      tctx.fillRect(0, 0, step, step);
      tctx.lineWidth = Math.max(1.5, step / 7);
      // Dark shadow hairline for contrast over bright areas
      tctx.strokeStyle = colors.shadow;
      tctx.beginPath();
      tctx.moveTo(-step / 2 + 1.5, step + 1.5);
      tctx.lineTo(step + 1.5, -step / 2 + 1.5);
      tctx.moveTo(step / 2 + 1.5, step + 1.5);
      tctx.lineTo(step * 1.5 + 1.5, 1.5);
      tctx.stroke();
      // Bright primary hatch line
      tctx.strokeStyle = colors.stripe;
      tctx.beginPath();
      tctx.moveTo(-step / 2, step);
      tctx.lineTo(step, -step / 2);
      tctx.moveTo(step / 2, step);
      tctx.lineTo(step * 1.5, 0);
      tctx.stroke();
    }

    // 3. Clip hatch fill strictly inside the painted mask silhouette
    octx.globalCompositeOperation = 'source-in';
    const pattern = octx.createPattern(tile, 'repeat');
    octx.fillStyle = pattern || colors.tint;
    octx.fillRect(0, 0, off.width, off.height);

    ctx.drawImage(off, 0, 0);
  }

  private drawStrokes(ctx: CanvasRenderingContext2D, strokeStyle: string): void {
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.strokeStyle = strokeStyle;
    ctx.fillStyle = strokeStyle;

    for (const stroke of this.maskStrokes) {
      ctx.lineWidth = stroke.size;
      if (stroke.points.length === 1) {
        ctx.beginPath();
        ctx.arc(
          stroke.points[0].x,
          stroke.points[0].y,
          stroke.size / 2,
          0,
          Math.PI * 2,
        );
        ctx.fill();
      } else if (stroke.points.length > 1) {
        ctx.beginPath();
        ctx.moveTo(stroke.points[0].x, stroke.points[0].y);
        for (let i = 1; i < stroke.points.length; i++) {
          ctx.lineTo(stroke.points[i].x, stroke.points[i].y);
        }
        ctx.stroke();
      }
    }
  }

  private exportBinaryMaskDataUrl(): string | null {
    if (this.maskImage()?.dataBase64) {
      return this.maskImage()!.dataBase64!;
    }
    const canvas = this.maskCanvasRef?.nativeElement;
    if (!canvas || (!this.maskStrokes.length && !this.maskInverted)) {
      return null;
    }
    const bin = document.createElement('canvas');
    bin.width = canvas.width;
    bin.height = canvas.height;
    const bctx = bin.getContext('2d');
    if (!bctx) return null;

    if (this.maskInverted) {
      bctx.fillStyle = '#ffffff';
      bctx.fillRect(0, 0, bin.width, bin.height);
      this.drawStrokes(bctx, '#000000');
    } else {
      bctx.fillStyle = '#000000';
      bctx.fillRect(0, 0, bin.width, bin.height);
      this.drawStrokes(bctx, '#ffffff');
    }
    return bin.toDataURL('image/png');
  }

  // ==================== EXECUTION ENGINE ====================
  resetThread(): void {
    const sid = this.sessionId();
    if (sid) {
      this.pvService
        .resetSession(sid)
        .pipe(takeUntilDestroyed(this.destroyRef))
        .subscribe({error: () => {}});
    }
    this.sessionId.set(null);
    this.turnHistory.set([]);
    this.activeTurnIdx.set(0);
    this.compareWithTurn1.set(false);
    this.generateResponse.set(null);
    this.errorMessage.set(null);
  }

  runExecution(): void {
    if (this.isGenerating()) return;

    const tool = this.activeTool();
    const images: InputImagePayload[] = [];
    let backendMode: FeatureMode = 'multiturn';

    if (tool === 'generate') {
      if (!this.prompt().trim()) {
        this.errorMessage.set('Enter a prompt to generate or refine.');
        return;
      }
      backendMode = 'multiturn';
      for (const ref of this.referenceImages()) {
        images.push({
          data_base64: ref.dataBase64,
          gcs_uri: ref.gcsUri,
          mime_type: ref.mimeType,
          role: 'reference',
          label: ref.label,
        });
      }
    } else if (tool === 'mask-edit') {
      backendMode = 'mask-edit';
      const base = this.maskBaseImage();
      if (!base) {
        this.errorMessage.set(
          'Upload or select a Base Image first, then paint or upload a mask.',
        );
        return;
      }
      if (!this.prompt().trim()) {
        this.errorMessage.set('Describe what should replace the masked region.');
        return;
      }
      images.push({
        data_base64: base.dataBase64,
        gcs_uri: base.gcsUri,
        mime_type: base.mimeType,
        role: 'base',
        label: base.label,
      });
      const binaryMaskB64 = this.exportBinaryMaskDataUrl();
      const uploadedMask = this.maskImage();
      if (binaryMaskB64) {
        images.push({
          data_base64: binaryMaskB64,
          mime_type: 'image/png',
          role: 'mask',
          label: 'binary_mask.png',
        });
      } else if (uploadedMask?.gcsUri) {
        images.push({
          gcs_uri: uploadedMask.gcsUri,
          mime_type: uploadedMask.mimeType,
          role: 'mask',
          label: uploadedMask.label,
        });
      } else {
        this.errorMessage.set(
          'Paint a mask directly on the image (or upload a binary mask PNG) before applying.',
        );
        return;
      }
      for (const ref of this.referenceImages()) {
        images.push({
          data_base64: ref.dataBase64,
          gcs_uri: ref.gcsUri,
          mime_type: ref.mimeType,
          role: 'reference',
          label: ref.label,
        });
      }
    } else if (tool === 'layers') {
      backendMode = this.layersToolMode();
      const src = this.layersSourceImage();
      if (!src) {
        this.errorMessage.set('Upload or pick a source image first.');
        return;
      }
      images.push({
        data_base64: src.dataBase64,
        gcs_uri: src.gcsUri,
        mime_type: src.mimeType,
        role: 'base',
        label: src.label,
      });
    } else if (tool === 'upscale') {
      backendMode = 'resolution';
      const src = this.upscaleSourceImage();
      if (!src) {
        this.errorMessage.set('Upload or pick an image to upscale.');
        return;
      }
      images.push({
        data_base64: src.dataBase64,
        gcs_uri: src.gcsUri,
        mime_type: src.mimeType,
        role: 'base',
        label: src.label,
      });
    }

    const parsedLayers = this.layerNamesInput()
      .split(',')
      .map(s => s.trim())
      .filter(Boolean);
    const parsedObjects = this.objectNamesInput()
      .split(',')
      .map(s => s.trim())
      .filter(Boolean);

    const isExact = tool === 'generate' && this.sizeMode() === 'exact';
    const resolvedSize =
      tool === 'upscale'
        ? this.upscaleTarget()
        : isExact
          ? `${this.exactWidth()}x${this.exactHeight()}`
          : this.sizeMode() === 'exact'
            ? '1K'
            : this.sizeMode();

    const bgOption: BackgroundOption | null =
      tool === 'generate' && this.transparentBg()
        ? 'TRANSPARENT'
        : backendMode === 'segmentation'
          ? 'TRANSPARENT'
          : null;

    const payload: PaperVolcanoRequest = {
      mode: backendMode,
      prompt: tool === 'upscale' ? '' : this.prompt().trim(),
      images,
      aspect_ratio: isExact || tool === 'upscale' ? null : this.aspectRatio(),
      image_size: resolvedSize,
      thinking_level: this.thinkingLevel(),
      include_thoughts: true,
      background: bgOption,
      task: tool === 'upscale' ? 'UPSCALE' : null,
      target_hex:
        tool === 'generate' && this.enableHexColor() ? this.targetHex() : null,
      layer_names:
        backendMode === 'layers' && parsedLayers.length ? parsedLayers : null,
      object_names:
        backendMode === 'segmentation' && parsedObjects.length
          ? parsedObjects
          : null,
      source_url:
        tool === 'generate' && this.enableGrounding() && this.sourceUrl().trim()
          ? this.sourceUrl().trim()
          : null,
      enable_web_search:
        tool === 'generate' && this.enableGrounding()
          ? this.enableWebSearch()
          : false,
      enable_image_search:
        tool === 'generate' && this.enableGrounding()
          ? this.enableImageSearch()
          : false,
      prominent_people: this.blockProminentPeople()
        ? 'BLOCK_PROMINENT_PEOPLE'
        : null,
      session_id: tool === 'generate' ? this.sessionId() : null,
    };

    this.errorMessage.set(null);
    if (this.route.snapshot.queryParamMap.has('media_id')) {
      this.lastLoadedMediaId = null;
      void this.router.navigate([], {
        relativeTo: this.route,
        queryParams: {media_id: null},
        queryParamsHandling: 'merge',
        replaceUrl: true,
      });
    }
    this.isGenerating.set(true);
    this.startElapsedTimer();

    this.pvService
      .generate(payload)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: res => {
          this.stopElapsedTimer();
          this.isGenerating.set(false);
          this.setResponseForTool(tool, res);
          this.handlePostRun(tool, res);
        },
        error: (err: HttpErrorResponse | Error) => {
          this.stopElapsedTimer();
          this.isGenerating.set(false);
          const detail =
            err instanceof HttpErrorResponse
              ? err.error?.detail || err.message
              : err.message;
          this.errorMessage.set(
            detail || 'Nano Banana 3 generation failed. Check backend logs.',
          );
        },
      });
  }

  private handlePostRun(tool: StudioTool, res: PaperVolcanoResponse): void {
    if (tool === 'generate' && res.artifacts.length) {
      if (res.session_id) this.sessionId.set(res.session_id);
      const imgCfg = res.api_config_summary?.['imageConfig'] as
        | Record<string, unknown>
        | undefined;
      const hasTransparentBg =
        res.mode === 'transparency' || imgCfg?.['background'] === 'TRANSPARENT';
      const entry: TurnEntry = {
        turnIndex: res.turn_index || this.turnHistory().length + 1,
        prompt: this.prompt().trim(),
        runId: res.run_id,
        artifact: res.artifacts[0],
        latencyMs: res.latency_ms,
        hasTransparentBg,
      };
      const updated = [...this.turnHistory(), entry];
      this.turnHistory.set(updated);
      this.activeTurnIdx.set(updated.length - 1);
      this.prompt.set('');
    } else if (tool === 'mask-edit' && res.artifacts.length) {
      this.maskStageMode.set('wipe');
      this.maskSplitPct.set(50);
    } else if (tool === 'layers') {
      this.hiddenLayerIndices.set({});
      this.segSelectedIdx.set(0);
      this.layersStageMode.set(res.artifacts.length > 1 ? 'stacked' : 'exploded');
      if (this.upscaleSourceMode() === 'layers') {
        this.upscaleIncludedLayerIndices.set({});
      }
      if (this.maskSourceMode() === 'layers') {
        this.maskIncludedLayerIndices.set({});
      }
    } else if (tool === 'upscale') {
      this.upscaleSplitPct.set(50);
      this.upscaleZoom4x.set(false);
    }
  }

  // ==================== FOLDER PICKER & APPLY TO LAYERS ====================
  loadWorkspaceFolders(selectFolderId?: number | null): void {
    const wsId = this.workspaceStateService.getActiveWorkspaceId() || 1;
    this.folderService
      .getFolderTree(wsId)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: tree => {
          const flat: Array<{
            id: number;
            name: string;
            depth: number;
            path: string;
          }> = [];
          const walk = (
            nodes: FolderTreeNode[],
            depth: number,
            prefix: string,
          ) => {
            for (const n of nodes || []) {
              const path = prefix ? `${prefix} / ${n.name}` : n.name;
              flat.push({id: n.id, name: n.name, depth, path});
              if (n.children?.length) {
                walk(n.children, depth + 1, path);
              }
            }
          };
          walk(tree, 0, '');
          this.folderOptions.set(flat);

          const targetId =
            selectFolderId !== undefined
              ? selectFolderId
              : this.selectedSaveFolderId();
          if (targetId) {
            const match = flat.find(f => f.id === targetId);
            if (match) {
              this.selectedSaveFolderId.set(match.id);
              this.selectedSaveFolderName.set(match.path);
            }
          }
        },
        error: () => {},
      });
  }

  toggleFolderMenu(): void {
    const next = !this.folderMenuOpen();
    this.applyToLayersMenuOpen.set(false);
    this.folderMenuOpen.set(next);
    if (next) {
      this.loadWorkspaceFolders();
    }
  }

  selectSaveFolder(folderId: number | null, label: string): void {
    this.selectedSaveFolderId.set(folderId);
    this.selectedSaveFolderName.set(label);
    this.folderMenuOpen.set(false);
  }

  createAndSelectSaveFolder(): void {
    const name = this.newFolderName().trim();
    if (!name || this.isCreatingFolder()) return;
    const wsId = this.workspaceStateService.getActiveWorkspaceId() || 1;
    const parentId = this.selectedSaveFolderId();
    this.isCreatingFolder.set(true);
    this.errorMessage.set(null);

    this.folderService
      .createFolder({
        name,
        workspaceId: wsId,
        parentId: parentId ?? null,
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: created => {
          this.isCreatingFolder.set(false);
          this.newFolderName.set('');
          this.selectedSaveFolderId.set(created.id);
          const parentPath =
            parentId && this.selectedSaveFolderName() !== 'All Media'
              ? `${this.selectedSaveFolderName()} / ${created.name}`
              : created.name;
          this.selectedSaveFolderName.set(parentPath);
          this.loadWorkspaceFolders(created.id);
          this.folderMenuOpen.set(false);
        },
        error: (err: HttpErrorResponse | Error) => {
          this.isCreatingFolder.set(false);
          const detail =
            err instanceof HttpErrorResponse
              ? err.error?.detail || err.message
              : err.message;
          this.errorMessage.set(detail || 'Could not create folder.');
        },
      });
  }

  toggleApplyToLayersMenu(): void {
    this.folderMenuOpen.set(false);
    this.applyToLayersMenuOpen.set(!this.applyToLayersMenuOpen());
  }

  applyCurrentOutputToLayers(strategy: 'add' | 'replace'): void {
    const layersRes = this.layersResponse();
    const activeRunId = this.activeRunId();
    const activeArt =
      this.activeTool() === 'generate'
        ? this.displayedGenerateArtifact()
        : this.primaryArtifact();

    if (!layersRes || !activeRunId || !activeArt || this.isApplyingToLayers()) {
      return;
    }

    this.applyToLayersMenuOpen.set(false);
    this.errorMessage.set(null);
    this.isApplyingToLayers.set(true);

    // Preserve Gallery parent lineage before replacing layersResponse with the composed v2 run
    const existingSavedParent =
      this.savedRunMap()[layersRes.run_id]?.mediaItemId ||
      this.activeParentMediaItemId();
    if (existingSavedParent) {
      this.activeParentMediaItemId.set(existingSavedParent);
    }

    const existingLayers = layersRes.artifacts;
    const editedIndices = new Set<number>();
    if (
      this.activeTool() === 'mask-edit' &&
      this.maskSourceMode() === 'layers'
    ) {
      const inc = this.maskIncludedLayerIndices();
      for (const l of existingLayers) {
        if (inc[l.index]) editedIndices.add(l.index);
      }
    }

    const editedLayersList = existingLayers.filter(l =>
      editedIndices.has(l.index),
    );
    const editedIncludedBg = editedLayersList.some(l => l.is_background);
    const newLabel =
      editedLayersList.length > 0
        ? `${editedLayersList.map(l => l.label).join(' + ')} (Edited)`
        : this.activeTool() === 'mask-edit'
          ? 'Mask Edit Layer'
          : 'Generated Layer';

    const newLayerSpec: ComposeLayerSource = {
      run_id: activeRunId,
      artifact_index: activeArt.index,
      label: newLabel,
      is_background: editedIncludedBg,
    };

    const composeList: ComposeLayerSource[] = [];
    const hideAfterCompose: Record<number, boolean> = {};

    if (strategy === 'replace' && editedIndices.size > 0) {
      let inserted = false;
      for (const l of existingLayers) {
        if (editedIndices.has(l.index)) {
          if (!inserted) {
            composeList.push(newLayerSpec);
            inserted = true;
          }
        } else {
          composeList.push({
            run_id: layersRes.run_id,
            artifact_index: l.index,
            label: l.label,
            is_background: l.is_background,
          });
        }
      }
      if (!inserted) composeList.push(newLayerSpec);
    } else {
      // 'add': insert right after the highest edited layer so untouched foreground layers
      // (like brand typography) remain on top, and auto-hide the old edited layers for A/B toggle.
      let insertAfterPos = existingLayers.length - 1;
      if (editedIndices.size > 0) {
        existingLayers.forEach((l, pos) => {
          if (editedIndices.has(l.index)) insertAfterPos = pos;
        });
      }
      existingLayers.forEach((l, pos) => {
        const nextIdx = composeList.length;
        composeList.push({
          run_id: layersRes.run_id,
          artifact_index: l.index,
          label: l.label,
          is_background: l.is_background,
        });
        if (
          this.hiddenLayerIndices()[l.index] ||
          editedIndices.has(l.index) ||
          (editedIncludedBg && l.is_background)
        ) {
          hideAfterCompose[nextIdx] = true;
        }
        if (pos === insertAfterPos) {
          composeList.push(newLayerSpec);
        }
      });
    }

    this.pvService
      .composeLayersRun({
        layers: composeList,
        prompt:
          this.prompt().trim() ||
          layersRes.text_output ||
          'Updated Layer Stack',
        aspect_ratio: this.aspectRatio(),
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: composed => {
          this.isApplyingToLayers.set(false);
          this.layersResponse.set(composed);
          this.layersToolMode.set('layers');
          this.layersStageMode.set('stacked');
          this.layersBackdrop.set('original');
          this.hiddenLayerIndices.set(hideAfterCompose);
          this.activeTool.set('layers');
        },
        error: (err: HttpErrorResponse | Error) => {
          this.isApplyingToLayers.set(false);
          const detail =
            err instanceof HttpErrorResponse
              ? err.error?.detail || err.message
              : err.message;
          this.errorMessage.set(
            detail || 'Could not apply output back to Layers.',
          );
        },
      });
  }

  private resolveParentMediaItemIdForSave(tool: StudioTool): number | null {
    const layersRunId = this.layersResponse()?.run_id;
    const layersSavedId = layersRunId
      ? this.savedRunMap()[layersRunId]?.mediaItemId || null
      : null;

    if (tool === 'mask-edit' && this.maskSourceMode() === 'layers') {
      return layersSavedId || this.activeParentMediaItemId();
    }
    if (tool === 'upscale' && this.upscaleSourceMode() === 'layers') {
      return layersSavedId || this.activeParentMediaItemId();
    }
    if (tool === 'layers') {
      return this.activeParentMediaItemId();
    }
    if (tool === 'generate' && this.turnHistory().length > 1) {
      const firstRunId = this.turnHistory()[0]?.runId;
      return (
        (firstRunId && this.savedRunMap()[firstRunId]?.mediaItemId) ||
        this.activeParentMediaItemId()
      );
    }
    return this.activeParentMediaItemId();
  }

  // ==================== GALLERY SAVE (IDEMPOTENT) & DOWNLOAD ====================
  saveCurrentRunToGallery(artifactIndex?: number): void {
    const runId = this.activeRunId();
    if (!runId || this.isSavingToGallery()) return;
    if (artifactIndex === undefined && this.savedRunMap()[runId]) {
      return; // Already saved — prevent duplicate clicks
    }

    this.folderMenuOpen.set(false);
    this.applyToLayersMenuOpen.set(false);
    this.isSavingToGallery.set(true);
    this.errorMessage.set(null);

    const toolAtSave = this.activeTool();
    const activeToolLabel =
      this.studioTools.find(t => t.id === toolAtSave)?.label ||
      'Nano Banana 3';
    const targetFolderId = this.selectedSaveFolderId();
    const targetFolderName = this.selectedSaveFolderName();
    const parentMediaId = this.resolveParentMediaItemIdForSave(toolAtSave);

    this.pvService
      .saveToGallery({
        run_id: runId,
        workspace_id: this.workspaceStateService.getActiveWorkspaceId(),
        folder_id: targetFolderId,
        parent_media_item_id: parentMediaId,
        title: `Nano Banana 3 · ${activeToolLabel}`,
        artifact_indices:
          artifactIndex !== undefined ? [artifactIndex] : undefined,
        prompt:
          this.activeTurnEntry()?.prompt ||
          this.prompt().trim() ||
          `Nano Banana 3 · ${activeToolLabel}`,
        mode: this.lastResponse()?.mode || toolAtSave,
        layer_labels:
          toolAtSave === 'layers'
            ? (this.layersResponse()?.artifacts || []).map(a => a.label)
            : undefined,
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: saved => {
          this.isSavingToGallery.set(false);
          if (artifactIndex === undefined) {
            const folderSuffix =
              saved.folder_id && targetFolderName !== 'All Media'
                ? ` in "${targetFolderName}"`
                : '';
            this.savedRunMap.set({
              ...this.savedRunMap(),
              [runId]: {
                mediaItemId: saved.media_item_id || null,
                folderId: saved.folder_id ?? targetFolderId,
                folderName: saved.folder_id ? targetFolderName : null,
                count: saved.saved_count,
                message: `${saved.message.replace(/\.$/, '')}${folderSuffix}.`,
                tool: toolAtSave,
              },
            });
            if (toolAtSave === 'layers' && saved.media_item_id) {
              this.activeParentMediaItemId.set(saved.media_item_id);
            }
          }
        },
        error: (err: HttpErrorResponse | Error) => {
          this.isSavingToGallery.set(false);
          const detail =
            err instanceof HttpErrorResponse
              ? err.error?.detail || err.message
              : err.message;
          this.errorMessage.set(
            detail || 'Could not save outputs to Media Gallery.',
          );
        },
      });
  }

  downloadCurrentOutput(activeArt: GeneratedArtifact): void {
    const runId = this.activeRunId();
    if (!runId) return;
    if (this.activeArtifactCount() > 1) {
      this.downloadRunZip(runId);
    } else {
      this.downloadArtifactFile(runId, activeArt);
    }
  }

  downloadRunZip(runId: string): void {
    if (!isPlatformBrowser(this.platformId)) return;
    this.pvService
      .downloadRunZip(runId)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: blob => {
          const url = URL.createObjectURL(blob);
          const a = document.createElement('a');
          a.href = url;
          a.download = `nano_banana_3_${this.activeTool()}_${runId}.zip`;
          document.body.appendChild(a);
          a.click();
          document.body.removeChild(a);
          URL.revokeObjectURL(url);
        },
        error: (err: HttpErrorResponse | Error) => {
          const detail =
            err instanceof HttpErrorResponse
              ? err.error?.detail || err.message
              : err.message;
          this.errorMessage.set(detail || 'Could not download ZIP archive.');
        },
      });
  }

  downloadArtifactFile(runId: string, artifact: GeneratedArtifact): void {
    if (!isPlatformBrowser(this.platformId)) return;
    this.pvService
      .downloadArtifact(runId, artifact.index)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: blob => {
          const url = URL.createObjectURL(blob);
          const a = document.createElement('a');
          a.href = url;
          const safeLabel = artifact.label
            .toLowerCase()
            .replace(/[^a-z0-9]+/g, '_');
          a.download = `nano_banana_3_${safeLabel}_${runId}.png`;
          document.body.appendChild(a);
          a.click();
          document.body.removeChild(a);
          URL.revokeObjectURL(url);
        },
        error: () => {
          if (artifact.data_url) {
            const a = document.createElement('a');
            a.href = artifact.data_url;
            a.download = `nano_banana_3_${artifact.index + 1}.png`;
            a.click();
          }
        },
      });
  }

  openLightbox(src: string | null | undefined, caption: string): void {
    if (!src) return;
    this.lightboxSrc.set(src);
    this.lightboxCaption.set(caption);
  }

  closeLightbox(): void {
    this.lightboxSrc.set(null);
    this.lightboxCaption.set('');
  }

  formatBytes(bytes: number | null | undefined): string {
    if (!bytes) return '';
    if (bytes >= 1024 * 1024) {
      return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
    }
    return `${Math.round(bytes / 1024)} KB`;
  }

  formatLatency(ms: number | null | undefined): string {
    if (!ms) return '';
    return `${(ms / 1000).toFixed(1)}s`;
  }

  private startElapsedTimer(): void {
    this.stopElapsedTimer();
    this.elapsedSeconds.set(0);
    if (!isPlatformBrowser(this.platformId)) return;
    this.elapsedTimer = setInterval(() => {
      this.elapsedSeconds.set(this.elapsedSeconds() + 1);
    }, 1000);
  }

  private stopElapsedTimer(): void {
    if (this.elapsedTimer) {
      clearInterval(this.elapsedTimer);
      this.elapsedTimer = null;
    }
  }
}
