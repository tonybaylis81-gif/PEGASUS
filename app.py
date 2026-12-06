import os
import json
import hashlib
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

import streamlit as st
from pegasus.core import Pegasus
from pegasus.portable import initialize_portable_root, backup_portable
from pegasus.vault_keeper import VaultKeeper
from pegasus.google_drive import GoogleDriveStore
from pegasus.workflow import WorkflowLedger, STATUSES
from hydrogen_intel import scan_hydrogen, build_report
from vast_cash_monitor import run_vast_cash_sentinel, VAST_CASH_URL, VAST_CASH_REPO

st.set_page_config(page_title="PEGASUS", page_icon="🪽", layout="wide")

def _setting(name, default=""):
    """Read deployment settings from environment first, then Streamlit Secrets."""
    value = os.environ.get(name)
    if value:
        return value
    try:
        value = st.secrets.get(name, default)
    except Exception:
        value = default
    return value or default


home = _setting("PEGASUS_HOME")
if home:
    initialize_portable_root(home)
    vault_default = os.path.join(home, "VAULT", "VALHALLA ENGINEERING VAULT")
    ledger_path = os.path.join(home, "LEDGER")
else:
    vault_default = os.path.join("data", "VAULT", "VALHALLA ENGINEERING VAULT")
    ledger_path = os.path.join("data", "LEDGER")

vault_path = _setting("VALHALLA_VAULT_PATH", vault_default)
drive_service_account_json = _setting("GOOGLE_DRIVE_SERVICE_ACCOUNT_JSON")
drive_vault_folder_id = _setting("GOOGLE_DRIVE_VAULT_FOLDER_ID")
drive_ledger_folder_id = _setting("GOOGLE_DRIVE_LEDGER_FOLDER_ID")
drive_store = None
drive_error = None
drive_sync_summary = {}
vault_drive_file_count = int(st.session_state.get("vault_drive_file_count", 0))

# Safely migrate legacy core ledgers from data/ into the unified data/LEDGER
# directory once. Existing destination files are never overwritten.
if not home:
    legacy_data = Path("data")
    target_ledger = Path(ledger_path)
    target_ledger.mkdir(parents=True, exist_ok=True)
    for filename in ("records.json", "documents.json", "tasks.json", "commands.json", "sentinels.json", "portable_manifest.json"):
        source = legacy_data / filename
        destination = target_ledger / filename
        if source.is_file() and not destination.exists():
            shutil.copy2(source, destination)

# If configured, restore the authoritative Vault and ledger from Google Drive
# before opening the local JSON ledgers. The remote Vault remains read-only.
if drive_service_account_json and drive_vault_folder_id:
    try:
        drive_store = GoogleDriveStore.from_service_account_json(drive_service_account_json)
        if not st.session_state.get("drive_bootstrapped"):
            if drive_ledger_folder_id:
                drive_sync_summary["ledger_download"] = drive_store.download_folder(
                    drive_ledger_folder_id, ledger_path, overwrite=True
                )
            drive_sync_summary["vault_download"] = drive_store.download_folder(
                drive_vault_folder_id, vault_path, overwrite=True
            )
            vault_drive_file_count = sum(
                drive_sync_summary["vault_download"].get(key, 0)
                for key in ("downloaded", "unchanged", "preserved_collisions")
            )
            st.session_state["vault_drive_file_count"] = vault_drive_file_count
            st.session_state["drive_bootstrapped"] = True
    except Exception as exc:
        drive_error = str(exc)
        drive_store = None

vault_path_object = Path(vault_path).expanduser()
vault_file_count = sum(1 for item in vault_path_object.rglob("*") if item.is_file()) if vault_path_object.is_dir() else 0
vault_connected = vault_file_count > 0
vault_drive_connected = bool(drive_store and vault_drive_file_count > 0)
pegasus = Pegasus(ledger_path)
vault_keeper = VaultKeeper(vault_path, ledger_path)
workflow_ledger = WorkflowLedger(ledger_path)

