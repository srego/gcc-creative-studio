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

export type FeatureMode =
  | 'layers'
  | 'transparency'
  | 'resolution'
  | 'spatial'
  | 'color-font'
  | 'segmentation'
  | 'mask-edit'
  | 'multiturn'
  | 'url-context'
  | 'gcs-output';

export type StudioTool = 'generate' | 'mask-edit' | 'layers' | 'upscale';

export type ThinkingLevel = 'MINIMAL' | 'MEDIUM' | 'HIGH';
export type BackgroundOption = 'AUTO' | 'TRANSPARENT' | 'OPAQUE';
export type ImageRole = 'base' | 'mask' | 'reference' | 'layout' | 'font_ref';

export interface InputImagePayload {
  data_base64?: string;
  gcs_uri?: string;
  mime_type: string;
  role: ImageRole;
  label?: string;
}

export interface LocalInputImage {
  id: string;
  role: ImageRole;
  label: string;
  mimeType: string;
  previewUrl: string;
  dataBase64?: string;
  gcsUri?: string;
}

export interface PaperVolcanoRequest {
  mode: FeatureMode;
  prompt: string;
  images: InputImagePayload[];
  aspect_ratio?: string | null;
  image_size?: string | null;
  thinking_level: ThinkingLevel;
  include_thoughts: boolean;
  background?: BackgroundOption | null;
  task?: 'GENERATE' | 'UPSCALE' | null;
  target_hex?: string | null;
  layer_names?: string[] | null;
  object_names?: string[] | null;
  source_url?: string | null;
  enable_web_search?: boolean;
  enable_image_search?: boolean;
  prominent_people?: 'ALLOW_PROMINENT_PEOPLE' | 'BLOCK_PROMINENT_PEOPLE' | null;
  session_id?: string | null;
  reset_session?: boolean;
  output_gcs_subfolder?: string | null;
}

export interface GeneratedArtifact {
  index: number;
  label: string;
  mime_type: string;
  width?: number | null;
  height?: number | null;
  size_bytes?: number | null;
  data_url?: string | null;
  gcs_uri?: string | null;
  mask_data_url?: string | null;
  is_background: boolean;
}

export interface GroundingSource {
  title: string;
  uri: string;
  domain?: string | null;
  image_uri?: string | null;
}

export interface PaperVolcanoResponse {
  run_id: string;
  mode: FeatureMode;
  model: string;
  location: string;
  project_id: string;
  latency_ms: number;
  artifacts: GeneratedArtifact[];
  text_output?: string | null;
  thoughts: string[];
  thought_images: string[];
  grounding_sources: GroundingSource[];
  search_queries: string[];
  session_id?: string | null;
  turn_index?: number | null;
  unmasked_pixel_drift?: number | null;
  gcs_output_prefix?: string | null;
  api_config_summary: Record<string, unknown>;
  usage_metadata?: Record<string, number> | null;
}

export interface PaperVolcanoHealthResponse {
  status: string;
  model: string;
  location: string;
  project_id: string;
  gcs_bucket: string;
  modes: FeatureMode[];
}

export interface SaveToGalleryResponse {
  success: boolean;
  already_saved?: boolean;
  media_item_id?: number | null;
  folder_id?: number | null;
  gcs_uris: string[];
  saved_count: number;
  message: string;
}

export interface ComposeLayerSource {
  run_id: string;
  artifact_index: number;
  label: string;
  is_background: boolean;
}

export interface StudioToolTab {
  id: StudioTool;
  label: string;
  icon: string;
}

export const STUDIO_TOOLS: StudioToolTab[] = [
  {id: 'generate', label: 'Generate & Refine', icon: 'auto_awesome'},
  {id: 'mask-edit', label: 'Mask Edit', icon: 'brush'},
  {id: 'layers', label: 'Layers & Cutouts', icon: 'layers'},
  {id: 'upscale', label: 'Clean Upscale', icon: 'aspect_ratio'},
];

export const EXACT_PIXEL_PRESETS = [
  {id: '1920x640', label: '1920×640 Hero', width: 1920, height: 640},
  {id: '1200x1200', label: '1200×1200 Square', width: 1200, height: 1200},
  {id: '1080x1920', label: '1080×1920 Story', width: 1080, height: 1920},
];

export const BRAND_HEX_SWATCHES = [
  {id: 'navy', hex: '#1B365D', label: 'Deep Navy'},
  {id: 'forest', hex: '#1E4D3B', label: 'Forest Green'},
  {id: 'terracotta', hex: '#C85A32', label: 'Terracotta'},
  {id: 'gold', hex: '#C5A059', label: 'Warm Gold'},
  {id: 'cobalt', hex: '#2B4C7E', label: 'Cobalt'},
  {id: 'sage', hex: '#6B8E78', label: 'Spa Sage'},
];

export const ASPECT_RATIO_OPTIONS = [
  '1:1',
  '16:9',
  '9:16',
  '4:3',
  '3:4',
  '3:2',
  '2:3',
  '4:5',
  '5:4',
  '21:9',
];
