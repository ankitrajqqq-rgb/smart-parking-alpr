from __future__ import annotations


class ParkingManager:
    """In-memory parking slot allocator synchronized with SQLite on startup."""

    def __init__(self, total_slots: int) -> None:
        if not isinstance(total_slots, int) or not (1 <= total_slots <= 500):
            raise ValueError(f"total_slots must be between 1 and 500, got {total_slots!r}")
        self.total_slots = total_slots
        self.available_slots = list(range(1, total_slots + 1))
        self.occupied: dict[str, int] = {}  # plate -> slot

    def sync_from_db(self, active_sessions: list[tuple[str, int]]) -> None:
        """Restore occupied slots from active (`exit_time IS NULL`) DB sessions."""
        self.available_slots = list(range(1, self.total_slots + 1))
        self.occupied.clear()

        for plate, slot in active_sessions:
            if slot is None or not (1 <= int(slot) <= self.total_slots):
                continue
            slot_num = int(slot)
            if plate in self.occupied or slot_num not in self.available_slots:
                continue
            self.occupied[plate] = slot_num
            self.available_slots.remove(slot_num)

        self.available_slots.sort()

    def assign_slot(self, plate: str) -> int | None:
        """Assign the lowest free slot, or return existing slot if already parked."""
        if plate in self.occupied:
            return self.occupied[plate]

        if not self.available_slots:
            return None

        slot = self.available_slots.pop(0)
        self.occupied[plate] = slot
        return slot

    def release_slot(self, plate: str) -> int | None:
        """Release a parked vehicle's slot back to the sorted pool."""
        if plate in self.occupied:
            slot = self.occupied.pop(plate)
            if 1 <= slot <= self.total_slots and slot not in self.available_slots:
                self.available_slots.append(slot)
                self.available_slots.sort()
            return slot
        return None

    def get_status(self) -> dict[str, int]:
        return {
            "total": self.total_slots,
            "available": len(self.available_slots),
            "occupied": len(self.occupied),
        }