# Automatically hash and register the connected Vault once per app session.
if vault_connected and not st.session_state.get("vault_auto_inventory"):
    try:
        initial_inventory = vault_keeper.inventory()
        drive_sync_summary["vault_inventory"] = {"files_registered": len(initial_inventory)}
        st.session_state["vault_auto_inventory"] = True
    except Exception as exc:
        drive_error = drive_error or f"Initial Vault inventory failed: {exc}"

# Hydrogen intelligence is scanned on demand from the web.
# The always-on background watcher is handled by GitHub Actions.
hydrogen_base = home or os.path.join("data")
if "hydrogen_scan" not in st.session_state:
    st.session_state.hydrogen_scan = {
        "scanned_at": "Not yet scanned",
        "articles": [],
        "errors": [],
        "feed_count": 0,
    }

if "vast_cash_sentinel" not in st.session_state:
    st.session_state.vast_cash_sentinel = None


def create_portable_backup_bytes():
    """Create a downloadable backup of the current PEGASUS ledger and Vault."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "PEGASUS"
        initialize_portable_root(root)
        ledger_source = Path(ledger_path)
        vault_source = Path(vault_path)
        if ledger_source.exists():
            shutil.copytree(ledger_source, root / "LEDGER", dirs_exist_ok=True)
        # In local-project mode, Pegasus core JSON ledgers live in data/ while
        # Vault Keeper's register/audit files live in data/LEDGER.
        core_ledger_source = Path(pegasus.data_dir)
        if core_ledger_source.exists():
            for ledger_file in core_ledger_source.glob("*.json"):
                if ledger_file.is_file():
                    shutil.copy2(ledger_file, root / "LEDGER" / ledger_file.name)
        if home:
            for folder_name in ("CORE", "ARCHIVE", "BACKUPS", "PEGASUS_BOOTSTRAP"):
                source_folder = Path(home) / folder_name
                if source_folder.is_dir():
                    shutil.copytree(source_folder, root / folder_name, dirs_exist_ok=True)
            source_manifest = Path(home) / "portable_manifest.json"
            if source_manifest.is_file():
                shutil.copy2(source_manifest, root / "portable_manifest.json")
        if vault_source.exists():
            shutil.copytree(
                vault_source,
                root / "VAULT" / "VALHALLA ENGINEERING VAULT",
                dirs_exist_ok=True,
            )
        total_bytes = sum(
            path.stat().st_size for path in root.rglob("*") if path.is_file()
        )
        if total_bytes > 500 * 1024 * 1024:
            raise ValueError("The backup exceeds the 500 MB download safety limit.")
        archive_path = backup_portable(root, Path(tmp) / "PEGASUS_BACKUP")
        return Path(archive_path).read_bytes()

def _zip_member_sha256(zf, member):
    digest = hashlib.sha256()
    with zf.open(member) as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _file_sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _available_import_path(destination, reserved):
    """Choose a clearly labelled, unused name without replacing an existing file."""
    number = 2
    while True:
        candidate = destination.with_name(
            f"{destination.stem}__PEGASUS_IMPORT_{number}{destination.suffix}"
        )
        if not candidate.exists() and candidate not in reserved:
            return candidate
        number += 1


def ingest_vault_zip(uploaded_zip):
    """Import safely; skip identical files and preserve differing name collisions."""
    target = Path(vault_path).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    if uploaded_zip.size > 500 * 1024 * 1024:
        raise ValueError("The ZIP file exceeds the 500 MB upload limit.")

    imported = 0
    skipped_identical = 0
    renamed_collisions = 0

    with tempfile.TemporaryDirectory() as tmp:
        zip_path = Path(tmp) / "vault.zip"
        zip_path.write_bytes(uploaded_zip.getbuffer())
        with zipfile.ZipFile(zip_path) as zf:
            members = zf.infolist()
            if len(members) > 10000:
                raise ValueError("Vault package contains too many entries.")
            total_uncompressed = sum(max(0, m.file_size) for m in members)
            if total_uncompressed > 500 * 1024 * 1024:
                raise ValueError("Vault package exceeds the 500 MB safety limit.")

            file_members = [m for m in members if not m.is_dir()]
            first_parts = [
                m.filename.replace("\\", "/").strip("/").split("/")[0]
                for m in file_members
            ]
            strip_root = bool(first_parts) and all(
                part.casefold() == "valhalla engineering vault".casefold()
                for part in first_parts
            )

            planned = []
            reserved = set()
            for member in members:
                name = member.filename.replace("\\", "/").strip("/")
                parts = Path(name).parts
                if not name or name.startswith("/") or any(
                    part in ("", ".", "..") for part in parts
                ):
                    if name:
                        raise ValueError(f"Unsafe path in Vault package: {member.filename}")
                    continue
                if strip_root:
                    if len(parts) == 1:
                        continue
                    name = str(Path(*parts[1:]))

                destination = (target / name).resolve()
                if destination != target and target not in destination.parents:
                    raise ValueError(f"Unsafe destination in Vault package: {member.filename}")
                unix_mode = (member.external_attr >> 16) & 0o170000
                if unix_mode == 0o120000:
                    raise ValueError(f"Symbolic links are not allowed: {member.filename}")

                if member.is_dir():
                    planned.append(("directory", member, destination))
                    continue

                incoming_hash = _zip_member_sha256(zf, member)
                if destination.exists():
                    if not destination.is_file():
                        raise ValueError(f"A folder already occupies this file path: {name}")
                    if _file_sha256(destination) == incoming_hash:
                        skipped_identical += 1
                        continue
                    destination = _available_import_path(destination, reserved)
                    renamed_collisions += 1
                elif destination in reserved:
                    destination = _available_import_path(destination, reserved)
                    renamed_collisions += 1

                reserved.add(destination)
                planned.append(("file", member, destination))

            # All archive paths and collisions are checked before any file is written.
            for kind, member, destination in planned:
                if kind == "directory":
                    destination.mkdir(parents=True, exist_ok=True)
                else:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(member) as source, destination.open("xb") as output:
                        shutil.copyfileobj(source, output)
                    imported += 1

    return {
        "imported": imported,
        "skipped_identical": skipped_identical,
        "renamed_collisions": renamed_collisions,
        "total_files": sum(1 for p in target.rglob("*") if p.is_file()),
    }

st.title("🪽 PEGASUS")
st.caption("Valhalla Engineering Administrative & Command System")
st.divider()

st.markdown("## UPLOAD YOUR VALHALLA ENGINEERING VAULT")
st.caption("Choose the ZIP downloaded from Google Drive, or drag and drop it below. The Google Drive original is unchanged. On Community Cloud, an imported copy in local app storage may disappear after a restart or redeploy.")
vault_upload = st.file_uploader(
    "Drop your Vault ZIP here, or browse files",
    type=["zip"],
    key="main_vault_zip_upload",
)
if st.button(
    "⬆️  IMPORT VAULT INTO PEGASUS",
    type="primary",
    use_container_width=True,
    disabled=vault_upload is None,
    key="main_import_vault",
):
    try:
        with st.spinner("PEGASUS is safely importing your Vault..."):
            result = ingest_vault_zip(vault_upload)
            refreshed = vault_keeper.inventory()
            st.session_state["vault_auto_inventory"] = True
        st.success(
            f"Vault import complete. {result['imported']} new files imported; "
            f"{result['skipped_identical']} identical files skipped; "
            f"{result['renamed_collisions']} differing name collisions preserved "
            f"with __PEGASUS_IMPORT labels. {len(refreshed)} files registered."
        )
        st.rerun()
    except Exception as exc:
        st.error(f"Vault import stopped: {exc}")

col1, col2, col3, col4, col5 = st.columns(5)
col1.metric("Records", pegasus.count("records"))
col2.metric("Documents", pegasus.count("documents"))
col3.metric("Tasks", pegasus.count("tasks"))
col4.metric("Sentinels", pegasus.count("sentinels"))
col5.metric("Vault Files", len(vault_keeper.register()) if vault_connected else "NOT CONNECTED")

st.caption(f"Pegasus data directory: {ledger_path}")
if vault_drive_connected:
    st.success(f"VALHALLA ENGINEERING VAULT CONNECTED THROUGH GOOGLE DRIVE: {Path(vault_path).expanduser().resolve()} ({vault_drive_file_count} source files synchronized)")
elif vault_connected:
    st.warning(f"A local Vault copy is present at {Path(vault_path).expanduser().resolve()}, but a live Google Drive source has not been verified.")
elif drive_store:
    st.warning("Google Drive credentials are accepted, but the configured Vault folder returned no files.")
else:
    st.warning("VALHALLA ENGINEERING VAULT NOT CONNECTED. Pegasus is showing its own workspace, not your source Vault. Configure a mounted path or the Google Drive connection below. Streamlit Community Cloud local files are not durable storage.")

if drive_error:
    st.error(f"Google Drive connection failed: {drive_error}")
elif vault_drive_connected and drive_ledger_folder_id:
    st.success("Google Drive Vault + PEGASUS ledger synchronization is configured.")
elif vault_drive_connected:
    st.warning("Google Drive Vault sync is active, but durable PEGASUS ledger storage is not configured. Set GOOGLE_DRIVE_LEDGER_FOLDER_ID.")
elif drive_store:
    st.warning("Google Drive authentication succeeded, but the configured Vault folder is empty or contains no downloadable files.")
else:
    st.info("Google Drive synchronization is not configured. This app is currently using local application storage only.")

tabs = st.tabs(["Command", "HYDROGEN INTELLIGENCE", "Records", "Documents", "Tasks", "Sentinels", "VAULT KEEPER", "Workflows"])

with tabs[0]:
    st.subheader("Command Console")
    st.info("Pegasus is the administrative authority and record keeper. Operational release remains subject to human authorization.")
    command = st.text_area("Command / instruction", placeholder="Enter a task, directive, or administrative instruction...")
    if st.button("Log Command", type="primary"):
        if command.strip():
            item = pegasus.log_command(command.strip())
            st.success(f"Command logged: {item['id']}")
        else:
            st.warning("Enter a command first.")

    st.divider()
    st.subheader("⚒️ VAST CASH COMMAND & SENTINEL")
    st.caption("Pegasus can launch the VAST CASH web application and perform a read-only health check of the application, GitHub repository, and optional Alpaca PAPER account.")
    vc1, vc2 = st.columns(2)
    with vc1:
        st.link_button("🚀 OPEN / RUN VAST CASH", VAST_CASH_URL, use_container_width=True)
        st.caption(f"VAST CASH application: {VAST_CASH_URL}")
    with vc2:
        if st.button("🛡️ RUN VAST CASH SENTINEL", type="primary", use_container_width=True):
            with st.spinner("PEGASUS is checking VAST CASH..."):
                st.session_state.vast_cash_sentinel = run_vast_cash_sentinel()

    sentinel = st.session_state.vast_cash_sentinel
    if sentinel:
        state = sentinel["state"]
        if state == "GREEN":
            st.success("🟢 VAST CASH SENTINEL: GREEN")
        elif state == "AMBER":
            st.warning("🟡 VAST CASH SENTINEL: AMBER")
        else:
            st.error("🔴 VAST CASH SENTINEL: RED")

        web = sentinel["web"]
        gh = sentinel["github"]
        paper = sentinel["paper"]
        a, b, c = st.columns(3)
        a.metric("VAST CASH WEB", "ONLINE" if web["online"] else "OFFLINE")
        b.metric("VAST CASH CODE", gh.get("sha") or "UNAVAILABLE")
        if paper.get("configured") and paper.get("connected"):
            c.metric("PAPER API", "CONNECTED")
        elif paper.get("configured"):
            c.metric("PAPER API", "ERROR")
        else:
            c.metric("PAPER API", "NOT CONFIGURED")

        with st.expander("VAST CASH Sentinel details"):
            st.write({
                "Web monitor": web,
                "GitHub monitor": gh,
                "Alpaca PAPER monitor": paper,
                "Repository": VAST_CASH_REPO,
            })
    else:
        st.info("VAST CASH Sentinel has not been run yet.")

with tabs[1]:
    st.subheader("VALHALLA HYDROGEN COMMAND")
    st.caption("PEGASUS is launched on the World Wide Web through Streamlit. The background hydrogen watch runs independently through GitHub Actions.")

    # Remote watcher controls. Set these in Streamlit Secrets:
    # GITHUB_TOKEN = a GitHub token with Actions write access to this repository.
    github_token = st.secrets.get("GITHUB_TOKEN", "")
    repo = st.secrets.get("GITHUB_REPOSITORY", "tonybaylis81-gif/PEGASUS")
    workflow_file = "hydrogen-watch.yml"

    online_col, alert_col = st.columns(2)
    online_col.success("🟢 PEGASUS WEB CONTROL: ONLINE")
    if github_token:
        alert_col.success("🟢 HYDROGEN WATCH: REMOTE CONTROL ENABLED")
    else:
        alert_col.warning("🟡 HYDROGEN WATCH: add GITHUB_TOKEN to Streamlit Secrets for remote launch")

    if github_token:
        if st.button("🚀 LAUNCH HYDROGEN WATCH NOW", type="primary"):
            import json
            import urllib.request

            url = f"https://api.github.com/repos/{repo}/actions/workflows/{workflow_file}/dispatches"
            payload = json.dumps({"ref": "main"}).encode()
            request = urllib.request.Request(
                url,
                data=payload,
                method="POST",
                headers={
                    "Authorization": f"Bearer {github_token}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                    "Content-Type": "application/json",
                    "User-Agent": "PEGASUS-Valhalla-Web-Control/1.0",
                },
            )
            try:
                with urllib.request.urlopen(request, timeout=20) as response:
                    if response.status == 204:
                        st.success("🚀 PEGASUS HYDROGEN WATCH LAUNCHED. GitHub is now running the scan.")
                    else:
                        st.warning(f"GitHub accepted the request with HTTP {response.status}.")
            except Exception as exc:
                st.error(f"Launch failed: {exc}")

    st.markdown("### Local Intelligence Console")
    scan = st.session_state.hydrogen_scan
    if scan["articles"]:
        st.info(f"Showing the latest local scan: {scan['scanned_at']}")
    else:
        st.info("No local scan has been run yet. The background GitHub watcher remains independent.")

    c1, c2, c3 = st.columns(3)
    c1.metric("Items collected", len(scan["articles"]))
    c2.metric("Sources scanned", scan["feed_count"])
    c3.metric("Source errors", len(scan["errors"]))

    if st.button("SCAN HYDROGEN FROM WEB NOW"):
        with st.spinner("PEGASUS is scanning hydrogen intelligence sources..."):
            st.session_state.hydrogen_scan = scan_hydrogen()
        st.rerun()

    report_markdown = build_report(scan)
    st.markdown("### READABLE VALHALLA HYDROGEN REPORT")
    st.caption("Click OPEN SOURCE on any intelligence item to read the original source.")
    with st.container(border=True):
        st.markdown(report_markdown, unsafe_allow_html=False)

    st.download_button(
        "DOWNLOAD CURRENT VALHALLA HYDROGEN REPORT",
        report_markdown,
        "VALHALLA_HYDROGEN_REPORT.md",
        "text/markdown",
    )

    st.markdown("### Latest Hydrogen Intelligence")
    st.dataframe(scan["articles"], use_container_width=True, hide_index=True)

    if scan["errors"]:
        with st.expander("Source connection errors"):
            st.write(scan["errors"])

    st.markdown("### Archived Reports")
    report_dir = Path(hydrogen_base) / "HYDROGEN_REPORTS"
    if report_dir.exists():
        reports = sorted(report_dir.glob("VHR_*.md"), reverse=True)
        for report_path in reports[:20]:
            st.write(report_path.name)

with tabs[2]:
    st.subheader("Record Ledger")
    st.dataframe(pegasus.list_items("records"), use_container_width=True, hide_index=True)
    with st.form("record_form"):
        title = st.text_input("Record title")
        category = st.selectbox("Category", ["Corporate", "Engineering", "Intellectual Property", "Project", "Test", "Financial", "Administrative"])
        submitted = st.form_submit_button("Create Record")
        if submitted and title.strip():
            item = pegasus.create_record(title.strip(), category)
            st.success(f"Record created: {item['id']}")

with tabs[3]:
    st.subheader("Document Accountant")
    st.caption("Documents receive stable identifiers, categories, status, and provenance.")
    st.dataframe(pegasus.list_items("documents"), use_container_width=True, hide_index=True)
    with st.form("document_form"):
        title = st.text_input("Document title")
        category = st.selectbox("Document category", ["Drawing", "Specification", "Report", "Patent", "Policy", "Procedure", "Correspondence", "Other"])
        status = st.selectbox("Status", ["Draft", "Review", "Approved", "Superseded", "Archived"])
        submitted = st.form_submit_button("Register Document")
        if submitted and title.strip():
            item = pegasus.register_document(title.strip(), category, status)
            st.success(f"Document registered: {item['id']}")

with tabs[4]:
    st.subheader("Task Ledger & Approval Queue")
    st.caption("PEGASUS records assignments and tracks verified progress. This deployment does not yet have autonomous Minion workers; task status updates are administrative tracking, not proof of automated execution.")
    with st.form("task_form"):
        description = st.text_input("Task")
        assignee = st.selectbox("Assign to", ["Pegasus", "Sentinel Lieutenant", "Minion", "Human"])
        submitted = st.form_submit_button("Create Task")
        if submitted and description.strip():
            item = pegasus.create_task(description.strip(), assignee)
            st.success(f"Task created: {item['id']} | Status: {item['status']}")
            st.rerun()

    task_items = pegasus.list_items("tasks")
    if task_items:
        st.dataframe(task_items, use_container_width=True, hide_index=True)
        task_ids = [item["id"] for item in task_items]
        selected_task_id = st.selectbox("Select task to administer", task_ids)
        selected_task = next(item for item in task_items if item["id"] == selected_task_id)
        st.write({
            "Task": selected_task["description"],
            "Assigned to": selected_task["assignee"],
            "Status": selected_task["status"],
            "Authorization": selected_task.get("authorization_status", "LEGACY / NOT SET"),
            "Execution mode": selected_task.get("execution_mode", "LEGACY TASK"),
        })
        if selected_task.get("human_authorization_required") and selected_task.get("authorization_status") != "APPROVED":
            with st.form("task_authorization_form"):
                st.warning("This delegated task is held until human authority approves it.")
                confirm_authority = st.checkbox("I authorize this task to enter the work queue.")
                authorize = st.form_submit_button("AUTHORIZE TASK")
                if authorize:
                    if confirm_authority:
                        pegasus.authorize_task(selected_task_id, "Founder / Human Authority")
                        st.success("Task authorized and placed in the queue.")
                        st.rerun()
                    else:
                        st.error("Authorization checkbox is required.")
        else:
            allowed_statuses = ["QUEUED", "IN_PROGRESS", "BLOCKED_APPROVAL", "COMPLETE", "FAILED", "CANCELLED"]
            current_status = selected_task.get("status", "QUEUED")
            with st.form("task_update_form"):
                new_status = st.selectbox(
                    "Update task status",
                    allowed_statuses,
                    index=allowed_statuses.index(current_status) if current_status in allowed_statuses else 0,
                )
                result_note = st.text_area("Work result / verification note")
                update = st.form_submit_button("UPDATE TASK RECORD")
                if update:
                    try:
                        pegasus.update_task(selected_task_id, new_status, result_note)
                        st.success("Task record updated and audit event written.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Task update rejected: {exc}")
    else:
        st.info("No tasks have been entered yet.")

with tabs[5]:
    st.subheader("Chain of Command")
    st.markdown("""
    **PEGASUS** → administrative authority, records, filing, accounting, task orchestration  
    **SENTINEL LIEUTENANT** → delegated project/discipline command  
    **MINION** → parallel execution worker under a Sentinel  
    **HUMAN AUTHORITY** → required approval for consequential release and physical testing
    """)
    st.dataframe(pegasus.list_items("sentinels"), use_container_width=True, hide_index=True)


with tabs[6]:
    st.subheader("VALHALLA ENGINEERING VAULT")
    st.caption("Inventory, verify, search and reconcile the existing Vault. PEGASUS does not move, rename or delete Vault files without human authorization.")
    if not vault_connected:
        st.error("Vault connection is not established. Inventory and reconciliation are disabled until the actual Vault folder is mounted or imported.")
        st.code('VALHALLA_VAULT_PATH = "/path/to/VALHALLA ENGINEERING VAULT"')
    else:
        st.caption(f"Connected Vault path: {Path(vault_path).expanduser().resolve()}")
    if not vault_connected:
        st.info("A complete Ledger + Vault backup is disabled until the real Vault folder is connected.")
    if st.button("PREPARE PEGASUS LEDGER + VAULT BACKUP", use_container_width=True, disabled=not vault_connected):
        try:
            with st.spinner("Preparing a complete portable backup..."):
                backup_bytes = create_portable_backup_bytes()
            st.download_button(
                "DOWNLOAD PREPARED PEGASUS BACKUP",
                data=backup_bytes,
                file_name=f"PEGASUS_BACKUP_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip",
                mime="application/zip",
                use_container_width=True,
            )
        except Exception as exc:
            st.error(f"Backup could not be prepared: {exc}")

    action_col, reconcile_col = st.columns(2)
    if action_col.button("SCAN / REFRESH VAULT INVENTORY", type="primary", use_container_width=True, disabled=not vault_connected):
        with st.spinner("PEGASUS is hashing and registering Vault files..."):
            inventory = vault_keeper.inventory()
        st.success(f"Vault inventory refreshed: {len(inventory)} files registered.")
        st.rerun()

    if reconcile_col.button("RUN VAULT RECONCILIATION", use_container_width=True, disabled=not vault_connected):
        with st.spinner("Checking duplicates, filing sections and numbering candidates..."):
            report = vault_keeper.reconcile()
        st.session_state["vault_reconciliation"] = report

    if "vault_reconciliation" in st.session_state:
        st.markdown("### Reconciliation report")
        st.json(st.session_state["vault_reconciliation"])

    st.markdown("### Search registered files")
    search_term = st.text_input("Filename or folder term", key="vault_search_term")
    if search_term.strip():
        matches = vault_keeper.search(search_term)
        st.dataframe(matches, use_container_width=True, hide_index=True)
        if not matches:
            st.info("No matching files in the current register.")

    st.markdown("### Registered Vault files")
    registered_files = vault_keeper.register()
    if registered_files:
        st.dataframe(registered_files, use_container_width=True, hide_index=True)
    else:
        st.info("No files have been registered yet. Run SCAN / REFRESH VAULT INVENTORY after connecting or importing the Vault.")

with tabs[7]:
    st.subheader("Goal-to-Completion Workflows")
    st.caption(
        "Record a goal, break it into ordered steps, track progress, and keep an audit trail. "
        "Creating a workflow records a plan only; it does not execute external actions."
    )

    with st.form("workflow_create_form", clear_on_submit=True):
        workflow_goal = st.text_input("Goal / desired outcome", placeholder="Example: Prepare the next hydrogen commercialization research brief")
        workflow_steps_text = st.text_area(
            "Steps (one per line, in order)",
            placeholder="Collect current sources\nCompare technical claims\nDraft findings\nReview sources and uncertainties",
            height=150,
        )
        workflow_owner = st.selectbox("Workflow lead", ["Pegasus", "Sentinel Lieutenant", "Human"])
        workflow_submit = st.form_submit_button("Create Workflow Plan", type="primary")

    if workflow_submit:
        steps = workflow_steps_text.splitlines()
        try:
            created = workflow_ledger.create(workflow_goal, steps, workflow_owner)
            st.success(f"Workflow plan created: {created['id']}")
            st.info("Plan recorded only. No external actions were executed.")
        except ValueError as exc:
            st.error(str(exc))

    workflows = workflow_ledger.list_workflows()
    st.markdown("### Workflow Register")
    if workflows:
        summary = [
            {
                "ID": item["id"],
                "Goal": item["goal"],
                "Lead": item["owner"],
                "Status": item["status"],
                "Steps": len(item["steps"]),
                "Completed": sum(1 for step in item["steps"] if step["status"] == "COMPLETE"),
                "Updated": item["updated_at"],
            }
            for item in workflows
        ]
        st.dataframe(summary, use_container_width=True, hide_index=True)

        workflow_options = {f"{item['id']} | {item['goal']}": item for item in workflows}
        selected_label = st.selectbox("Select workflow to inspect", list(workflow_options.keys()))
        selected_workflow = workflow_options[selected_label]
        st.markdown(f"#### {selected_workflow['id']}: {selected_workflow['goal']}")
        st.caption(selected_workflow.get("execution_note", ""))
        st.dataframe(selected_workflow["steps"], use_container_width=True, hide_index=True)

        step_options = {
            f"{step['id']} | {step['description']} [{step['status']}]": step
            for step in selected_workflow["steps"]
        }
        with st.form("workflow_step_update_form"):
            selected_step_label = st.selectbox("Step to update", list(step_options.keys()))
            selected_status = st.selectbox("New status", list(STATUSES))
            update_note = st.text_input("Update note (optional)")
            step_submit = st.form_submit_button("Record Step Update")
        if step_submit:
            chosen_step = step_options[selected_step_label]
            try:
                workflow_ledger.update_step(
                    selected_workflow["id"], chosen_step["id"], selected_status, update_note
                )
                st.success("Step status and audit trail updated.")
                st.rerun()
            except (ValueError, KeyError) as exc:
                st.error(str(exc))

        with st.expander("Workflow audit trail"):
            audit_path = Path(ledger_path) / "workflow_audit.json"
            if audit_path.exists():
                import json
                audit_entries = json.loads(audit_path.read_text(encoding="utf-8"))
                matching = [
                    event for event in reversed(audit_entries)
                    if event.get("details", {}).get("workflow_id") == selected_workflow["id"]
                ]
                st.dataframe(matching, use_container_width=True, hide_index=True)
    else:
        st.info("No workflow plans yet. Create one above to begin.")


# Persist the small administrative ledger to its dedicated Drive folder after
# each app interaction. Vault source files are downloaded read-only and never
# uploaded back to the user's authoritative Vault folder.
if drive_store and drive_ledger_folder_id:
    try:
        drive_sync_summary["ledger_upload"] = drive_store.upload_folder(ledger_path, drive_ledger_folder_id)
        st.session_state["drive_last_ledger_sync"] = datetime.now().isoformat(timespec="seconds")
    except Exception as exc:
        st.error(f"PEGASUS ledger could not synchronize to Google Drive: {exc}")
