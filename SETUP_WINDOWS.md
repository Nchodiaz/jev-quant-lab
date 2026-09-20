# Windows quick start

1. Install Python 3.11+ and Git.
2. Extract this ZIP into a normal project folder.
3. Open that folder in Codex.
4. Send Codex the contents of `FIRST_CODEX_PROMPT.md`.
5. For the current demo UI you can double-click `START_WINDOWS.bat`.
6. Copy/fill `.env` with Massive REST and/or Flat Files credentials when using real data. Never paste secrets into source files or prompts.

Manual commands:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pytest -q
python -m streamlit run app.py
```

The default workbench uses a clearly labelled synthetic PIT dataset so the complete flow can be inspected before downloading licensed data.
