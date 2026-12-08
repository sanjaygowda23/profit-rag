# Profit RAG

This app answers date-range profit questions from 365 daily **Excel files** stored in Google Drive, and shows how many tokens each query used.

**▶ Demo video:** [profit-rag-demo.mp4](https://github.com/sanjaygowda23/profit-rag/releases/download/v1.0/profit-rag-demo.mp4) (93 MB, downloads the file) · [Release page](https://github.com/sanjaygowda23/profit-rag/releases/tag/v1.0)

Each file `day_NNN.xlsx` has one sheet with this table:

| Date | Profit |
|---|---|
| 1 Jan | Rs. 1 |

The app reads the profit from the Excel cell. The Profit cell holds a number and is formatted to show "Rs.".

> **The LLM understands the question. The code does the maths.**

```
question ─► rules parser (0 tokens) ──matched──┐
               │ no match                      ▼
               └► LLM, tiny JSON prompt ─► {start, end} ─► fetch day_XXX.xlsx from Drive ─► Python sum
```

| File | Role |
|---|---|
| `upload_files.py` | Creates `day_001.xlsx` … `day_365.xlsx` and uploads them. Run it once. |
| `excel_io.py` | Builds and reads the Excel files. Reading uses the `Date` and `Profit` column headers. |
| `drive_helper.py` | Retrieval. Lists the folder once, downloads only the files in the range (8 at a time) and caches them in memory. If Drive has turned a file into a Google Sheet, it exports that file back to `.xlsx`. |
| `query_parser.py` | Turns the question into `(start_day, end_day)`. Rules run first; the LLM is only called if the rules don't match. |
| `llm_client.py` | One client for any OpenAI-compatible LLM. Reads token usage from the response. |
| `pipeline.py` | Runs parse → retrieve → sum. |
| `dates.py` | Converts between day numbers and dates (non-leap year). |
| `app.py` | Streamlit UI with a token counter for each query and for the session. |
| `tests.py` | Accuracy tests. |

## 1. Install

```powershell
cd D:\profit-rag
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

## 2. Try it offline first (no Google setup)

```powershell
python tests.py --local
streamlit run app.py      # Settings (top right) → Data source → "Local (offline)"
```

## 3. Google Drive setup

1. Go to https://console.cloud.google.com, create a project, then **APIs & Services → Library → Google Drive API → Enable**.
2. Under **APIs & Services → OAuth consent screen**, choose *External* and add your own Gmail address as a test user.
3. Under **Credentials → Create credentials → OAuth client ID**, choose *Desktop app*. Download the JSON file and save it as `credentials.json` in this folder.
4. Run `python upload_files.py`. A browser window opens once for you to log in, and the login is saved to `token.json`. The script creates a `ProfitData` folder in Drive and prints its ID.
5. Copy that ID into `.env` as `DRIVE_FOLDER_ID=...`. Then run `python upload_files.py` again. It skips the files that are already uploaded and only uploads any that are missing.

> **Why not a service account?** A service account has no Drive storage of its own. Uploads from one into a personal Gmail Drive fail with `storageQuotaExceeded`. The code still accepts a service-account key: it works for **reading**, if you share the folder with the service account's email address. It also works for a Workspace shared drive.

## 4. LLM setup

In `.env`, set `LLM_API_KEY`. The default model is Gemini; you can get a free key at https://aistudio.google.com/apikey. To switch to another provider (Groq, OpenRouter, Ollama and others), change the three `LLM_*` lines. `.env.example` has a ready-made block for each provider. No code change is needed.

## 5. Run

```powershell
python tests.py           # against Google Drive
streamlit run app.py
```

## Expected answers

| Query | Range | Total |
|---|---|---|
| First week of the year | 1 Jan – 7 Jan | Rs. 28 |
| January | 1 Jan – 31 Jan | Rs. 496 |
| February | 1 Feb – 28 Feb | Rs. 1,274 |
| 10 March to 20 March | 10 Mar – 20 Mar | Rs. 814 |
| Q1 | 1 Jan – 31 Mar | Rs. 4,095 |
| December | 1 Dec – 31 Dec | Rs. 10,850 |
| Last 7 days of the year | 25 Dec – 31 Dec | Rs. 2,534 |
| Whole year | 1 Jan – 31 Dec | Rs. 66,795 |
| 15 Aug | 15 Aug | Rs. 227 |

The app answers invalid questions politely instead of guessing: `31 Feb`, `hello`, `profit for 2027`, `from 10 Mar to 5 Mar`.

## What the rules handle (0 tokens)

- Date ranges: `1 Jan to 7 Jan`, `Jan 1-7`, `from 5 March till 10 March`
- Single dates: `15 Aug`, `August 15th`
- Months: `January`, `January to March`
- First or last periods: `first week`, `last 7 days`, `first 10 days of March`, `last fortnight`
- Larger periods: `Q1`, `first quarter`, `second half`, `whole year`

Anything else goes to the LLM, which uses about 100 tokens. Examples: *"New Year's Day to Republic Day"* (1–26 Jan, Rs. 351) and *"the second week of February"*.
