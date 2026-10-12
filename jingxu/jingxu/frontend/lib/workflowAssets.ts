export function mergeAssetVersions(current?: string[], incoming?: string[]): string[] {
  return [...new Set([
    ...(Array.isArray(current) ? current : []), ...(Array.isArray(incoming) ? incoming : []),
  ].filter(Boolean))];
}

export function mergeAssetUpdateItem(item: any, assetUpdate: any): any {
  return {
    ...item,
    ...assetUpdate,
    status: assetUpdate.status ?? item.status,
    selected: Object.prototype.hasOwnProperty.call(assetUpdate, 'selected')
      ? assetUpdate.selected : item.selected,
    versions: assetUpdate.versions
      ? mergeAssetVersions(item.versions, assetUpdate.versions) : item.versions,
  };
}

export type AssetTargets = Record<string, string[]>;

export function referenceRetryLabel(scene: { recoverable?: boolean; task_id?: string | null; error_code?: string | null }): string {
  if (scene.error_code === 'submission_unknown') return '提交结果待核查';
  if (scene.recoverable && scene.task_id) return '查询已有任务';
  return '点击重试';
}

export function runningArtifactTargets(artifact: any): AssetTargets {
  const targets: AssetTargets = {};
  for (const key of ['characters', 'settings', 'scenes', 'clips', 'images']) {
    if (Array.isArray(artifact?.[key])) {
      targets[key] = artifact[key].filter((item: any) => item.status === 'running').map((item: any) => item.id);
    }
  }
  return targets;
}

export function getRegenerationTargets(modifications: Record<string, any>): AssetTargets {
  const targets: AssetTargets = {};
  for (const [field, key] of Object.entries({
    regenerate_characters: 'characters', regenerate_settings: 'settings',
    regenerate_scenes: 'scenes', regenerate_clips: 'clips',
  })) {
    if (Array.isArray(modifications[field])) targets[key] = modifications[field];
  }
  return targets;
}

export function startArtifactItems(artifact: any, targets: AssetTargets): any {
  if (!artifact) return artifact;
  const next = { ...artifact };
  for (const [key, ids] of Object.entries(targets)) {
    next[key] = (artifact[key] || []).map((item: any) => {
      if (!ids.includes(item.id)) return item;
      const resume = Boolean(item.recoverable && item.task_id);
      return {
        ...item, status: 'running', error: null, error_code: null,
        task_id: resume ? item.task_id : null,
        task_model: resume ? item.task_model : null,
        recoverable: resume,
      };
    });
  }
  return next;
}

export function failArtifactItems(artifact: any, targets: AssetTargets, error: string, details: any = {}): any {
  if (!artifact) return artifact;
  const next = { ...artifact };
  for (const [key, ids] of Object.entries(targets)) {
    next[key] = (artifact[key] || []).map((item: any) => {
      if (!ids.includes(item.id) || item.status !== 'running') return item;
      const taskId = details.task_id ?? item.task_id ?? null;
      const httpStatus = Number(error.match(/\(HTTP (\d+)\)/)?.[1] || 0);
      const rejected = httpStatus >= 400 && httpStatus < 500 && httpStatus !== 408;
      return {
        ...item, status: 'failed', error,
        error_code: details.error_code || (taskId ? 'connection_error' : rejected ? 'request_rejected' : 'submission_unknown'),
        task_id: taskId, task_model: details.task_model ?? item.task_model ?? null,
        recoverable: details.recoverable ?? Boolean(taskId),
      };
    });
  }
  return next;
}

// A card request must not replace another card's newer progress with a stale snapshot.
export function mergeBackgroundArtifact(current: any, incoming: any, targets: AssetTargets): any {
  if (!current) return incoming;
  if (!incoming) return current;
  const next = { ...current };
  for (const [key, ids] of Object.entries(targets)) {
    next[key] = (current[key] || []).map((item: any) => {
      const update = ids.includes(item.id)
        ? (incoming[key] || []).find((candidate: any) => candidate.id === item.id) : null;
      return update ? mergeAssetUpdateItem(item, update) : item;
    });
  }
  return next;
}
