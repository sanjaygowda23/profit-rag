"""Retrieval layer: fetch day files from Google Drive (or a local folder) and read profits."""
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

import dates
from excel_io import XLSX_MIME, read_xlsx

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
LOCAL_DATA_DIR = BASE_DIR / "data"
SCOPES = ["https://www.googleapis.com/auth/drive"]
GSHEET_MIME = "application/vnd.google-apps.spreadsheet"


class DataError(RuntimeError):
    pass


@dataclass
class Record:
    day: int
    file_name: str
    date: str
    profit: int
    source: str = ""  # Drive link or local path of the file the profit was read from


# ---------------------------------------------------------------- Google auth
def get_credentials():
    """Service account key OR OAuth desktop-client key, detected from credentials.json.

    Note: a service account has no Drive storage of its own, so uploading into a
    personal (gmail) Drive needs the OAuth option. A service account can still
    READ a folder that has been shared with its email.
    """
    path = BASE_DIR / os.getenv("GOOGLE_CREDENTIALS_FILE", "credentials.json")
    if not path.exists():
        raise DataError(f"{path.name} not found. See README section 'Google Drive setup'.")
    info = json.loads(path.read_text(encoding="utf-8"))

    if info.get("type") == "service_account":
        from google.oauth2 import service_account
        return service_account.Credentials.from_service_account_info(info, scopes=SCOPES)

    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    token_path = BASE_DIR / "token.json"
    creds = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
        if creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception:
                creds = None
    if not creds or not creds.valid:
        from google_auth_oauthlib.flow import InstalledAppFlow
        creds = InstalledAppFlow.from_client_secrets_file(str(path), SCOPES).run_local_server(port=0)
    token_path.write_text(creds.to_json(), encoding="utf-8")
    return creds


def build_service(creds=None):
    from googleapiclient.discovery import build
    return build("drive", "v3", credentials=creds or get_credentials(), cache_discovery=False)


def list_folder(service, folder_id: str) -> dict[str, dict]:
    """One (paginated) API call: {file name: {"id", "mimeType"}} for every file in the folder.

    Files that Drive converted to Google Sheets lose the .xlsx extension, so they are
    also registered under "<name>.xlsx" to keep lookup by name simple.
    """
    files, page = {}, None
    while True:
        resp = service.files().list(
            q=f"'{folder_id}' in parents and trashed = false",
            fields="nextPageToken, files(id, name, mimeType)", pageSize=1000, pageToken=page,
            supportsAllDrives=True, includeItemsFromAllDrives=True,
        ).execute(num_retries=3)
        for f in resp.get("files", []):
            files.setdefault(f["name"], f)
            if f["mimeType"] == GSHEET_MIME and not f["name"].endswith(".xlsx"):
                files.setdefault(f["name"] + ".xlsx", f)
        page = resp.get("nextPageToken")
        if not page:
            return files


# ---------------------------------------------------------------- stores
class BaseStore:
    source = "base"

    def __init__(self):
        self._cache: dict[int, Record] = {}

    def _read_bytes(self, day: int) -> bytes:
        raise NotImplementedError

    def _load(self, day: int) -> Record:
        name = dates.file_name(day)
        try:
            date, profit = read_xlsx(self._read_bytes(day), name)
        except DataError:
            raise
        except Exception as e:
            raise DataError(f"Could not read {name}: {e}") from None
        return Record(day, name, date, profit, self._source(day))

    def _source(self, day: int) -> str:
        return ""

    def clear_cache(self):
        self._cache.clear()

    def _fetch(self, days: list[int]) -> list[Record]:
        return [self._load(d) for d in days]

    def get_profits(self, start: int, end: int) -> list[Record]:
        if not 1 <= start <= end <= dates.YEAR_DAYS:
            raise DataError(f"Invalid range {start}-{end}.")
        missing = [d for d in range(start, end + 1) if d not in self._cache]
        for rec in self._fetch(missing):
            self._cache[rec.day] = rec
        return [self._cache[d] for d in range(start, end + 1)]

    @property
    def cached_count(self) -> int:
        return len(self._cache)


class LocalStore(BaseStore):
    """Offline mode: same files, read from ./data (created by upload_files.py)."""
    source = "local"

    def __init__(self, folder: Path = LOCAL_DATA_DIR):
        super().__init__()
        self.folder = Path(folder)

    def _read_bytes(self, day: int) -> bytes:
        path = self.folder / dates.file_name(day)
        if not path.exists():
            raise DataError(f"{path} is missing. Run: python upload_files.py --local-only")
        return path.read_bytes()

    def _source(self, day: int) -> str:
        return str(self.folder / dates.file_name(day))


class DriveStore(BaseStore):
    """Retrieves day_NNN.xlsx files from a Google Drive folder by exact file name."""
    source = "drive"

    def __init__(self, folder_id: str | None = None, workers: int = 20):
        super().__init__()
        self.folder_id = folder_id or os.getenv("DRIVE_FOLDER_ID", "").strip()
        if not self.folder_id:
            raise DataError("DRIVE_FOLDER_ID is not set in .env. Run upload_files.py first.")
        self.workers = workers
        self._creds = get_credentials()
        self._local = threading.local()
        self._ids: dict[str, dict] | None = None

    def _service(self):
        # googleapiclient is not thread-safe: one service object per thread.
        if not hasattr(self._local, "service"):
            self._local.service = build_service(self._creds)
        return self._local.service

    def list_files(self, refresh: bool = False) -> dict[str, dict]:
        if self._ids is None or refresh:
            self._ids = list_folder(self._service(), self.folder_id)
        return self._ids

    def _read_bytes(self, day: int) -> bytes:
        name = dates.file_name(day)
        f = self.list_files().get(name)
        if not f:
            raise DataError(f"{name} was not found in the Drive folder.")
        files = self._service().files()
        if f["mimeType"] == GSHEET_MIME:  # converted to a Google Sheet: export it as .xlsx
            return files.export_media(fileId=f["id"], mimeType=XLSX_MIME).execute(num_retries=3)
        return files.get_media(fileId=f["id"]).execute(num_retries=3)

    def _source(self, day: int) -> str:
        f = self.list_files().get(dates.file_name(day))
        return f"https://drive.google.com/file/d/{f['id']}/view" if f else ""

    def clear_cache(self):
        super().clear_cache()
        self._ids = None  # also re-list the folder (picks up added / replaced files)

    def _fetch(self, days: list[int]) -> list[Record]:
        if not days:
            return []
        self.list_files()  # warm the name->id map (and auth) on this thread first
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            return list(pool.map(self._load, days))
