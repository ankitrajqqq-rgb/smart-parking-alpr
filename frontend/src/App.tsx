import { Car, Shield } from "lucide-react";
import { BrowserRouter, NavLink, Route, Routes } from "react-router-dom";
import { AdminPortal } from "./components/AdminPortal";
import { DriverPortal } from "./components/DriverPortal";

export default function App() {
  return (
    <BrowserRouter>
      <div className="min-h-screen bg-zinc-950 text-zinc-100">
        <nav className="border-b border-zinc-800/80 bg-zinc-950">
          <div className="mx-auto flex max-w-[1600px] items-center justify-between px-5 py-2.5">
            <div className="flex items-center gap-2 text-xs font-semibold tracking-wider text-zinc-300 uppercase">
              <span className="h-2 w-2 rounded-full bg-emerald-400" />
              AI Smart Parking
            </div>

            <div className="flex items-center gap-1 rounded-lg border border-zinc-800 bg-zinc-900 p-0.5 text-xs">
              <NavLink
                to="/"
                end
                className={({ isActive }) =>
                  `flex items-center gap-1.5 rounded-md px-3 py-1.5 font-medium transition ${
                    isActive
                      ? "bg-zinc-800 text-zinc-100 shadow-sm"
                      : "text-zinc-400 hover:text-zinc-200"
                  }`
                }
              >
                <Car className="h-3.5 w-3.5" />
                Driver Portal
              </NavLink>
              <NavLink
                to="/admin"
                className={({ isActive }) =>
                  `flex items-center gap-1.5 rounded-md px-3 py-1.5 font-medium transition ${
                    isActive
                      ? "bg-zinc-800 text-zinc-100 shadow-sm"
                      : "text-zinc-400 hover:text-zinc-200"
                  }`
                }
              >
                <Shield className="h-3.5 w-3.5" />
                Admin Command Center
              </NavLink>
            </div>
          </div>
        </nav>

        <Routes>
          <Route path="/" element={<DriverPortal />} />
          <Route path="/admin" element={<AdminPortal />} />
        </Routes>
      </div>
    </BrowserRouter>
  );
}
