import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
export function useRealtimeSync(enabled) {
    const queryClient = useQueryClient();
    const [status, setStatus] = useState("disconnected");
    useEffect(() => {
        if (!enabled)
            return;
        let es = null;
        let retryTimer;
        let watchdogTimer;
        let closed = false;
        let lastHeartbeatAt = Date.now();
        const refreshAll = () => {
            queryClient.invalidateQueries({ queryKey: ["dashboard"] });
            queryClient.invalidateQueries({ queryKey: ["capacity-dashboard"] });
            queryClient.invalidateQueries({ queryKey: ["machine-capacity"] });
            queryClient.invalidateQueries({ queryKey: ["machines"] });
            queryClient.invalidateQueries({ queryKey: ["machine-categories"] });
            queryClient.invalidateQueries({ queryKey: ["machine-families"] });
            queryClient.invalidateQueries({ queryKey: ["machine-queue"] });
            queryClient.invalidateQueries({ queryKey: ["jobs"] });
            queryClient.invalidateQueries({ queryKey: ["jobs-spreadsheet"] });
            queryClient.invalidateQueries({ queryKey: ["job-history"] });
            queryClient.invalidateQueries({ queryKey: ["planning"] });
            queryClient.invalidateQueries({ queryKey: ["gantt"] });
            queryClient.invalidateQueries({ queryKey: ["utilization"] });
            queryClient.invalidateQueries({ queryKey: ["capacity-calendar"] });
            queryClient.invalidateQueries({ queryKey: ["shifts"] });
            queryClient.invalidateQueries({ queryKey: ["machine-shifts"] });
            queryClient.invalidateQueries({ queryKey: ["holidays"] });
            queryClient.invalidateQueries({ queryKey: ["capacity-exceptions"] });
            queryClient.invalidateQueries({ queryKey: ["downtime"] });
            queryClient.invalidateQueries({ queryKey: ["notifications"] });
            queryClient.invalidateQueries({ queryKey: ["reports-status"] });
            queryClient.invalidateQueries({ queryKey: ["reports-history"] });
            queryClient.invalidateQueries({ queryKey: ["audit"] });
            queryClient.invalidateQueries({ queryKey: ["audit-logs"] });
        };
        const scheduleReconnect = () => {
            if (closed)
                return;
            setStatus("reconnecting");
            es?.close();
            if (retryTimer === undefined) {
                retryTimer = window.setTimeout(() => {
                    retryTimer = undefined;
                    connect();
                }, 2500);
            }
        };
        const connect = () => {
            if (closed)
                return;
            const apiOrigin = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");
            es = new EventSource(`${apiOrigin}/api/v1/events/stream`, { withCredentials: true });
            es.onopen = () => {
                lastHeartbeatAt = Date.now();
                setStatus("connected");
                refreshAll();
            };
            es.onerror = scheduleReconnect;
            es.addEventListener("heartbeat", () => {
                lastHeartbeatAt = Date.now();
            });
            es.addEventListener("license_revoked", () => {
                closed = true;
                es?.close();
                setStatus("disconnected");
                window.dispatchEvent(new CustomEvent("machinaiq:auth-required"));
            });
            for (const evtName of [
                "job.created",
                "job.updated",
                "job.started",
                "job.paused",
                "job.resumed",
                "job.completed",
                "job.cancelled",
                "job.deleted",
                "job.progress_updated",
                "job.urgent_inserted",
                "machine.created",
                "machine.updated",
                "machine.deleted",
                "machine.status_changed",
                "schedule.allocation_updated",
                "schedule.queue_reordered",
                "schedule.segment_moved",
                "schedule.rebalanced",
                "downtime.updated",
                "calendar.updated",
                "report.generated",
                "report.deleted",
                "notifications.updated",
            ]) {
                es.addEventListener(evtName, refreshAll);
            }
        };
        const onVisibility = () => {
            if (document.visibilityState === "visible") {
                refreshAll();
            }
        };
        const onUnlocked = () => {
            es?.close();
            connect();
        };
        document.addEventListener("visibilitychange", onVisibility);
        window.addEventListener("machinaiq:workspace-unlocked", onUnlocked);
        connect();
        watchdogTimer = window.setInterval(() => {
            if (es?.readyState === EventSource.OPEN &&
                Date.now() - lastHeartbeatAt > 9000) {
                scheduleReconnect();
            }
        }, 2000);
        return () => {
            closed = true;
            document.removeEventListener("visibilitychange", onVisibility);
            window.removeEventListener("machinaiq:workspace-unlocked", onUnlocked);
            if (retryTimer)
                window.clearTimeout(retryTimer);
            if (watchdogTimer)
                window.clearInterval(watchdogTimer);
            es?.close();
            setStatus("disconnected");
        };
    }, [enabled, queryClient]);
    // Fallback periodic refresh if SSE connection is temporarily interrupted
    useEffect(() => {
        if (!enabled || status === "connected")
            return;
        const pollId = window.setInterval(() => {
            queryClient.invalidateQueries({ queryKey: ["dashboard"] });
            queryClient.invalidateQueries({ queryKey: ["capacity-dashboard"] });
            queryClient.invalidateQueries({ queryKey: ["machine-capacity"] });
            queryClient.invalidateQueries({ queryKey: ["jobs"] });
        }, 3000);
        return () => window.clearInterval(pollId);
    }, [enabled, status, queryClient]);
    return {
        connected: status === "connected",
        status,
    };
}
