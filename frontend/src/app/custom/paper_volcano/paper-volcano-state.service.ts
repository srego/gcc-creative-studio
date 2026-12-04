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

import {Injectable, signal} from '@angular/core';
import {
  GeneratedArtifact,
  LocalInputImage,
  PaperVolcanoResponse,
  StudioTool,
  ThinkingLevel,
} from './paper-volcano.models';

export interface TurnEntry {
  turnIndex: number;
  prompt: string;
  runId: string;
  artifact: GeneratedArtifact;
  latencyMs: number;
  hasTransparentBg?: boolean;
}

export interface SavedRunRecord {
  mediaItemId: number | null;
  folderId?: number | null;
  folderName?: string | null;
  count: number;
  message: string;
  tool: StudioTool;
}

export type LayerBackdropMode =
  | 'original'
  | 'transparent'
  | 'white'
  | 'black'
  | 'custom';

export type TransparentPreviewBackdrop =
  | 'transparent'
  | 'white'
  | 'black'
  | 'custom';

/**
 * Root-scoped singleton store so navigating to Media Gallery (or any other
 * Creative Studio view) and returning NEVER discards generated layers, masks,
 * multi-turn threads, or upscales.
 */
@Injectable({
  providedIn: 'root',
})
export class PaperVolcanoStateService {
  readonly activeTool = signal<StudioTool>('generate');
  readonly labTheme = signal<'dark' | 'light'>('dark');

  // Prompt & settings
  readonly prompt = signal<string>('');
  readonly aspectRatio = signal<string>('16:9');
  readonly sizeMode = signal<'1K' | '2K' | '4K' | '8K' | 'exact'>('1K');
  readonly exactWidth = signal<number>(1920);
  readonly exactHeight = signal<number>(640);
  readonly thinkingLevel = signal<ThinkingLevel>('HIGH');
  readonly transparentBg = signal<boolean>(false);
  readonly blockProminentPeople = signal<boolean>(false);

  // Precision toggles
  readonly enableHexColor = signal<boolean>(false);
  readonly targetHex = signal<string>('#1B365D');
  readonly enableGrounding = signal<boolean>(false);
  readonly sourceUrl = signal<string>('');
  readonly enableWebSearch = signal<boolean>(true);
  readonly enableImageSearch = signal<boolean>(false);

  // Sub-options
  readonly layersToolMode = signal<'layers' | 'segmentation'>('layers');
  readonly layerNamesInput = signal<string>('');
  readonly objectNamesInput = signal<string>('');
  readonly upscaleTarget = signal<'2K' | '4K' | '8K'>('4K');

  // Per-tool isolated source images
  readonly maskBaseImage = signal<LocalInputImage | null>(null);
  readonly maskImage = signal<LocalInputImage | null>(null);
  readonly layersSourceImage = signal<LocalInputImage | null>(null);
  readonly upscaleSourceImage = signal<LocalInputImage | null>(null);
  readonly referenceImages = signal<LocalInputImage[]>([]);

  // Per-tool isolated responses
  readonly generateResponse = signal<PaperVolcanoResponse | null>(null);
  readonly maskResponse = signal<PaperVolcanoResponse | null>(null);
  readonly layersResponse = signal<PaperVolcanoResponse | null>(null);
  readonly upscaleResponse = signal<PaperVolcanoResponse | null>(null);

  // Stage inspection controls
  readonly genBackdrop = signal<TransparentPreviewBackdrop>('transparent');
  readonly genBackdropColor = signal<string>('#1B365D');
  readonly compareInputMode = signal<'off' | 'blend' | 'wipe'>('off');
  readonly compareInputVal = signal<number>(100);

  readonly sessionId = signal<string | null>(null);
  readonly turnHistory = signal<TurnEntry[]>([]);
  readonly activeTurnIdx = signal<number>(0);
  readonly compareWithTurn1 = signal<boolean>(false);

  readonly layersStageMode = signal<'stacked' | 'exploded' | 'original'>(
    'stacked',
  );
  readonly layersBackdrop = signal<LayerBackdropMode>('original');
  readonly layersBackdropColor = signal<string>('#1B365D');
  readonly hiddenLayerIndices = signal<Record<number, boolean>>({});
  readonly segSelectedIdx = signal<number>(0);
  readonly segSideMode = signal<'cutout' | 'binary'>('cutout');

  readonly maskStageMode = signal<'paint' | 'wipe' | 'binary' | 'result'>(
    'paint',
  );
  readonly maskSplitPct = signal<number>(50);
  readonly maskBrushSize = signal<number>(36);
  readonly maskOverlayColor = signal<'cyan' | 'magenta' | 'lime' | 'white'>(
    'cyan',
  );
  readonly maskPreviewDataUrl = signal<string | null>(null);
  readonly maskSourceMode = signal<'file' | 'layers'>('file');
  readonly maskIncludedLayerIndices = signal<Record<number, boolean>>({});
  readonly maskLayerBackdrop = signal<LayerBackdropMode>('original');
  readonly maskLayerBackdropColor = signal<string>('#1B365D');
  readonly maskLayerPickerOpen = signal<boolean>(false);
  maskStrokes: Array<{size: number; points: Array<{x: number; y: number}>}> =
    [];
  maskInverted = false;

  readonly upscaleSplitPct = signal<number>(50);
  readonly upscaleZoom4x = signal<boolean>(false);
  readonly upscaleSourceMode = signal<'file' | 'layers'>('file');
  readonly upscaleIncludedLayerIndices = signal<Record<number, boolean>>({});
  readonly upscaleLayerBackdrop = signal<LayerBackdropMode>('original');
  readonly upscaleLayerBackdropColor = signal<string>('#1B365D');
  readonly upscaleLayerPickerOpen = signal<boolean>(false);

  // Gallery save folder & parent lineage tracking
  readonly selectedSaveFolderId = signal<number | null>(null);
  readonly selectedSaveFolderName = signal<string>('All Media');
  readonly activeParentMediaItemId = signal<number | null>(null);

  // Idempotent saved-to-gallery map keyed by runId
  readonly savedRunMap = signal<Record<string, SavedRunRecord>>({});
}
