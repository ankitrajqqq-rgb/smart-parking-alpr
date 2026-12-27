import { createClient, type SupabaseClient } from "@supabase/supabase-js";
import type {
  DailyRevenuePoint,
  ParkingSession,
  ParkingSettings,
  SlotSnapshot,
} from "../types";

const supabaseUrl = (import.meta.env.VITE_SUPABASE_URL || "").trim();
const supabaseAnonKey = (import.meta.env.VITE_SUPABASE_ANON_KEY || "").trim();

export const isSupabaseConfigured =
  Boolean(supabaseUrl) &&
  Boolean(supabaseAnonKey) &&
  !supabaseUrl.includes("your-project-id");

export const supabase: SupabaseClient | null = isSupabaseConfigured
  ? createClient(supabaseUrl, supabaseAnonKey)
  : null;

export const DEFAULT_SETTINGS: ParkingSettings = {
  total_slots: 12,
  rate_car: 20,
  rate_motorcycle: 10,
  rate_truck: 40,
  rate_bus: 40,
  min_charge: 10,
};

export function computeFee(
  entryTimeIso: string,
  vehicleType: string,
  settings: ParkingSettings,
  exitTimeIso?: string | null
): { durationMinutes: number; amount: number; elapsedSeconds: number } {
  const start = new Date(entryTimeIso).getTime();
  const end = exitTimeIso ? new Date(exitTimeIso).getTime() : Date.now();
  const elapsedSeconds = Math.max(0, Math.floor((end - start) / 1000));
  const durationMinutes = Math.max(1, Math.round(elapsedSeconds / 60));

  const key = `rate_${vehicleType.toLowerCase()}` as keyof ParkingSettings;
  const hourlyRate = Number(settings[key] ?? settings.rate_car);
  const raw = Math.round((durationMinutes / 60) * hourlyRate * 100) / 100;
  const amount = Math.round(Math.max(settings.min_charge, raw) * 100) / 100;
  return { durationMinutes, amount, elapsedSeconds };
}

export async function fetchCloudSnapshot(): Promise<{
  sessions: ParkingSession[];
  settings: ParkingSettings;
  slots: SlotSnapshot[];
  totalRevenue: number;
  dailyRevenue: DailyRevenuePoint[];
} | null> {
  if (!supabase) return null;

  const [{ data: sessionsRaw, error: sErr }, { data: settingsRaw }] =
    await Promise.all([
      supabase
        .from("parking_sessions")
        .select("*")
        .order("id", { ascending: false })
        .limit(200),
      supabase.from("parking_settings").select("key, value"),
    ]);

  if (sErr) throw sErr;

  const settingsMap: Record<string, string> = {};
  for (const row of settingsRaw || []) {
    settingsMap[row.key] = String(row.value);
  }
  const settings: ParkingSettings = {
    total_slots: Number(settingsMap.total_slots ?? DEFAULT_SETTINGS.total_slots),
    rate_car: Number(settingsMap.rate_car ?? DEFAULT_SETTINGS.rate_car),
    rate_motorcycle: Number(
      settingsMap.rate_motorcycle ?? DEFAULT_SETTINGS.rate_motorcycle
    ),
    rate_truck: Number(settingsMap.rate_truck ?? DEFAULT_SETTINGS.rate_truck),
    rate_bus: Number(settingsMap.rate_bus ?? DEFAULT_SETTINGS.rate_bus),
    min_charge: Number(settingsMap.min_charge ?? DEFAULT_SETTINGS.min_charge),
  };

  const sessions: ParkingSession[] = (sessionsRaw || []).map((r) => ({
    id: Number(r.id),
    plate: String(r.plate).toUpperCase(),
    vehicle_type: (r.vehicle_type || "car").toLowerCase(),
    slot_id: String(r.slot_id),
    entry_time: String(r.entry_time),
    exit_time: r.exit_time ? String(r.exit_time) : null,
    duration_minutes:
      r.duration_minutes != null ? Number(r.duration_minutes) : null,
    amount: r.amount != null ? Number(r.amount) : null,
    status: r.status,
  }));

  const activeBySlot = new Map<string, ParkingSession>();
  for (const s of sessions) {
    if (s.status !== "COMPLETED") {
      activeBySlot.set(s.slot_id, s);
    }
  }

  const slots: SlotSnapshot[] = [];
  for (let i = 1; i <= settings.total_slots; i++) {
    const slot_id = `S-${String(i).padStart(2, "0")}`;
    const active = activeBySlot.get(slot_id) ?? null;
    if (!active) {
      slots.push({
        slot_id,
        occupied: false,
        session: null,
        elapsed_seconds: 0,
        running_amount: 0,
      });
    } else {
      const calc = computeFee(
        active.entry_time,
        active.vehicle_type,
        settings,
        active.exit_time
      );
      slots.push({
        slot_id,
        occupied: true,
        session: active,
        elapsed_seconds: calc.elapsedSeconds,
        running_amount:
          active.status === "PENDING_PAYMENT" && active.amount != null
            ? active.amount
            : calc.amount,
      });
    }
  }

  let totalRevenue = 0;
  const buckets = new Map<string, DailyRevenuePoint>();
  for (const s of sessions) {
    if (s.status === "COMPLETED") {
      const amt = Number(s.amount ?? 0);
      totalRevenue += amt;
      const day = (s.exit_time || s.entry_time).slice(0, 10);
      const prev = buckets.get(day) ?? { day, revenue: 0, sessions: 0 };
      prev.revenue = Math.round((prev.revenue + amt) * 100) / 100;
      prev.sessions += 1;
      buckets.set(day, prev);
    }
  }

  const dailyRevenue = Array.from(buckets.values())
    .sort((a, b) => a.day.localeCompare(b.day))
    .slice(-7);

  return {
    sessions,
    settings,
    slots,
    totalRevenue: Math.round(totalRevenue * 100) / 100,
    dailyRevenue,
  };
}

export async function paySessionInSupabase(
  session: ParkingSession,
  settings: ParkingSettings
): Promise<void> {
  if (!supabase) throw new Error("Supabase is not configured.");
  const exitIso = session.exit_time || new Date().toISOString();
  const calc = computeFee(
    session.entry_time,
    session.vehicle_type,
    settings,
    exitIso
  );
  const finalAmount =
    session.status === "PENDING_PAYMENT" && session.amount != null
      ? session.amount
      : calc.amount;
  const finalDuration =
    session.status === "PENDING_PAYMENT" && session.duration_minutes != null
      ? session.duration_minutes
      : calc.durationMinutes;

  const { error } = await supabase
    .from("parking_sessions")
    .update({
      exit_time: exitIso,
      duration_minutes: finalDuration,
      amount: finalAmount,
      status: "COMPLETED",
    })
    .eq("id", session.id);

  if (error) throw error;
}
