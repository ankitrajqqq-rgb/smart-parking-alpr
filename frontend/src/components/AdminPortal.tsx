import { useCallback, useEffect, useState } from "react";
import { KeyRound, Lock, Sparkles } from "lucide-react";
import { ADMIN_PIN, edgeUrl } from "../lib/config";
import {
  DEFAULT_SETTINGS,
  fetchCloudSnapshot,
  isSupabaseConfigured,
  paySessionInSupabase,
  supabase,
} from "../lib/supabase";
import type { CommandCenterState, VehicleType } from "../types";
import { AlprFeedPanel } from "./AlprFeedPanel";
import { BillingAndLogsPanel } from "./BillingAndLogsPanel";
import { ParkingGridPanel } from "./ParkingGridPanel";
import { TopKpiBar } from "./TopKpiBar";

const PIN_STORAGE_KEY = "alpr_admin_unlocked";

async function apiJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(edgeUrl(url), init);
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Request failed (${res.status})`);
  }
  return res.json();
}

export function AdminPortal() {
  const [unlocked, setUnlocked] = useState<boolean>(
    () => sessionStorage.getItem(PIN_STORAGE_KEY) === "1"
  );
  const [pinInput, setPinInput] = useState("");
  const [pinError, setPinError] = useState(false);

  const [state, setState] = useState<CommandCenterState | null>(null);
  const [connected, setConnected] = useState(false);
  const [edgeOnline, setEdgeOnline] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadCloudFallback = useCallback(async () => {
    if (!isSupabaseConfigured) return;
    try {
      const snap = await fetchCloudSnapshot();
      if (!snap) return;
      const occupiedCount = snap.slots.filter((s) => s.occupied).length;
      const pending = snap.sessions.filter(
        (s) => s.status === "PENDING_PAYMENT"
      );
      setState({
        kpis: {
          total_capacity: snap.settings.total_slots,
          occupied_slots: occupiedCount,
          available_slots: Math.max(0, snap.settings.total_slots - occupiedCount),
          total_revenue: snap.totalRevenue,
          barrier_state:
            pending.length > 0
              ? "EXIT LOCKED - AWAITING PAYMENT"
              : "ENTRY READY",
        },
        slots: snap.slots,
        pending_payments: pending,
        alpr: {
          source_mode: "simulator",
          media_filename: null,
          latest_detection: {
            plate: null,
            formatted_plate: null,
            confidence: 0,
            vehicle_type: "car",
            cropped_plate_b64: null,
            timestamp: null,
            event_message: "Edge Camera Offline — Cloud Sync Active",
          },
        },
        settings: snap.settings,
        sessions: snap.sessions,
        daily_revenue: snap.dailyRevenue,
      });
    } catch {
      // ignore
    }
  }, []);

  const fetchState = useCallback(async () => {
    try {
      const data = await apiJson<CommandCenterState>("/api/state");
      setState(data);
      setEdgeOnline(true);
    } catch {
      setEdgeOnline(false);
      await loadCloudFallback();
    }
  }, [loadCloudFallback]);

  useEffect(() => {
    if (!unlocked) return;
    fetchState();

    const wsBase = edgeUrl("/ws").replace(/^http/, "ws");
    const wsUrl = wsBase.startsWith("ws")
      ? wsBase
      : `${window.location.protocol === "https:" ? "wss" : "ws"}://${window.location.host}/ws`;

    let ws: WebSocket | null = null;
    let reconnectTimer: number | null = null;

    const connectWs = () => {
      try {
        ws = new WebSocket(wsUrl);
        ws.onopen = () => {
          setConnected(true);
          setEdgeOnline(true);
        };
        ws.onmessage = (ev) => {
          try {
            setState(JSON.parse(ev.data));
            setEdgeOnline(true);
          } catch {
            // ignore
          }
        };
        ws.onclose = () => {
          setConnected(false);
          reconnectTimer = window.setTimeout(connectWs, 4000);
        };
        ws.onerror = () => ws?.close();
      } catch {
        setConnected(false);
      }
    };

    connectWs();
    const fallback = window.setInterval(fetchState, 4000);

    const channel = supabase
      ?.channel("admin-portal-realtime")
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "parking_sessions" },
        () => {
          fetchState();
        }
      )
      .subscribe();

    return () => {
      ws?.close();
      if (reconnectTimer) clearTimeout(reconnectTimer);
      clearInterval(fallback);
      if (channel && supabase) {
        supabase.removeChannel(channel);
      }
    };
  }, [fetchState, unlocked]);

  const unlockWithPin = (pin: string) => {
    if (pin === ADMIN_PIN) {
      sessionStorage.setItem(PIN_STORAGE_KEY, "1");
      setUnlocked(true);
      setPinError(false);
    } else {
      setPinError(true);
    }
  };

  if (!unlocked) {
    return (
      <div className="flex min-h-[75vh] items-center justify-center p-5">
        <div className="w-full max-w-sm rounded-2xl border border-zinc-800 bg-zinc-900/60 p-6 shadow-xl">
          <div className="mb-4 flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-zinc-800 bg-zinc-950">
              <Lock className="h-5 w-5 text-emerald-400" />
            </div>
            <div>
              <h2 className="text-sm font-semibold text-zinc-100">
                Admin Command Center
              </h2>
              <p className="text-xs text-zinc-500">
                Enter operator PIN to access ALPR & gate controls
              </p>
            </div>
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              unlockWithPin(pinInput);
            }}
            className="space-y-3"
          >
            <div className="relative">
              <KeyRound className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-zinc-500" />
              <input
                type="password"
                value={pinInput}
                onChange={(e) => setPinInput(e.target.value)}
                placeholder="Enter PIN (default: 1234)"
                className="w-full rounded-lg border border-zinc-800 bg-zinc-950 py-2 pl-9 pr-3 text-sm text-zinc-100 placeholder:text-zinc-600 focus:border-emerald-500 focus:outline-none"
              />
            </div>

            {pinError && (
              <p className="text-xs text-rose-400">
                Invalid PIN. Try default demo PIN or click Demo Unlock.
              </p>
            )}

            <div className="flex gap-2">
              <button
                type="submit"
                className="flex-1 rounded-lg bg-emerald-600 py-2 text-xs font-semibold text-white hover:bg-emerald-500"
              >
                Unlock
              </button>
              <button
                type="button"
                onClick={() => unlockWithPin(ADMIN_PIN)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-800 px-3 py-2 text-xs font-medium text-zinc-200 hover:bg-zinc-700"
              >
                <Sparkles className="h-3.5 w-3.5 text-emerald-400" />
                Demo Unlock
              </button>
            </div>
          </form>
        </div>
      </div>
    );
  }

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
      <div className="flex min-h-[70vh] items-center justify-center text-xs uppercase tracking-widest text-zinc-500">
        Loading Admin Command Center...
      </div>
    );
  }

  const activeSessions = state.slots
    .filter((s) => s.occupied && s.session)
    .map((s) => s.session!);

  return (
    <div>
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
            edgeOnline={edgeOnline}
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
                  body: JSON.stringify({
                    plate: plate || null,
                    vehicle_type: vehicleType,
                  }),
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
            settings={state.settings || DEFAULT_SETTINGS}
            onConfirmPayment={(sessionId) =>
              runAction(async () => {
                if (edgeOnline) {
                  await apiJson(`/api/pay/${sessionId}`, { method: "POST" });
                } else if (isSupabaseConfigured) {
                  const target = state.sessions.find((s) => s.id === sessionId);
                  if (target) {
                    await paySessionInSupabase(
                      target,
                      state.settings || DEFAULT_SETTINGS
                    );
                  }
                }
              })
            }
          />
        </div>
      </main>
    </div>
  );
}
