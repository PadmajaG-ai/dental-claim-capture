# Dental Claim Capture

Step 1 of a tool that captures dental claim documents: upload a bill, report or
prescription, check the OCR results, and save the record with an audit log.

**Use synthetic or de-identified data only.** This app has no HIPAA controls
(no business associate agreement, encryption at rest, or user accounts).

## Run locally

1. Install Tesseract OCR (Windows: UB Mannheim installer; Linux: `apt install tesseract-ocr tesseract-ocr-eng`).
2. `pip install -r requirements.txt`
3. `streamlit run app.py`

## Deploy on Streamlit Community Cloud

1. Push this repository to GitHub.
2. At share.streamlit.io, choose "New app", select this repository, and set the main file to `app.py`.
3. Under Advanced settings → Secrets, add `APP_PASSWORD = "your-passcode"`.
4. `packages.txt` installs Tesseract on the server.

Streamlit Community Cloud is a public service. Keep to synthetic data there.
Saved records live in `data/claims.db`, which is reset when the app restarts.

## Files

- `app.py` the Streamlit interface (the only front end)
- `pipeline.py` OCR, field extraction and CDT code repair
- `storage.py` SQLite records and audit log
- `data/cdt_codes.txt` 847 CDT codes from the ADA guide
