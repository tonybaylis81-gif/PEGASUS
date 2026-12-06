# PEGASUS

**Valhalla Engineering Administrative & Command System**

PEGASUS is the administrative and record-keeping console for Valhalla Engineering. Its first duty is controlled information management: record keeping, document identification, filing, provenance, task accounting, command logging, and workflow tracking.

## Initial chain of command

PEGASUS  
→ Sentinel Lieutenant  
→ Minion / task worker  
→ Action  
→ Result  
→ Inspection  
→ Archive

## Current foundation

- Administrative record ledger with atomic JSON writes
- Document registration and provenance
- Task ledger with explicit human-authorization gates
- Command log and audit events
- Sentinel registry
- Streamlit administrative console
- Controlled Vault ZIP import that preserves originals and avoids overwriting differing files
- Vault inventory, hashing, search and reconciliation
- Explicit Vault connection status; an empty workspace is never represented as the source Vault
- Portable Ledger + Vault backup export
- Optional Google Drive service-account sync for the read-only Vault and separate PEGASUS ledger
- Daily administrative health cycle and regression tests
- Goal-to-completion workflow plans and progress tracking

## Governance principle

PEGASUS can organize, record, track and report. It does not silently authorize consequential physical work.

**Important:** task and workflow records are administrative tracking. This deployment does not yet have connected Minion workers that autonomously execute assignments. A status marked complete requires a recorded result or verification note; it is not proof of an external action unless that evidence is supplied and checked.

## Storage and deployment limits

- Local JSON ledgers are suitable for the current prototype.
- Streamlit Community Cloud's local filesystem is not durable storage. A Vault ZIP imported into a hosted app may be lost after a restart, rebuild or redeploy.
- The hosted GitHub Actions worker cannot read a user's PC or Google Drive unless a durable, authenticated storage connection is configured and mounted.
- The GitHub repository is currently public. Full operational ledgers are therefore not pushed to GitHub by default. The scheduled cycle's ledger-persistence step is opt-in only.
- A durable production deployment still requires the one-time Google Drive service-account and folder-ID configuration documented in `docs/VAULT_INTEGRATION.md`. The adapter is built, but no Drive credentials or folder IDs are currently configured in GitHub Actions.

See `docs/VAULT_INTEGRATION.md` for the current connection boundary and backup procedure.

## Run locally

```bash
pip install -r requirements.txt
streamlit run app.py
```

## Portable architecture

The removable drive can carry a portable root containing the ledger, Vault, archive, backups, manifest and bootstrap tools. A new computer supplies the computing environment.

See `PORTABLE_PEGASUS.md` for the migration and backup procedure.
