import { useCallback, useEffect, useState } from "react";
import { AlprFeedPanel } from "./components/AlprFeedPanel";
import { BillingAndLogsPanel } from "./components/BillingAndLogsPanel";
import { ParkingGridPanel } from "./components/ParkingGridPanel";
import { TopKpiBar } from "./components/TopKpiBar";
import type { CommandCenterState, VehicleType } from "./types";

async function apiJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Request failed (${res.status})`);
  }
  return res.json();
}

export default function App() {
  const [state, setState] = useState<CommandCenterState | null>(null);
  const [connected, setConnected] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const fetchState = useCallback(async () => {
    try {
      const data = await apiJson<CommandCenterState>("/api/state");
      setState(data);
    } catch (err) {
      console.error(err);
    }
  }, []);

  useEffect(() => {
    fetchState();

    const proto = window.location.protocol === "https:" ? "wss" : "ws";
    const wsUrl = `${proto}://${window.location.host}/ws`;
    let ws: WebSocket | null = null;
    let pollTimer: number | null = null;

    const connectWs = () => {
      ws = new WebSocket(wsUrl);
      ws.onopen = () => setConnected(true);
      ws.onmessage = (ev) => {
        try {
          setState(JSON.parse(ev.data));
        } catch {
          // ignore malformed heartbeat
        }
      };
      ws.onclose = () => {
        setConnected(false);
        pollTimer = window.setTimeout(connectWs, 3000);
      };
      ws.onerror = () => ws?.close();
    };

    connectWs();
    const fallback = window.setInterval(fetchState, 4000);

    return () => {
      ws?.close();
      if (pollTimer) clearTimeout(pollTimer);
      clearInterval(fallback);
    };
  }, [fetchState]);

  const runAction = async (fn: () => Promise<void>) => {
    setErrorMsg(null);
    try {
      await fn();
      await fetchState();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Action failed");
    }
  };

  if (!state) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-zinc-950 text-xs uppercase tracking-widest text-zinc-500">
        Initializing ALPR Command Center...
      </div>
    );
  }

  const activeSessions = state.slots
    .filter((s) => s.occupied && s.session)
    .map((s) => s.session!);

  return (
    <div className="min-h-screen bg-zinc-950 text-zinc-100">
      <TopKpiBar kpis={state.kpis} connected={connected} />

      {errorMsg && (
        <div className="mx-auto mt-3 max-w-[1600px] px-5">
          <div className="flex items-center justify-between rounded-lg border border-rose-500/40 bg-rose-500/10 px-3.5 py-2 text-xs text-rose-300">
            <span>{errorMsg}</span>
            <button
              onClick={() => setErrorMsg(null)}
              className="text-rose-200 hover:underline"
            >
              Dismiss
            </button>
          </div>
        </div>
      )}

      <main className="mx-auto grid max-w-[1600px] grid-cols-1 gap-4 p-5 lg:grid-cols-12">
        <div className="lg:col-span-4">
          <AlprFeedPanel
            alpr={state.alpr}
            activeSessions={activeSessions}
            onSwitchSource={(mode) =>
              runAction(() =>
                apiJson("/api/source", {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ mode }),
                }).then(() => undefined)
              )
            }
            onUploadMedia={(file) =>
              runAction(async () => {
                const form = new FormData();
                form.append("file", file);
                await apiJson("/api/upload", { method: "POST", body: form });
              })
            }
            onSimEntry={(plate, vehicleType: VehicleType = "car") =>
              runAction(() =>
                apiJson("/api/simulator/entry", {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ plate: plate || null, vehicle_type: vehicleType }),
                }).then(() => undefined)
              )
            }
            onSimExit={(plate) =>
              runAction(() =>
                apiJson("/api/simulator/exit", {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ plate }),
                }).then(() => undefined)
              )
            }
            onFastForward={(session_id, minutes) =>
              runAction(() =>
                apiJson("/api/simulator/fast_forward", {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ session_id, minutes }),
                }).then(() => undefined)
              )
            }
          />
        </div>

        <div className="lg:col-span-4">
          <ParkingGridPanel
            slots={state.slots}
            onTriggerExit={(sessionId) =>
              runAction(() =>
                apiJson(`/api/sessions/${sessionId}/exit`, {
                  method: "POST",
                }).then(() => undefined)
              )
            }
          />
        </div>

        <div className="lg:col-span-4">
          <BillingAndLogsPanel
            pendingPayments={state.pending_payments}
            sessions={state.sessions}
            dailyRevenue={state.daily_revenue}
            settings={state.settings}
            onConfirmPayment={(sessionId) =>
              runAction(() =>
                apiJson(`/api/pay/${sessionId}`, {
                  method: "POST",
                }).then(() => undefined)
              )
            }
          />
        </div>
      </main>
    </div>
  );
}
