/**
 * Hook: useResearchSession
 *
 * Fetches a research session and polls /status while the session is active.
 * Stops polling when the session reaches a terminal state.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { getResearch, getResearchStatus } from '../api/client';
import type { ResearchSession, ResearchStatus, ResearchStatusResponse } from '../api/types';

const ACTIVE_STATUSES: ResearchStatus[] = ['pending', 'planning', 'researching', 'synthesizing'];
const POLL_INTERVAL_MS = 3000;

interface UseResearchSessionResult {
  session: ResearchSession | null;
  liveStatus: ResearchStatusResponse | null;
  loading: boolean;
  error: string | null;
  refetch: () => void;
}

export function useResearchSession(id: string | undefined): UseResearchSessionResult {
  const [session, setSession] = useState<ResearchSession | null>(null);
  const [liveStatus, setLiveStatus] = useState<ResearchStatusResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const intervalRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const clearPoller = useCallback(() => {
    if (intervalRef.current) {
      clearInterval(intervalRef.current);
      intervalRef.current = null;
    }
  }, []);

  const fetchSession = useCallback(async () => {
    if (!id) return;
    try {
      const data = await getResearch(id);
      setSession(data);
      setError(null);
      return data;
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load research session.');
      return null;
    }
  }, [id]);

  const startPolling = useCallback(
    (currentStatus: ResearchStatus) => {
      if (!ACTIVE_STATUSES.includes(currentStatus)) return;
      clearPoller();
      intervalRef.current = setInterval(async () => {
        if (!id) return;
        try {
          const status = await getResearchStatus(id);
          setLiveStatus(status);
          if (!ACTIVE_STATUSES.includes(status.status)) {
            clearPoller();
            // Fetch complete session data once terminal
            await fetchSession();
          } else if (status.status === 'synthesizing') {
            const updated = await fetchSession();
            if (updated?.final_report) {
              clearPoller();
            }
          }
        } catch {
          // Transient poll error — keep trying
        }
      }, POLL_INTERVAL_MS);
    },
    [id, clearPoller, fetchSession],
  );

  useEffect(() => {
    if (!id) {
      setLoading(false);
      return;
    }

    setLoading(true);
    setSession(null);
    setLiveStatus(null);
    setError(null);
    clearPoller();

    fetchSession().then((data) => {
      setLoading(false);
      if (data && ACTIVE_STATUSES.includes(data.status)) {
        startPolling(data.status);
      }
    });

    return clearPoller;
  }, [id]); // eslint-disable-line react-hooks/exhaustive-deps

  return { session, liveStatus, loading, error, refetch: fetchSession };
}
