from __future__ import annotations

import os
import sys
from pathlib import Path

# Direct execution sets sys.path[0] to /scripts, not the repository root.
# Add the project root so the packaged PEGASUS modules resolve consistently.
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
    result = AutonomousCycle(Pegasus(), vault_path).run()
    print(result)


if __name__ == "__main__":
    main()
