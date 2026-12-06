import pytest

from pegasus.google_drive import GoogleDriveStore, _safe_name


def test_drive_name_sanitization_rejects_parent_paths():
    assert _safe_name("nested/report.pdf") == "report.pdf"
    with pytest.raises(ValueError):
        _safe_name("..")


def test_drive_store_requires_folder_ids(tmp_path):
    store = GoogleDriveStore(service=None)
    with pytest.raises(ValueError):
        store.download_folder("", tmp_path)
    with pytest.raises(ValueError):
        store.upload_folder(tmp_path, "")
