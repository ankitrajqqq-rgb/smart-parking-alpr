export type VehicleType = "car" | "motorcycle" | "truck" | "bus";

export type SessionStatus = "PARKED" | "PENDING_PAYMENT" | "COMPLETED";

export interface ParkingSession {
  id: number;
  plate: string;
  vehicle_type: VehicleType;
  slot_id: string;
  entry_time: string;
  exit_time: string | null;
  duration_minutes: number | null;
  amount: number | null;
  status: SessionStatus;
}

export interface SlotSnapshot {
  slot_id: string;
  occupied: boolean;
  session: ParkingSession | null;
  elapsed_seconds: number;
  running_amount: number;
}

export interface KpiState {
  total_capacity: number;
  occupied_slots: number;
  available_slots: number;
  total_revenue: number;
  barrier_state: "ENTRY READY" | "EXIT LOCKED - AWAITING PAYMENT" | "BARRIER OPEN" | string;
}

export interface LatestDetection {
  plate: string | null;
  formatted_plate: string | null;
  confidence: number;
  vehicle_type: VehicleType;
  cropped_plate_b64: string | null;
  timestamp: string | null;
  event_message: string;
}

export interface AlprSnapshot {
  source_mode: "webcam" | "media" | "simulator";
  media_filename: string | null;
  latest_detection: LatestDetection;
}

export interface ParkingSettings {
  total_slots: number;
  rate_car: number;
  rate_motorcycle: number;
  rate_truck: number;
  rate_bus: number;
  min_charge: number;
}

export interface DailyRevenuePoint {
  day: string;
  revenue: number;
  sessions: number;
}

export interface CommandCenterState {
  kpis: KpiState;
  slots: SlotSnapshot[];
  pending_payments: ParkingSession[];
  alpr: AlprSnapshot;
  settings: ParkingSettings;
  sessions: ParkingSession[];
  daily_revenue: DailyRevenuePoint[];
}
