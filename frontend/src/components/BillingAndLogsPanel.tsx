import { useMemo, useState } from "react";
import { CheckCircle2, Download, QrCode, Receipt, Search } from "lucide-react";
import { QRCodeSVG } from "qrcode.react";
import { edgeUrl } from "../lib/config";
import type { DailyRevenuePoint, ParkingSession, ParkingSettings } from "../types";

interface BillingAndLogsPanelProps {
  pendingPayments: ParkingSession[];
  sessions: ParkingSession[];
  dailyRevenue: DailyRevenuePoint[];
  settings: ParkingSettings;
  onConfirmPayment: (sessionId: number) => Promise<void>;
}

export function BillingAndLogsPanel({
  pendingPayments,
  sessions,
  dailyRevenue,
  settings,
  onConfirmPayment,
}: BillingAndLogsPanelProps) {
  const [search, setSearch] = useState("");
  const [payingId, setPayingId] = useState<number | null>(null);

  const activeInvoice = pendingPayments[0] ?? null;

  const filteredSessions = useMemo(() => {
    const q = search.trim().toUpperCase();
    if (!q) return sessions;
    return sessions.filter(
      (s) =>
        s.plate.toUpperCase().includes(q) ||
        s.slot_id.toUpperCase().includes(q) ||
        s.status.toUpperCase().includes(q)
    );
  }, [sessions, search]);

  const maxRev = Math.max(1, ...dailyRevenue.map((d) => d.revenue));

  const getRateForType = (vtype: string) => {
    if (vtype === "motorcycle") return settings.rate_motorcycle;
    if (vtype === "truck") return settings.rate_truck;
    if (vtype === "bus") return settings.rate_bus;
    return settings.rate_car;
  };

  return (
    <section className="flex flex-col gap-4 rounded-xl border border-zinc-800/80 bg-zinc-900/40 p-4">
      {/* Automatic Exit Invoice Panel */}
      {activeInvoice ? (
        <div className="rounded-xl border border-rose-500/40 bg-zinc-950 p-4 shadow-lg shadow-rose-950/20">
          <div className="mb-3 flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Receipt className="h-4 w-4 text-rose-400" />
              <h3 className="text-xs font-semibold uppercase tracking-wider text-rose-300">
                Exit Invoice // Payment Required
              </h3>
            </div>
            <span className="rounded bg-rose-500/20 px-2 py-0.5 font-mono text-[11px] font-semibold text-rose-300">
              {activeInvoice.slot_id}
            </span>
          </div>

          <div className="flex items-center gap-4">
            <div className="rounded-lg bg-white p-2">
              <QRCodeSVG
                value={`upi://pay?pa=smartparking@upi&pn=AI%20Smart%20Parking&am=${(
                  activeInvoice.amount ?? 0
                ).toFixed(2)}&cu=INR&tn=${activeInvoice.plate}`}
                size={88}
              />
            </div>

            <div className="min-w-0 flex-1 space-y-1 text-xs">
              <div className="font-mono text-base font-bold text-zinc-100">
                {activeInvoice.plate}
              </div>
              <div className="flex justify-between text-zinc-400">
                <span>Entry</span>
                <span className="tabular-nums text-zinc-200">
                  {activeInvoice.entry_time.slice(11)}
                </span>
              </div>
              <div className="flex justify-between text-zinc-400">
                <span>Exit</span>
                <span className="tabular-nums text-zinc-200">
                  {activeInvoice.exit_time?.slice(11) ?? "--"}
                </span>
              </div>
              <div className="flex justify-between text-zinc-400">
                <span>Duration / Tier</span>
                <span className="tabular-nums text-zinc-200">
                  {activeInvoice.duration_minutes ?? 1}m @ ₹
                  {getRateForType(activeInvoice.vehicle_type)}/hr
                </span>
              </div>
              <div className="flex justify-between border-t border-zinc-800 pt-1 text-sm font-bold text-emerald-400">
                <span>Total Due</span>
                <span className="tabular-nums">
                  ₹{(activeInvoice.amount ?? 0).toFixed(2)}
                </span>
              </div>
            </div>
          </div>

          <button
            disabled={payingId === activeInvoice.id}
            onClick={async () => {
              setPayingId(activeInvoice.id);
              try {
                await onConfirmPayment(activeInvoice.id);
              } finally {
                setPayingId(null);
              }
            }}
            className="mt-3 flex w-full items-center justify-center gap-2 rounded-lg bg-emerald-600 py-2 text-xs font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-50"
          >
            <CheckCircle2 className="h-4 w-4" />
            {payingId === activeInvoice.id
              ? "Processing..."
              : "Confirm Payment & Open Gate"}
          </button>
        </div>
      ) : (
        <div className="flex items-center justify-between rounded-lg border border-zinc-800/80 bg-zinc-950/60 px-3.5 py-2.5 text-xs text-zinc-500">
          <span className="flex items-center gap-2">
            <QrCode className="h-4 w-4 text-zinc-600" />
            No pending exit invoices
          </span>
          <span className="text-[11px] text-emerald-400/80">Gate Clear</span>
        </div>
      )}

      {/* Daily Revenue Chart */}
      <div className="rounded-lg border border-zinc-800/80 bg-zinc-950/60 p-3">
        <div className="mb-2 flex items-center justify-between">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
            Daily Revenue (₹)
          </span>
          <span className="text-[11px] text-zinc-500">Completed Sessions</span>
        </div>
        {dailyRevenue.length === 0 ? (
          <div className="py-5 text-center text-[11px] text-zinc-600">
            Complete a session to view revenue bars
          </div>
        ) : (
          <div className="flex h-20 items-end gap-2 pt-2">
            {dailyRevenue.map((d) => {
              const pct = Math.max(10, Math.round((d.revenue / maxRev) * 100));
              return (
                <div key={d.day} className="flex flex-1 flex-col items-center gap-1">
                  <div className="text-[10px] tabular-nums text-zinc-400">
                    ₹{d.revenue.toFixed(0)}
                  </div>
                  <div className="flex h-10 w-full items-end">
                    <div
                      className="w-full rounded-t bg-emerald-500/70 transition-all"
                      style={{ height: `${pct}%` }}
                    />
                  </div>
                  <div className="text-[9px] tabular-nums text-zinc-500">
                    {d.day.slice(5)}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Session Logs */}
      <div className="flex flex-1 flex-col gap-2">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
            Session Logs
          </h3>
          <a
            href={edgeUrl("/api/sessions/export")}
            className="inline-flex items-center gap-1 rounded border border-zinc-800 bg-zinc-950 px-2 py-1 text-[11px] font-medium text-zinc-300 hover:bg-zinc-800"
          >
            <Download className="h-3 w-3" />
            CSV
          </a>
        </div>

        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-zinc-500" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search plate, slot, or status..."
            className="w-full rounded-md border border-zinc-800 bg-zinc-950 py-1.5 pl-8 pr-3 text-xs text-zinc-200 placeholder:text-zinc-600 focus:border-zinc-700 focus:outline-none"
          />
        </div>

        <div className="max-h-[280px] overflow-y-auto rounded-lg border border-zinc-800/80 bg-zinc-950/60">
          <table className="w-full text-left text-[11px]">
            <thead className="sticky top-0 border-b border-zinc-800 bg-zinc-950 text-[10px] uppercase tracking-wider text-zinc-500">
              <tr>
                <th className="px-2.5 py-2">Plate</th>
                <th className="px-2 py-2">Slot</th>
                <th className="px-2 py-2">Fee</th>
                <th className="px-2.5 py-2 text-right">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800/60">
              {filteredSessions.length === 0 ? (
                <tr>
                  <td colSpan={4} className="px-3 py-6 text-center text-zinc-600">
                    No matching parking sessions
                  </td>
                </tr>
              ) : (
                filteredSessions.map((s) => (
                  <tr key={s.id} className="hover:bg-zinc-900/60">
                    <td className="px-2.5 py-2 font-mono font-semibold text-zinc-200">
                      {s.plate}
                      <div className="font-sans text-[10px] font-normal text-zinc-500">
                        {s.entry_time.slice(11)}
                      </div>
                    </td>
                    <td className="px-2 py-2 font-mono text-zinc-400">{s.slot_id}</td>
                    <td className="px-2 py-2 tabular-nums text-zinc-200">
                      {s.amount != null ? `₹${s.amount.toFixed(0)}` : "--"}
                    </td>
                    <td className="px-2.5 py-2 text-right">
                      <span
                        className={`inline-block rounded px-1.5 py-0.5 text-[9px] font-semibold uppercase ${
                          s.status === "COMPLETED"
                            ? "bg-emerald-500/10 text-emerald-400"
                            : s.status === "PENDING_PAYMENT"
                              ? "bg-rose-500/15 text-rose-300"
                              : "bg-amber-500/10 text-amber-300"
                        }`}
                      >
                        {s.status === "PENDING_PAYMENT" ? "UNPAID" : s.status}
                      </span>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}
