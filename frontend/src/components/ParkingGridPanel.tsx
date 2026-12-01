import { useEffect, useState } from "react";
import { Bike, Bus, Car, Clock, LogOut, Truck } from "lucide-react";
import type { SlotSnapshot, VehicleType } from "../types";

interface ParkingGridPanelProps {
  slots: SlotSnapshot[];
  onTriggerExit: (sessionId: number) => Promise<void>;
}

function formatDuration(totalSeconds: number): string {
  const hrs = Math.floor(totalSeconds / 3600);
  const mins = Math.floor((totalSeconds % 3600) / 60);
  const secs = totalSeconds % 60;
  return `${String(hrs).padStart(2, "0")}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

function VehicleIcon({ type }: { type: VehicleType }) {
  if (type === "motorcycle") return <Bike className="h-4 w-4" />;
  if (type === "truck") return <Truck className="h-4 w-4" />;
  if (type === "bus") return <Bus className="h-4 w-4" />;
  return <Car className="h-4 w-4" />;
}

export function ParkingGridPanel({ slots, onTriggerExit }: ParkingGridPanelProps) {
  const [tickOffset, setTickOffset] = useState(0);

  useEffect(() => {
    setTickOffset(0);
    const id = setInterval(() => setTickOffset((t) => t + 1), 1000);
    return () => clearInterval(id);
  }, [slots]);

  return (
    <section className="flex flex-col gap-4 rounded-xl border border-zinc-800/80 bg-zinc-900/40 p-4">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
            Interactive 2D Parking Lot Grid
          </h2>
          <p className="text-[11px] text-zinc-500">
            Click an occupied slot to trigger an immediate Exit Scan
          </p>
        </div>
        <div className="flex items-center gap-3 text-[11px] text-zinc-400">
          <span className="flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-emerald-400" />
            Free
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-amber-400" />
            Parked
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-rose-400" />
            Pending Pay
          </span>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
        {slots.map((slot) => {
          if (!slot.occupied || !slot.session) {
            return (
              <div
                key={slot.slot_id}
                className="flex min-h-[126px] flex-col justify-between rounded-lg border border-emerald-500/20 bg-emerald-500/[0.04] p-3 transition hover:border-emerald-500/40"
              >
                <div className="flex items-center justify-between">
                  <span className="font-mono text-xs font-semibold text-zinc-300">
                    {slot.slot_id}
                  </span>
                  <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-emerald-400">
                    FREE
                  </span>
                </div>
                <div className="my-auto text-center text-[11px] text-zinc-600">
                  Available Bay
                </div>
              </div>
            );
          }

          const s = slot.session;
          const isPending = s.status === "PENDING_PAYMENT";
          const liveSeconds = isPending
            ? slot.elapsed_seconds
            : slot.elapsed_seconds + tickOffset;

          return (
            <button
              key={slot.slot_id}
              onClick={() => !isPending && onTriggerExit(s.id)}
              title={
                isPending
                  ? "Awaiting payment in Exit Invoice panel"
                  : `Click to trigger Exit Scan for ${s.plate}`
              }
              className={`group flex min-h-[126px] flex-col justify-between rounded-lg border p-3 text-left transition ${
                isPending
                  ? "border-rose-500/40 bg-rose-500/10 cursor-default"
                  : "border-amber-500/30 bg-zinc-900/90 hover:border-amber-400/60 hover:bg-zinc-900"
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="font-mono text-xs font-semibold text-zinc-200">
                  {slot.slot_id}
                </span>
                <span
                  className={`flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase ${
                    isPending
                      ? "bg-rose-500/20 text-rose-300"
                      : "bg-amber-500/15 text-amber-300"
                  }`}
                >
                  <VehicleIcon type={s.vehicle_type} />
                  {isPending ? "PAYING" : s.vehicle_type}
                </span>
              </div>

              <div className="my-1.5">
                <div className="font-mono text-sm font-bold tracking-wide text-zinc-100">
                  {s.plate}
                </div>
                <div className="mt-1 flex items-center justify-between text-[11px] text-zinc-400">
                  <span className="flex items-center gap-1 tabular-nums">
                    <Clock className="h-3 w-3 text-zinc-500" />
                    {formatDuration(liveSeconds)}
                  </span>
                  <span className="font-semibold tabular-nums text-emerald-400">
                    ₹{slot.running_amount.toFixed(0)}
                  </span>
                </div>
              </div>

              {!isPending && (
                <div className="flex items-center justify-end gap-1 text-[10px] font-medium text-zinc-500 group-hover:text-amber-300">
                  <LogOut className="h-3 w-3" />
                  Exit Scan
                </div>
              )}
            </button>
          );
        })}
      </div>
    </section>
  );
}
