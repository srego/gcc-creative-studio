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

import {HttpClient} from '@angular/common/http';
import {Injectable} from '@angular/core';
import {Observable} from 'rxjs';
import {environment} from '../../../environments/environment';
import {
  ComposeLayerSource,
  PaperVolcanoHealthResponse,
  PaperVolcanoRequest,
  PaperVolcanoResponse,
  SaveToGalleryResponse,
} from './paper-volcano.models';

@Injectable({
  providedIn: 'root',
})
export class PaperVolcanoService {
  private readonly baseUrl = `${environment.backendURL}/v1/custom/paper-volcano`;

  constructor(private http: HttpClient) {}

  getHealth(): Observable<PaperVolcanoHealthResponse> {
    return this.http.get<PaperVolcanoHealthResponse>(`${this.baseUrl}/health`);
  }

  generate(payload: PaperVolcanoRequest): Observable<PaperVolcanoResponse> {
    return this.http.post<PaperVolcanoResponse>(
      `${this.baseUrl}/generate`,
      payload,
    );
  }

  resetSession(
    sessionId: string,
  ): Observable<{reset: boolean; existed: boolean}> {
    return this.http.delete<{reset: boolean; existed: boolean}>(
      `${this.baseUrl}/sessions/${encodeURIComponent(sessionId)}`,
    );
  }

  downloadArtifact(runId: string, index: number): Observable<Blob> {
    return this.http.get(
      `${this.baseUrl}/runs/${encodeURIComponent(runId)}/artifacts/${index}`,
      {responseType: 'blob'},
    );
  }

  downloadRunZip(runId: string): Observable<Blob> {
    return this.http.get(
      `${this.baseUrl}/runs/${encodeURIComponent(runId)}/download-zip`,
      {responseType: 'blob'},
    );
  }

  saveToGallery(params: {
    run_id: string;
    workspace_id?: number | null;
    folder_id?: number | null;
    parent_media_item_id?: number | null;
    title?: string;
    artifact_indices?: number[];
    prompt?: string;
    mode?: string;
    layer_labels?: string[];
  }): Observable<SaveToGalleryResponse> {
    return this.http.post<SaveToGalleryResponse>(
      `${this.baseUrl}/save-to-gallery`,
      params,
    );
  }

  composeLayersRun(params: {
    layers: ComposeLayerSource[];
    prompt?: string;
    aspect_ratio?: string | null;
  }): Observable<PaperVolcanoResponse> {
    return this.http.post<PaperVolcanoResponse>(
      `${this.baseUrl}/runs/compose`,
      params,
    );
  }

  loadGalleryItem(mediaItemId: number): Observable<PaperVolcanoResponse> {
    return this.http.get<PaperVolcanoResponse>(
      `${this.baseUrl}/gallery-item/${mediaItemId}`,
    );
  }

  updateLayerLabels(
    runId: string,
    labels: string[],
    mediaItemId?: number | null,
  ): Observable<{
    success: boolean;
    labels: string[];
    media_item_id: number | null;
    synced_to_gallery: boolean;
  }> {
    return this.http.patch<{
      success: boolean;
      labels: string[];
      media_item_id: number | null;
      synced_to_gallery: boolean;
    }>(`${this.baseUrl}/runs/${encodeURIComponent(runId)}/labels`, {
      labels,
      media_item_id: mediaItemId ?? null,
    });
  }
}
