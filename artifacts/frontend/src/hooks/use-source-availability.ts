import { useEffect, useMemo } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  useCheckMediaAvailability, getCheckMediaAvailabilityQueryKey,
  useListSourceAvailability, getListSourceAvailabilityQueryKey,
} from "@workspace/api-client-react";
import {
  AVAILABILITY_STALE_MS, SOURCE_EVENT, availabilityIdsParam, type SourceAvailabilityInfo,
} from "@/lib/source-availability";

/** Asset detail: checked on open; backend allows a fresh probe per request
 * (3s cooldown), so manual retry is simply a refetch. Playback failures for
 * this asset (ArchiveVideo SOURCE_EVENT) also trigger a refetch. */
export function useMediaAvailability(id: string | undefined) {
  const qc = useQueryClient();
  const query = useCheckMediaAvailability(id ?? "", {
    query: {
      enabled: !!id,
      queryKey: getCheckMediaAvailabilityQueryKey(id ?? ""),
      staleTime: AVAILABILITY_STALE_MS,
      refetchInterval: AVAILABILITY_STALE_MS,
      retry: 1,
    },
  });
  const refetch = query.refetch;
  useEffect(() => {
    if (!id) return;
    const on = (e: Event) => {
      if ((e as CustomEvent<{ mediaId: string }>).detail?.mediaId === id) {
        void refetch().then(() => qc.invalidateQueries({ queryKey: ["/api/media/source-availability"] }));
      }
    };
    window.addEventListener(SOURCE_EVENT, on);
    return () => window.removeEventListener(SOURCE_EVENT, on);
  }, [id, refetch, qc]);
  const retry = async (): Promise<SourceAvailabilityInfo | undefined> => {
    const r = await refetch();
    qc.invalidateQueries({ queryKey: ["/api/media/source-availability"] });
    return r.data as SourceAvailabilityInfo | undefined;
  };
  return { ...query, data: query.data as SourceAvailabilityInfo | undefined, retry };
}

/** Results grids: ONE batched cache-only lookup for visible ids — never per card. */
export function useBatchSourceAvailability(ids: readonly (string | null | undefined)[]) {
  const param = availabilityIdsParam(ids);
  const { data } = useListSourceAvailability({ ids: param }, {
    query: {
      enabled: param.length > 0,
      queryKey: getListSourceAvailabilityQueryKey({ ids: param }),
      staleTime: AVAILABILITY_STALE_MS,
      refetchInterval: AVAILABILITY_STALE_MS,
      retry: false,
    },
  });
  return useMemo(() => {
    const map = new Map<string, SourceAvailabilityInfo>();
    for (const s of (data ?? []) as SourceAvailabilityInfo[]) map.set(s.media_id, s);
    return map;
  }, [data]);
}
