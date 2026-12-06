from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pegasus.autonomy import AutonomousCycle
from pegasus.core import Pegasus
from pegasus.google_drive import GoogleDriveStore


def main():
    configured_vault = os.environ.get("VALHALLA_VAULT_PATH", "").strip()
    portable_home = os.environ.get("PEGASUS_HOME", "").strip()
    vault_path = configured_vault or str(
        (Path(portable_home) if portable_home else Path("data"))
        / "VAULT" / "VALHALLA ENGINEERING VAULT"
    )
    ledger_path = Path(portable_home) / "LEDGER" if portable_home else Path("data") / "LEDGER"
    ledger_path.mkdir(parents=True, exist_ok=True)

    if not portable_home:
        legacy_data = Path("data")
        for filename in ("records.json", "documents.json", "tasks.json", "commands.json", "sentinels.json", "portable_manifest.json"):
            source = legacy_data / filename
            destination = ledger_path / filename
            if source.is_file() and not destination.exists():
                shutil.copy2(source, destination)

    drive_error = None
    drive_store = None
    drive_vault_id = os.environ.get("GOOGLE_DRIVE_VAULT_FOLDER_ID", "").strip()
    drive_ledger_id = os.environ.get("GOOGLE_DRIVE_LEDGER_FOLDER_ID", "").strip()
    service_account_json = os.environ.get("GOOGLE_DRIVE_SERVICE_ACCOUNT_JSON", "").strip()

    if not service_account_json or not drive_vault_id:
        drive_error = "Google Drive sync is not configured: service-account JSON and Vault folder ID are required."
    else:
        try:
            drive_store = GoogleDriveStore.from_service_account_json(service_account_json)
            if drive_ledger_id:
                drive_store.download_folder(drive_ledger_id, ledger_path, overwrite=True)
            drive_store.download_folder(drive_vault_id, vault_path, overwrite=True)
        except Exception as exc:
            drive_error = str(exc)
            drive_store = None
            print(f"Google Drive sync warning: {drive_error}")

    result = AutonomousCycle(Pegasus(str(ledger_path)), vault_path).run()

    if drive_store and drive_ledger_id:
        try:
            upload_result = drive_store.upload_folder(ledger_path, drive_ledger_id)
            print({"ledger_upload": upload_result})
        except Exception as exc:
            print(f"Google Drive ledger upload warning: {exc}")

    print({"vault_status": result, "drive_error": drive_error})


if __name__ == "__main__":
    main()
