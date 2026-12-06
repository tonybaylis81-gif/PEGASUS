from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

# Direct execution sets sys.path[0] to /scripts, not the repository root.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pegasus.autonomy import AutonomousCycle
from pegasus.core import Pegasus


def main():
    configured_vault = os.environ.get("VALHALLA_VAULT_PATH", "").strip()
    portable_home = os.environ.get("PEGASUS_HOME", "").strip()
    if configured_vault:
        vault_path = configured_vault
    else:
        root = Path(portable_home) if portable_home else Path("data")
        vault_path = str(root / "VAULT" / "VALHALLA ENGINEERING VAULT")

    ledger_path = Path(portable_home) / "LEDGER" if portable_home else Path("data") / "LEDGER"
    ledger_path.mkdir(parents=True, exist_ok=True)

    # Migrate legacy local-project ledgers once without replacing existing files.
    if not portable_home:
        legacy_data = Path("data")
        for filename in ("records.json", "documents.json", "tasks.json", "commands.json", "sentinels.json", "portable_manifest.json"):
            source = legacy_data / filename
            destination = ledger_path / filename
            if source.is_file() and not destination.exists():
                shutil.copy2(source, destination)

    result = AutonomousCycle(Pegasus(str(ledger_path)), vault_path).run()
    print(result)


if __name__ == "__main__":
    main()
