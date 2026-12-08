"""Step A (run once): create day_001.xlsx ... day_365.xlsx and upload them to Google Drive.

    python upload_files.py              # write ./data and upload missing files to Drive
    python upload_files.py --local-only # only write ./data (offline mode / tests)

Safe to re-run: files already in the Drive folder are skipped.
"""
import argparse
import os
import sys

import dates
from drive_helper import LOCAL_DATA_DIR, DataError, build_service, list_folder
from excel_io import XLSX_MIME, build_xlsx

FOLDER_NAME = "ProfitData"


def write_local_files(folder=LOCAL_DATA_DIR):
    folder.mkdir(exist_ok=True)
    for old in folder.glob("day_*.txt"):  # remove files from the old text format
        old.unlink()
    for n in range(1, dates.YEAR_DAYS + 1):
        (folder / dates.file_name(n)).write_bytes(build_xlsx(n))
    print(f"Wrote {dates.YEAR_DAYS} Excel files to {folder}")


def create_folder(service) -> str:
    folder = service.files().create(
        body={"name": FOLDER_NAME, "mimeType": "application/vnd.google-apps.folder"},
        fields="id").execute()
    print(f"Created Drive folder '{FOLDER_NAME}'.\n"
          f"  >>> Add this line to .env:  DRIVE_FOLDER_ID={folder['id']}")
    return folder["id"]


def upload(service, folder_id: str):
    from googleapiclient.http import MediaInMemoryUpload

    existing = list_folder(service, folder_id)
    uploaded = skipped = 0
    for n in range(1, dates.YEAR_DAYS + 1):
        name = dates.file_name(n)
        if name in existing:
            skipped += 1
            continue
        # Uploaded as a real .xlsx file (no conversion to Google Sheets).
        media = MediaInMemoryUpload(build_xlsx(n), mimetype=XLSX_MIME)
        service.files().create(body={"name": name, "parents": [folder_id]},
                               media_body=media, fields="id",
                               supportsAllDrives=True).execute()
        uploaded += 1
        print(f"\rUploaded {uploaded + skipped}/{dates.YEAR_DAYS}", end="", flush=True)
    print(f"\nDone. Uploaded {uploaded}, skipped {skipped} (already present).")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--local-only", action="store_true", help="only write ./data, no upload")
    args = ap.parse_args()

    write_local_files()
    if args.local_only:
        return

    try:
        service = build_service()
        folder_id = os.getenv("DRIVE_FOLDER_ID", "").strip() or create_folder(service)
        upload(service, folder_id)
    except DataError as e:
        sys.exit(f"Error: {e}")
    except Exception as e:
        if "storageQuotaExceeded" in str(e):
            sys.exit("Error: service accounts have no Drive storage, so they cannot upload into a "
                     "personal Drive.\nUse an OAuth 'Desktop app' client as credentials.json "
                     "instead (see README).")
        raise


if __name__ == "__main__":
    main()
