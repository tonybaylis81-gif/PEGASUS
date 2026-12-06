from __future__ import annotations

from datetime import datetime, timezone
from .vault import VaultInterface


class AutonomousCycle:
    """Routine administrative cycle: bookkeeping, discovery and escalation only."""

    VAULT_EXCEPTION = "Valhalla Engineering Vault is not accessible to PEGASUS."

    def __init__(self, pegasus, vault_path: str):
        self.pegasus = pegasus
        self.vault = VaultInterface(vault_path)

    def run(self) -> dict:
        today = datetime.now(timezone.utc).date().isoformat()
        title = f"PEGASUS Daily Administrative Cycle {today}"
        if not any(r.get("title") == title for r in self.pegasus._read("records")):
            self.pegasus.create_record(title, "Administrative")

        status = self.vault.status()
        self.pegasus.record_event("VAULT_SCAN", status)

        if not status["accessible"]:
            tasks = self.pegasus._read("tasks")
            open_exception_exists = any(
                task.get("description") == self.VAULT_EXCEPTION
                and task.get("priority") == "EXCEPTION"
                and task.get("status") not in {"COMPLETE", "CANCELLED"}
                for task in tasks
            )
            if not open_exception_exists:
                self.pegasus.create_exception(self.VAULT_EXCEPTION, "Human")
        return status
