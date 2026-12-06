from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
RUN_DAILY = PROJECT_ROOT / "scripts" / "run_daily.py"


def run_cycle(tmp_path: Path, vault: Path) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PEGASUS_HOME"] = str(tmp_path / "PEGASUS_HOME")
    env["VALHALLA_VAULT_PATH"] = str(vault)
    return subprocess.run(
        [sys.executable, str(RUN_DAILY)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_daily_script_runs_from_outside_repository_and_reports_accessible_vault(tmp_path):
    vault = tmp_path / "vault"
    corporate = vault / "00 CORPORATE"
    corporate.mkdir(parents=True)
    (corporate / "test-record.txt").write_text("Vault access test", encoding="utf-8")

    result = run_cycle(tmp_path, vault)

    assert result.returncode == 0, result.stderr
    assert "'accessible': True" in result.stdout
    assert "'files_accounted': 1" in result.stdout


def test_missing_vault_creates_one_exception_not_a_new_task_every_day(tmp_path):
    missing_vault = tmp_path / "not-mounted"
    first = run_cycle(tmp_path, missing_vault)
    second = run_cycle(tmp_path, missing_vault)

    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr

    ledger = tmp_path / "PEGASUS_HOME" / "LEDGER"
    tasks = json.loads((ledger / "tasks.json").read_text(encoding="utf-8"))
    exceptions = [
        task for task in tasks
        if task.get("description") == "Valhalla Engineering Vault is not accessible to PEGASUS."
    ]
    assert len(exceptions) == 1
    assert exceptions[0]["priority"] == "EXCEPTION"
