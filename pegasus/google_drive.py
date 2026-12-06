from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

FOLDER_MIME = "application/vnd.google-apps.folder"
GOOGLE_NATIVE_EXPORTS = {
    "application/vnd.google-apps.document": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".docx"),
    "application/vnd.google-apps.spreadsheet": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx"),
    "application/vnd.google-apps.presentation": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", ".pptx"),
}


def _safe_name(value: str) -> str:
    name = Path(str(value)).name.strip()
    name = "".join("_" if ord(char) < 32 else char for char in name)
    if name in {"", ".", ".."}:
        raise ValueError("Google Drive returned an unsafe file or folder name.")
    return name


def _md5(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class GoogleDriveStore:
    """Read/write adapter for a Drive folder shared with a service account.

    Downloads preserve existing local files when a remote name collision differs.
    Uploads update same-name files but never delete remote content.
    """

    def __init__(self, service):
        self.service = service

    @classmethod
    def from_service_account_json(cls, service_account_json: str | dict):
        try:
            from google.oauth2 import service_account
            from googleapiclient.discovery import build
        except ImportError as exc:
            raise RuntimeError("Google Drive support requires google-auth and google-api-python-client.") from exc

        if isinstance(service_account_json, str):
            info = json.loads(service_account_json)
        else:
            info = dict(service_account_json)
        credentials = service_account.Credentials.from_service_account_info(
            info,
            scopes=["https://www.googleapis.com/auth/drive"],
        )
        return cls(build("drive", "v3", credentials=credentials, cache_discovery=False))

    def _children(self, parent_id: str) -> list[dict]:
        results = []
        token = None
        while True:
            response = self.service.files().list(
                q=f"'{parent_id}' in parents and trashed = false",
                pageSize=1000,
                pageToken=token,
                fields="nextPageToken,files(id,name,mimeType,md5Checksum,modifiedTime,size)",
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            ).execute()
            results.extend(response.get("files", []))
            token = response.get("nextPageToken")
            if not token:
                return results

    def download_folder(self, folder_id: str, destination: str | Path, overwrite: bool = False) -> dict:
        if not folder_id:
            raise ValueError("A Google Drive folder ID is required.")
        root = Path(destination).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        totals = {"downloaded": 0, "unchanged": 0, "preserved_collisions": 0, "folders": 0}

        def walk(remote_id: str, local_dir: Path):
            for item in self._children(remote_id):
                name = _safe_name(item["name"])
                if item["mimeType"] == FOLDER_MIME:
                    child = local_dir / name
                    child.mkdir(parents=True, exist_ok=True)
                    totals["folders"] += 1
                    walk(item["id"], child)
                    continue

                export = GOOGLE_NATIVE_EXPORTS.get(item["mimeType"])
                output_name = name
                if export:
                    export_mime, extension = export
                    if not Path(output_name).suffix:
                        output_name += extension
                    request = self.service.files().export_media(fileId=item["id"], mimeType=export_mime)
                else:
                    request = self.service.files().get_media(fileId=item["id"], supportsAllDrives=True)

                target = local_dir / output_name
                if target.exists() and item.get("md5Checksum") and _md5(target) == item["md5Checksum"]:
                    totals["unchanged"] += 1
                    continue
                if target.exists() and not overwrite:
                    target = target.with_name(f"{target.stem}__DRIVE_{item['id'][:8]}{target.suffix}")
                    if target.exists():
                        totals["unchanged"] += 1
                        continue
                    totals["preserved_collisions"] += 1

                target.parent.mkdir(parents=True, exist_ok=True)
                from googleapiclient.http import MediaIoBaseDownload
                with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temp:
                    temp_path = Path(temp.name)
                    downloader = MediaIoBaseDownload(temp, request)
                    done = False
                    while not done:
                        _, done = downloader.next_chunk()
                os.replace(temp_path, target)
                totals["downloaded"] += 1

        walk(folder_id, root)
        return totals

    def upload_folder(self, source: str | Path, folder_id: str) -> dict:
        if not folder_id:
            raise ValueError("A Google Drive destination folder ID is required.")
        root = Path(source).expanduser().resolve()
        if not root.is_dir():
            raise FileNotFoundError(f"Local folder does not exist: {root}")
        totals = {"uploaded": 0, "updated": 0, "unchanged": 0, "folders_created": 0}

        def ensure_remote_folder(parent_id: str, name: str) -> str:
            for item in self._children(parent_id):
                if item["mimeType"] == FOLDER_MIME and item["name"] == name:
                    return item["id"]
            created = self.service.files().create(
                body={"name": name, "mimeType": FOLDER_MIME, "parents": [parent_id]},
                fields="id",
                supportsAllDrives=True,
            ).execute()
            totals["folders_created"] += 1
            return created["id"]

        def walk(local_dir: Path, remote_id: str):
            remote_items = self._children(remote_id)
            for child in sorted(local_dir.iterdir(), key=lambda p: p.name.casefold()):
                if child.name.startswith(".") or child.name.endswith(".tmp"):
                    continue
                if child.is_dir():
                    walk(child, ensure_remote_folder(remote_id, child.name))
                    continue
                if not child.is_file():
                    continue
                digest = _md5(child)
                matches = [x for x in remote_items if x["name"] == child.name and x["mimeType"] != FOLDER_MIME]
                existing = matches[0] if matches else None
                if existing and existing.get("md5Checksum") == digest:
                    totals["unchanged"] += 1
                    continue
                from googleapiclient.http import MediaFileUpload
                media = MediaFileUpload(str(child), resumable=True)
                if existing:
                    self.service.files().update(
                        fileId=existing["id"],
                        media_body=media,
                        fields="id,md5Checksum",
                        supportsAllDrives=True,
                    ).execute()
                    totals["updated"] += 1
                else:
                    self.service.files().create(
                        body={"name": child.name, "parents": [remote_id]},
                        media_body=media,
                        fields="id,md5Checksum",
                        supportsAllDrives=True,
                    ).execute()
                    totals["uploaded"] += 1

        walk(root, folder_id)
        return totals
