import { useEffect, useMemo, useState } from "react";
import {
  Car,
  CheckCircle2,
  Clock,
  Lock,
  Search,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { QRCodeSVG } from "qrcode.react";
import { edgeUrl } from "../lib/config";
import {
  computeFee,
  DEFAULT_SETTINGS,
  fetchCloudSnapshot,
  isSupabaseConfigured,
  paySessionInSupabase,
  supabase,
} from "../lib/supabase";
import type { ParkingSession, ParkingSettings, SlotSnapshot } from "../types";

function formatDuration(totalSeconds: number): string {
  const hrs = Math.floor(totalSeconds / 3600);
  const mins = Math.floor((totalSeconds % 3600) / 60);
  const secs = totalSeconds % 60;
  return `${String(hrs).padStart(2, "0")}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function DriverPortal() {
  const [slots, setSlots] = useState<SlotSnapshot[]>([]);
  const [settings, setSettings] = useState<ParkingSettings>(DEFAULT_SETTINGS);
  const [queryPlate, setQueryPlate] = useState("");
  const [selectedPlate, setSelectedPlate] = useState<string>("");
  const [tick, setTick] = useState(0);
  const [paying, setPaying] = useState(false);
  const [paidBanner, setPaidBanner] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadData = async () => {
    try {
      if (isSupabaseConfigured) {
        const snap = await fetchCloudSnapshot();
        if (snap) {
          setSlots(snap.slots);
          setSettings(snap.settings);
          return;
        }
      }
      const res = await fetch(edgeUrl("/api/state"));
      if (res.ok) {
        const data = await res.json();
        setSlots(data.slots || []);
        setSettings(data.settings || DEFAULT_SETTINGS);
      }
    } catch {
      // Keep last known snapshot if offline
    }
  };

  useEffect(() => {
    loadData();
    const timer = setInterval(() => setTick((t) => t + 1), 1000);
    const poll = setInterval(loadData, 4000);

    const channel = supabase
      ?.channel("driver-portal-realtime")
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "parking_sessions" },
        () => {
          loadData();
        }
      )
      .subscribe();

    return () => {
      clearInterval(timer);
      clearInterval(poll);
      if (channel && supabase) {
        supabase.removeChannel(channel);
      }
    };
  }, []);

  const activeSlots = useMemo(
    () => slots.filter((s) => s.occupied && s.session),
    [slots]
  );

  const availableCount = slots.filter((s) => !s.occupied).length;
  const totalCount = slots.length || settings.total_slots;

  const matchedSlot = useMemo(() => {
    const target = (selectedPlate || queryPlate).replace(/[^A-Z0-9]/gi, "").toUpperCase();
    if (!target) return null;
    return (
      activeSlots.find((s) => s.session?.plate.toUpperCase() === target) ?? null
    );
  }, [activeSlots, queryPlate, selectedPlate]);

  const matchedSession: ParkingSession | null = matchedSlot?.session ?? null;

  const liveStats = useMemo(() => {
    if (!matchedSession) return null;
    if (matchedSession.status === "PENDING_PAYMENT" && matchedSession.amount != null) {
      return {
        elapsedSeconds: matchedSlot?.elapsed_seconds ?? 0,
        amount: matchedSession.amount,
      };
    }
    const calc = computeFee(
      matchedSession.entry_time,
      matchedSession.vehicle_type,
      settings
    );
    return {
      elapsedSeconds: calc.elapsedSeconds + (tick % 2 === 0 ? 0 : 0),
      amount: calc.amount,
    };
  }, [matchedSession, matchedSlot, settings, tick]);

  const handlePayNow = async () => {
    if (!matchedSession) return;
    setPaying(true);
    setErrorMsg(null);
    setPaidBanner(null);
    try {
      if (isSupabaseConfigured) {
        await paySessionInSupabase(matchedSession, settings);
      } else {
        const res = await fetch(edgeUrl(`/api/pay/${matchedSession.id}`), {
          method: "POST",
        });
        if (!res.ok) throw new Error("Payment failed on local edge server.");
      }
      setPaidBanner(
        `Payment confirmed for ${matchedSession.plate}. Exit gate unlocked for ${matchedSession.slot_id}!`
      );
      setSelectedPlate("");
      setQueryPlate("");
      await loadData();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Payment failed.");
    } finally {
      setPaying(false);
    }
  };

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-5">
      {/* Live Lot Availability Banner */}
      <section className="rounded-2xl border border-zinc-800/80 bg-zinc-900/50 p-5">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2">
              <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 text-[11px] font-medium text-emerald-400">
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse" />
                {isSupabaseConfigured ? "Supabase Realtime" : "Local Edge Sync"}
              </span>
              <span className="text-xs text-zinc-500">
                Live Lot Availability
              </span>
            </div>
            <h1 className="mt-1.5 text-xl font-semibold tracking-tight text-zinc-100">
              {availableCount} of {totalCount} Parking Bays Available
            </h1>
          </div>

          <div className="flex items-center gap-3">
            <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-2 text-center">
              <div className="text-[10px] uppercase tracking-wider text-emerald-300/80">
                Free
              </div>
              <div className="text-xl font-bold tabular-nums text-emerald-400">
                {availableCount}
              </div>
            </div>
            <div className="rounded-xl border border-zinc-800 bg-zinc-950 px-4 py-2 text-center">
              <div className="text-[10px] uppercase tracking-wider text-zinc-500">
                Occupied
              </div>
              <div className="text-xl font-bold tabular-nums text-amber-400">
                {activeSlots.length}
              </div>
            </div>
          </div>
        </div>

        {/* Read-only 2D Lot Map */}
        <div className="mt-5 grid grid-cols-3 gap-2.5 sm:grid-cols-4 md:grid-cols-6">
          {slots.map((slot) => (
            <button
              key={slot.slot_id}
              type="button"
              onClick={() => {
                if (slot.occupied && slot.session) {
                  setQueryPlate(slot.session.plate);
                  setSelectedPlate(slot.session.plate);
                  setPaidBanner(null);
                }
              }}
              className={`rounded-lg border p-2.5 text-left transition ${
                slot.occupied
                  ? "border-amber-500/30 bg-zinc-950/90 hover:border-amber-400/60"
                  : "border-emerald-500/20 bg-emerald-500/[0.04] cursor-default"
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="font-mono text-xs font-semibold text-zinc-300">
                  {slot.slot_id}
                </span>
                <span
                  className={`h-2 w-2 rounded-full ${
                    slot.session?.status === "PENDING_PAYMENT"
                      ? "bg-rose-400 animate-pulse"
                      : slot.occupied
                        ? "bg-amber-400"
                        : "bg-emerald-400"
                  }`}
                />
              </div>
              <div className="mt-1.5 truncate font-mono text-[11px] text-zinc-400">
                {slot.occupied && slot.session ? slot.session.plate : "FREE"}
              </div>
            </button>
          ))}
        </div>
      </section>

      {paidBanner && (
        <div className="flex items-center gap-2.5 rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-300">
          <CheckCircle2 className="h-5 w-5 shrink-0 text-emerald-400" />
          <span>{paidBanner}</span>
        </div>
      )}

      {errorMsg && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-300">
          {errorMsg}
        </div>
      )}

      {/* Find My Vehicle & Pay */}
      <section className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="space-y-4 rounded-2xl border border-zinc-800/80 bg-zinc-900/40 p-5 lg:col-span-6">
          <div>
            <h2 className="text-sm font-semibold text-zinc-100">
              Find My Vehicle & Pay
            </h2>
            <p className="text-xs text-zinc-500">
              Enter your license plate or tap an active vehicle below to view your bill and unlock the exit gate.
            </p>
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              setSelectedPlate(queryPlate);
              setPaidBanner(null);
            }}
            className="flex gap-2"
          >
            <div className="relative flex-1">
              <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-zinc-500" />
              <input
                type="text"
                value={queryPlate}
                onChange={(e) => {
                  setQueryPlate(e.target.value.toUpperCase());
                  setSelectedPlate("");
                }}
                placeholder="Enter plate (e.g. UP16AB1234)"
                className="w-full rounded-lg border border-zinc-800 bg-zinc-950 py-2 pl-9 pr-3 font-mono text-sm text-zinc-100 placeholder:text-zinc-600 focus:border-emerald-500 focus:outline-none"
              />
            </div>
            <button
              type="submit"
              className="rounded-lg bg-zinc-800 px-4 py-2 text-xs font-semibold text-zinc-100 hover:bg-zinc-700"
            >
              Lookup
            </button>
          </form>

          {activeSlots.length > 0 && (
            <div>
              <div className="mb-2 flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wider text-zinc-500">
                <Sparkles className="h-3 w-3 text-emerald-400" />
                Currently Parked (Quick-Tap Demo)
              </div>
              <div className="flex flex-wrap gap-2">
                {activeSlots.map((s) => (
                  <button
                    key={s.slot_id}
                    type="button"
                    onClick={() => {
                      if (s.session) {
                        setQueryPlate(s.session.plate);
                        setSelectedPlate(s.session.plate);
                        setPaidBanner(null);
                      }
                    }}
                    className={`rounded-lg border px-2.5 py-1 font-mono text-xs transition ${
                      matchedSession?.id === s.session?.id
                        ? "border-emerald-500/60 bg-emerald-500/15 text-emerald-300"
                        : "border-zinc-800 bg-zinc-950 text-zinc-300 hover:border-zinc-700"
                    }`}
                  >
                    {s.slot_id} • {s.session?.plate}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        {/* Self-Service UPI Checkout Card */}
        <div className="rounded-2xl border border-zinc-800/80 bg-zinc-900/40 p-5 lg:col-span-6">
          {matchedSession && liveStats ? (
            <div className="space-y-4">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2.5">
                  <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-zinc-800 bg-zinc-950">
                    <Car className="h-4 w-4 text-emerald-400" />
                  </div>
                  <div>
                    <div className="font-mono text-base font-bold text-zinc-100">
                      {matchedSession.plate}
                    </div>
                    <div className="text-xs text-zinc-500 uppercase">
                      Slot {matchedSession.slot_id} • {matchedSession.vehicle_type}
                    </div>
                  </div>
                </div>

                <span
                  className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-semibold uppercase ${
                    matchedSession.status === "PENDING_PAYMENT"
                      ? "border border-rose-500/40 bg-rose-500/15 text-rose-300"
                      : "border border-amber-500/30 bg-amber-500/10 text-amber-300"
                  }`}
                >
                  {matchedSession.status === "PENDING_PAYMENT" ? (
                    <>
                      <Lock className="h-3 w-3" />
                      EXIT LOCKED - PAYMENT DUE
                    </>
                  ) : (
                    <>
                      <ShieldCheck className="h-3 w-3" />
                      PARKED
                    </>
                  )}
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-5 rounded-xl border border-zinc-800 bg-zinc-950 p-4">
                <div className="rounded-lg bg-white p-2">
                  <QRCodeSVG
                    value={`upi://pay?pa=smartparking@upi&pn=AI%20Smart%20Parking&am=${liveStats.amount.toFixed(
                      2
                    )}&cu=INR&tn=${matchedSession.plate}`}
                    size={96}
                  />
                </div>

                <div className="min-w-0 flex-1 space-y-2 text-xs">
                  <div className="flex items-center justify-between text-zinc-400">
                    <span className="flex items-center gap-1">
                      <Clock className="h-3.5 w-3.5" />
                      Elapsed Duration
                    </span>
                    <span className="font-mono text-sm font-semibold tabular-nums text-zinc-100">
                      {formatDuration(liveStats.elapsedSeconds)}
                    </span>
                  </div>
                  <div className="flex items-center justify-between text-zinc-400">
                    <span>Total Amount</span>
                    <span className="text-xl font-bold tabular-nums text-emerald-400">
                      ₹{liveStats.amount.toFixed(2)}
                    </span>
                  </div>
                  <p className="text-[11px] text-zinc-500">
                    Scan UPI QR or tap below to settle & unlock the exit barrier.
                  </p>
                </div>
              </div>

              <button
                disabled={paying}
                onClick={handlePayNow}
                className="flex w-full items-center justify-center gap-2 rounded-xl bg-emerald-600 py-2.5 text-sm font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-50"
              >
                <CheckCircle2 className="h-4 w-4" />
                {paying ? "Confirming Payment..." : "Pay Now & Unlock Exit Gate"}
              </button>
            </div>
          ) : (
            <div className="flex h-full min-h-[210px] flex-col items-center justify-center text-center">
              <Car className="h-8 w-8 text-zinc-700" />
              <p className="mt-2 text-sm font-medium text-zinc-400">
                No active vehicle selected
              </p>
              <p className="mt-1 max-w-xs text-xs text-zinc-600">
                Search your license plate or click an occupied bay above to view your live parking timer and UPI checkout.
              </p>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
