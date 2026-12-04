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

import {HttpClient, HttpErrorResponse} from '@angular/common/http';
import {Injectable} from '@angular/core';
import {Observable, throwError, timer} from 'rxjs';
import {exhaustMap, filter, map, switchMap, take} from 'rxjs/operators';
import {environment} from '../../../environments/environment';
import {
  ComposeLayerSource,
  PaperVolcanoHealthResponse,
  PaperVolcanoRequest,
  PaperVolcanoResponse,
  SaveToGalleryResponse,
} from './paper-volcano.models';

interface PaperVolcanoJobStatus {
  job_id: string;
  status: 'running' | 'completed' | 'failed';
  result?: PaperVolcanoResponse | null;
  error?: string | null;
  status_code?: number | null;
}

const JOB_POLL_INITIAL_DELAY_MS = 1200;
const JOB_POLL_INTERVAL_MS = 2000;
const JOB_POLL_MAX_ATTEMPTS = 180; // ~6 minutes max

@Injectable({
  providedIn: 'root',
})
export class PaperVolcanoService {
  private readonly baseUrl = `${environment.backendURL}/v1/custom/paper-volcano`;

  constructor(private http: HttpClient) {}

  getHealth(): Observable<PaperVolcanoHealthResponse> {
    return this.http.get<PaperVolcanoHealthResponse>(`${this.baseUrl}/health`);
  }

  /**
   * Submits an async job and polls until completion so long-running runs
   * (e.g., 60–90s layer decompositions or 4K/8K upscales) never hit Firebase
   * Hosting's hard 60-second reverse-proxy timeout.
   */
  generate(payload: PaperVolcanoRequest): Observable<PaperVolcanoResponse> {
    return this.http
      .post<PaperVolcanoJobStatus>(`${this.baseUrl}/jobs`, payload)
      .pipe(
        switchMap(submitted => {
          if (submitted.status === 'completed' && submitted.result) {
            return new Observable<PaperVolcanoResponse>(obs => {
              obs.next(submitted.result!);
              obs.complete();
            });
          }
          const jobUrl = `${this.baseUrl}/jobs/${encodeURIComponent(submitted.job_id)}`;
          let attempts = 0;
          return timer(JOB_POLL_INITIAL_DELAY_MS, JOB_POLL_INTERVAL_MS).pipe(
            exhaustMap(() => {
              attempts += 1;
              if (attempts > JOB_POLL_MAX_ATTEMPTS) {
                return throwError(
                  () =>
                    new HttpErrorResponse({
                      status: 504,
                      url: jobUrl,
                      error: {
                        detail:
                          'Generation timed out after 6 minutes. Please retry with a smaller output size.',
                      },
                    }),
                );
              }
              return this.http.get<PaperVolcanoJobStatus>(jobUrl);
            }),
            filter(job => job.status !== 'running'),
            take(1),
            map(job => {
              if (job.status === 'failed') {
                throw new HttpErrorResponse({
                  status: job.status_code || 500,
                  url: jobUrl,
                  error: {detail: job.error || 'Generation failed.'},
                });
              }
              if (!job.result) {
                throw new HttpErrorResponse({
                  status: 500,
                  url: jobUrl,
                  error: {detail: 'Completed job returned an empty result.'},
                });
              }
              return job.result;
            }),
          );
        }),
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
