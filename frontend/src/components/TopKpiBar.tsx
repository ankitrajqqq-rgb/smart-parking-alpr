import { Activity, Car, IndianRupee, Lock, ShieldCheck, Unlock } from "lucide-react";
import type { KpiState } from "../types";

interface TopKpiBarProps {
  kpis: KpiState;
  connected: boolean;
}

export function TopKpiBar({ kpis, connected }: TopKpiBarProps) {
  const isLocked = kpis.barrier_state.includes("LOCKED");
  const isOpen = kpis.barrier_state.includes("OPEN");

  const barrierStyles = isLocked
    ? "border-rose-500/40 bg-rose-500/10 text-rose-300"
    : isOpen
      ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-300"
      : "border-zinc-700 bg-zinc-900 text-zinc-200";

  return (
    <header className="border-b border-zinc-800/80 bg-zinc-950/90 backdrop-blur-md">
      <div className="mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-4 px-5 py-3.5">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-zinc-800 bg-zinc-900">
            <Car className="h-5 w-5 text-emerald-400" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-sm font-semibold tracking-tight text-zinc-100">
                SMART PARKING // ALPR COMMAND CENTER
              </h1>
              <span
                className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-medium uppercase tracking-wider ${
                  connected
                    ? "bg-emerald-500/10 text-emerald-400 border border-emerald-500/30"
                    : "bg-amber-500/10 text-amber-400 border border-amber-500/30"
                }`}
              >
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    connected ? "bg-emerald-400 animate-pulse" : "bg-amber-400"
                  }`}
                />
                {connected ? "Live" : "Polling"}
              </span>
            </div>
            <p className="text-xs text-zinc-500">
              YOLOv8 Plate Detection (best.pt) • EasyOCR • SQLite WAL
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <KpiPill label="Capacity" value={String(kpis.total_capacity)} />
          <KpiPill
            label="Occupied"
            value={String(kpis.occupied_slots)}
            accent="text-amber-400"
          />
          <KpiPill
            label="Available"
            value={String(kpis.available_slots)}
            accent="text-emerald-400"
          />
          <KpiPill
            label="Revenue"
            value={`₹${kpis.total_revenue.toFixed(2)}`}
            icon={<IndianRupee className="h-3.5 w-3.5 text-emerald-400" />}
            accent="text-zinc-100"
          />

          <div
            className={`flex items-center gap-2.5 rounded-lg border px-3.5 py-2 transition-all duration-300 ${barrierStyles}`}
          >
            {isLocked ? (
              <Lock className="h-4 w-4 animate-pulse text-rose-400" />
            ) : isOpen ? (
              <Unlock className="h-4 w-4 animate-bounce text-emerald-400" />
            ) : (
              <ShieldCheck className="h-4 w-4 text-emerald-400" />
            )}
            <div className="leading-tight">
              <div className="text-[10px] uppercase tracking-wider opacity-70">
                Gate Barrier
              </div>
              <div className="text-xs font-semibold tracking-wide">
                {kpis.barrier_state}
              </div>
            </div>
            <Activity className="h-3.5 w-3.5 opacity-50" />
          </div>
        </div>
      </div>
    </header>
  );
}

function KpiPill({
  label,
  value,
  accent = "text-zinc-100",
  icon,
}: {
  label: string;
  value: string;
  accent?: string;
  icon?: React.ReactNode;
}) {
  return (
    <div className="flex items-center gap-2 rounded-lg border border-zinc-800/90 bg-zinc-900/70 px-3.5 py-1.5">
      <div>
        <div className="text-[10px] font-medium uppercase tracking-wider text-zinc-500">
          {label}
        </div>
        <div className={`flex items-center gap-1 text-base font-semibold tabular-nums ${accent}`}>
          {icon}
          {value}
        </div>
      </div>
    </div>
  );
}
