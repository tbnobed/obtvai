import type { AssetEditorialRole, MediaAsset } from '@workspace/api-client-react';

export const roleLabels: Record<AssetEditorialRole, string> = {
  episode: 'Finished episodes', source: 'Source footage', unclassified: 'Unclassified',
};
export function broadcastLabel(asset: MediaAsset): string {
  const original = asset.curator_original_air_date?.slice(0, 10);
  if (asset.editorial_role === 'source') return 'Source footage';
  const role = asset.editorial_role === 'episode' ? 'Finished episode' : 'Unclassified';
  switch (asset.broadcast_status) {
    case 'aired': return `${role} · ${original ? `Original air: ${original}` : `Last aired: ${asset.curator_last_air_date?.slice(0,10) ?? 'recorded'}`}`;
    case 'scheduled': return `${role} · Scheduled: ${original}`;
    case 'not_aired': return `${role} · Not aired`;
    default: return asset.editorial_role === 'episode' ? 'Finished episode · Airing unconfirmed' : role;
  }
}
