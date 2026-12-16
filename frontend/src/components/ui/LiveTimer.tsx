import React, { useEffect, useState } from "react";

export function formatHms(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(totalSeconds));
  const hrs = Math.floor(safe / 3600);
  const mins = Math.floor((safe % 3600) / 60);
  const secs = safe % 60;
  return `${String(hrs).padStart(2, "0")}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

interface LiveTimerProps {
  startedAtIso: string;
  serverUtcNowIso?: string;
  priorElapsedSeconds?: number;
  className?: string;
  showTotalElapsed?: boolean;
}

/**
 * Server-authoritative live HH:MM:SS timer.
 * Computes elapsed seconds from backend UTC timestamps; never relies on browser-only counters
 * and never triggers backend requests on each tick.
 */
export function LiveTimer({
  startedAtIso,
  serverUtcNowIso,
  priorElapsedSeconds = 0,
  className = "",
  showTotalElapsed = false,
}: LiveTimerProps) {
  const [serverOffsetMs, setServerOffsetMs] = useState<number>(() =>
    serverUtcNowIso ? Date.parse(serverUtcNowIso) - Date.now() : 0
  );
  const [tick, setTick] = useState<number>(0);

  useEffect(() => {
    if (serverUtcNowIso) {
      setServerOffsetMs(Date.parse(serverUtcNowIso) - Date.now());
    }
  }, [serverUtcNowIso]);

  useEffect(() => {
    const id = window.setInterval(() => setTick((t) => t + 1), 1000);
    return () => window.clearInterval(id);
  }, []);

  void tick;
  const startedMs = Date.parse(startedAtIso);
  const sessionSeconds = Number.isFinite(startedMs)
    ? Math.max(0, Math.floor((Date.now() + serverOffsetMs - startedMs) / 1000))
    : 0;
  const totalSeconds = priorElapsedSeconds + sessionSeconds;

  return (
    <span className={`font-mono tabular-nums ${className}`} data-testid="live-session-timer">
      {formatHms(sessionSeconds)}
      {showTotalElapsed && (
        <span className="ml-2 text-[11px] font-normal text-slate-500 dark:text-slate-400">
          (Total: {formatHms(totalSeconds)} / {(totalSeconds / 3600).toFixed(2)}h)
        </span>
      )}
    </span>
  );
}

