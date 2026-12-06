# PEGASUS Vault Integration

The Valhalla Engineering Vault is an authoritative information source for PEGASUS.

## Controlled structure
- 00 CORPORATE
- 01 THE VALHALLA CODEX
- 02 INTELLECTUAL PROPERTY
- 03 ENGINEERING PROJECTS
- 04 HISTORICAL ARCHIVE

## Access model
PEGASUS can discover and account for files, paths, timestamps, sizes and SHA-256 hashes, then create administrative exceptions. The discovery interface is read-only.

PEGASUS must not silently delete, overwrite, approve, release, or alter engineering records.

## Deployment
Set VALHALLA_VAULT_PATH to the mounted/local Vault path for a deployment that can actually reach the Vault.

The GitHub worker cannot see a private/local Vault unless that Vault is deliberately exposed to the worker through an authorized storage mechanism. It does not pretend otherwise.

## Chain
Vault → PEGASUS → Sentinel Lieutenant → Minion → Result → Inspection → Archive

## Important deployment boundary

A Vault ZIP imported through the Streamlit console is written to the filesystem available to that running application. PEGASUS does not automatically synchronize that copy back to Google Drive, and a hosted GitHub Actions runner cannot see files on the user's PC or a locally mounted drive.

The scheduled GitHub worker can scan a Vault only when `VALHALLA_VAULT_PATH` points to a directory actually mounted and available to that worker. If it is not configured, the daily cycle checks the default portable path, reports the Vault as unavailable, and records one outstanding human exception rather than creating a new duplicate task every day.

Use **DOWNLOAD PEGASUS LEDGER + VAULT BACKUP** from the Vault Keeper tab to export the data currently present in the running application. A successful import is not a substitute for a verified backup. Confirm the backup ZIP contains the expected Vault sections before relying on it.
