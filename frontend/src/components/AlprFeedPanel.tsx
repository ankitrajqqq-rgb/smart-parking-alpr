import { useRef, useState } from "react";
import {
  Camera,
  FastForward,
  LogIn,
  LogOut,
  Play,
  Sparkles,
  Upload,
  Video,
} from "lucide-react";
import { edgeUrl } from "../lib/config";
import type { AlprSnapshot, ParkingSession, VehicleType } from "../types";

interface AlprFeedPanelProps {
  alpr: AlprSnapshot;
  activeSessions: ParkingSession[];
  edgeOnline: boolean;
  onSwitchSource: (mode: "webcam" | "media" | "simulator") => Promise<void>;
  onUploadMedia: (file: File) => Promise<void>;
  onSimEntry: (plate?: string, vehicleType?: VehicleType) => Promise<void>;
  onSimExit: (plate: string) => Promise<void>;
  onFastForward: (sessionId: number, minutes: number) => Promise<void>;
}

export function AlprFeedPanel({
  alpr,
  activeSessions,
  edgeOnline,
  onSwitchSource,
  onUploadMedia,
  onSimEntry,
  onSimExit,
  onFastForward,
}: AlprFeedPanelProps) {
  const [customPlate, setCustomPlate] = useState("");
  const [vehicleType, setVehicleType] = useState<VehicleType>("car");
  const [selectedSessionId, setSelectedSessionId] = useState<number | "">("");
  const [busy, setBusy] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const det = alpr.latest_detection;
  const parkedSessions = activeSessions.filter((s) => s.status === "PARKED");

  const handleUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setBusy(true);
    try {
      await onUploadMedia(file);
    } finally {
      setBusy(false);
      e.target.value = "";
    }
  };

  const targetSessionId: number | "" =
    selectedSessionId !== ""
      ? selectedSessionId
      : parkedSessions[0]?.id ?? "";

  return (
    <section className="flex flex-col gap-4 rounded-xl border border-zinc-800/80 bg-zinc-900/40 p-4">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
            Live ALPR Feed & Controls
          </h2>
          <p className="text-[11px] text-zinc-500">
            Source:{" "}
            <span className="font-medium text-zinc-300 uppercase">
              {alpr.source_mode}
            </span>
            {alpr.media_filename && alpr.source_mode === "media"
              ? ` (${alpr.media_filename})`
              : ""}
          </p>
        </div>
        <div className="flex rounded-lg border border-zinc-800 bg-zinc-950 p-0.5 text-xs">
          {(
            [
              { id: "webcam", label: "Webcam", icon: Camera },
              { id: "media", label: "Media", icon: Video },
              { id: "simulator", label: "Simulator", icon: Play },
            ] as const
          ).map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              onClick={() => onSwitchSource(id)}
              className={`flex items-center gap-1.5 rounded-md px-2.5 py-1 font-medium transition ${
                alpr.source_mode === id
                  ? "bg-zinc-800 text-zinc-100 shadow-sm"
                  : "text-zinc-400 hover:text-zinc-200"
              }`}
            >
              <Icon className="h-3.5 w-3.5" />
              {label}
            </button>
          ))}
        </div>
      </div>

      {/* MJPEG Stream or Remote Cloud Fallback */}
      <div className="relative aspect-video w-full overflow-hidden rounded-lg border border-zinc-800 bg-zinc-950">
        {edgeOnline ? (
          <>
            <img
              src={edgeUrl("/api/video_feed")}
              alt="ALPR Camera Stream"
              className="h-full w-full object-contain"
            />
            <div className="pointer-events-none absolute left-2.5 top-2.5 flex items-center gap-1.5 rounded bg-zinc-950/80 px-2 py-1 text-[10px] font-medium uppercase tracking-wider text-zinc-300 border border-zinc-800">
              <span className="h-1.5 w-1.5 rounded-full bg-rose-500 animate-pulse" />
              MJPEG // best.pt
            </div>
          </>
        ) : (
          <div className="flex h-full flex-col items-center justify-center gap-2 p-6 text-center">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-sky-500/30 bg-sky-500/10 px-3 py-1 text-[11px] font-medium text-sky-300">
              <span className="h-1.5 w-1.5 rounded-full bg-sky-400 animate-pulse" />
              Edge Camera Offline — Cloud Sync Active
            </span>
            <p className="max-w-xs text-[11px] text-zinc-500">
              Live MJPEG video and simulator controls run on your local FastAPI edge server. Slot & payment state continues syncing via Supabase.
            </p>
          </div>
        )}
      </div>

      {/* Detected Plate Card */}
      <div className="rounded-lg border border-zinc-800 bg-zinc-950/80 p-3">
        <div className="mb-2 flex items-center justify-between">
          <span className="text-[11px] font-medium uppercase tracking-wider text-zinc-500">
            Detected Plate Card
          </span>
          {det.timestamp && (
            <span className="text-[11px] tabular-nums text-zinc-500">
              {det.timestamp}
            </span>
          )}
        </div>

        <div className="flex items-center gap-3">
          <div className="flex h-16 w-36 shrink-0 items-center justify-center overflow-hidden rounded border border-zinc-800 bg-zinc-900">
            {det.cropped_plate_b64 ? (
              <img
                src={det.cropped_plate_b64}
                alt="Cropped Plate"
                className="h-full w-full object-contain"
              />
            ) : (
              <span className="text-[10px] text-zinc-600">No plate crop</span>
            )}
          </div>

          <div className="min-w-0 flex-1 space-y-1.5">
            <div className="flex items-center gap-2">
              <span className="inline-block rounded border border-blue-500/40 bg-blue-500/10 px-2.5 py-0.5 font-mono text-sm font-bold tracking-wider text-blue-200">
                {det.formatted_plate || "WAITING..."}
              </span>
              <span className="rounded bg-zinc-800 px-2 py-0.5 text-[10px] font-medium uppercase text-zinc-300">
                {det.vehicle_type}
              </span>
            </div>

            <div className="flex items-center gap-2">
              <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-zinc-800">
                <div
                  className="h-full rounded-full bg-emerald-400 transition-all duration-300"
                  style={{ width: `${Math.round((det.confidence || 0) * 100)}%` }}
                />
              </div>
              <span className="text-[11px] font-medium tabular-nums text-zinc-400">
                {Math.round((det.confidence || 0) * 100)}% OCR
              </span>
            </div>

            <p className="truncate text-[11px] text-zinc-400">
              {det.event_message}
            </p>
          </div>
        </div>
      </div>

      {/* Source-Specific Controls */}
      {alpr.source_mode === "media" && (
        <div className="rounded-lg border border-dashed border-zinc-700 bg-zinc-950/60 p-3 text-center">
          <input
            ref={fileInputRef}
            type="file"
            accept=".mp4,.avi,.mov,.jpg,.jpeg,.png,.webp"
            className="hidden"
            onChange={handleUpload}
          />
          <button
            disabled={busy}
            onClick={() => fileInputRef.current?.click()}
            className="inline-flex items-center gap-2 rounded-lg bg-zinc-800 px-3.5 py-2 text-xs font-medium text-zinc-100 hover:bg-zinc-700 disabled:opacity-50"
          >
            <Upload className="h-3.5 w-3.5" />
            {busy ? "Uploading..." : "Upload .mp4 Video or .jpg/.png Image"}
          </button>
          <p className="mt-1.5 text-[11px] text-zinc-500">
            Frames are processed live through models/best.pt + EasyOCR
          </p>
        </div>
      )}

      {alpr.source_mode === "simulator" && (
        <div className="space-y-3 rounded-lg border border-zinc-800 bg-zinc-950/70 p-3">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-emerald-400">
              Presentation Simulator
            </span>
            <button
              onClick={() => onSimEntry(undefined, vehicleType)}
              className="inline-flex items-center gap-1.5 rounded-md bg-emerald-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-emerald-500"
            >
              <Sparkles className="h-3.5 w-3.5" />
              Spawn Random Entry
            </button>
          </div>

          <div className="flex gap-2">
            <input
              type="text"
              value={customPlate}
              onChange={(e) => setCustomPlate(e.target.value.toUpperCase())}
              placeholder="e.g. UP16AB1234"
              className="w-full rounded-md border border-zinc-800 bg-zinc-900 px-2.5 py-1.5 font-mono text-xs text-zinc-100 placeholder:text-zinc-600 focus:border-emerald-500 focus:outline-none"
            />
            <select
              value={vehicleType}
              onChange={(e) => setVehicleType(e.target.value as VehicleType)}
              className="rounded-md border border-zinc-800 bg-zinc-900 px-2 py-1.5 text-xs text-zinc-200 focus:border-emerald-500 focus:outline-none"
            >
              <option value="car">Car</option>
              <option value="motorcycle">Motorcycle</option>
              <option value="truck">Truck</option>
              <option value="bus">Bus</option>
            </select>
          </div>

          <div className="grid grid-cols-2 gap-2">
            <button
              disabled={!customPlate.trim()}
              onClick={async () => {
                await onSimEntry(customPlate.trim(), vehicleType);
                setCustomPlate("");
              }}
              className="flex items-center justify-center gap-1.5 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1.5 text-xs font-medium text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-40"
            >
              <LogIn className="h-3.5 w-3.5" />
              Trigger Entry
            </button>
            <button
              disabled={!customPlate.trim()}
              onClick={async () => {
                await onSimExit(customPlate.trim());
                setCustomPlate("");
              }}
              className="flex items-center justify-center gap-1.5 rounded-md border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-xs font-medium text-amber-300 hover:bg-amber-500/20 disabled:opacity-40"
            >
              <LogOut className="h-3.5 w-3.5" />
              Trigger Exit
            </button>
          </div>

          {parkedSessions.length > 0 && (
            <div className="border-t border-zinc-800/80 pt-2.5">
              <div className="mb-1.5 flex items-center justify-between text-[11px] text-zinc-400">
                <span className="flex items-center gap-1">
                  <FastForward className="h-3 w-3 text-zinc-400" />
                  Fast-Forward Parked Time
                </span>
                <select
                  value={targetSessionId}
                  onChange={(e) => setSelectedSessionId(Number(e.target.value))}
                  className="rounded border border-zinc-800 bg-zinc-900 px-1.5 py-0.5 font-mono text-[11px] text-zinc-200"
                >
                  {parkedSessions.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.slot_id} • {s.plate}
                    </option>
                  ))}
                </select>
              </div>
              <div className="grid grid-cols-3 gap-1.5">
                {[
                  { label: "+30m", mins: 30 },
                  { label: "+1 hr", mins: 60 },
                  { label: "+3 hrs", mins: 180 },
                ].map((opt) => (
                  <button
                    key={opt.mins}
                    disabled={!targetSessionId}
                    onClick={() => onFastForward(Number(targetSessionId), opt.mins)}
                    className="rounded border border-zinc-800 bg-zinc-900 py-1 text-[11px] font-medium text-zinc-300 hover:bg-zinc-800 disabled:opacity-40"
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
