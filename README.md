# Proctor Agent (Python + FastAPI + Streamlit)

A privacy-first university proctor prototype for reviewing student records, drafting parent updates and interactive polls, enforcing explicit proctor approval, and preventing cross-student data leaks.

---

## Tech Stack

- **Backend**: Python 3.12 + FastAPI + Uvicorn (`backend/`)
- **Frontend**: Streamlit (`frontend/app.py`)
- **Database**: SQLite (`data/proctor.db`)
- **AI**: `google-genai` (header mapping, PDF/image extraction, Import AI Assistant attribute filter, 4-tool drafting agent, Telugu/Hindi translation)
- **Messaging**: `DRY_RUN=true` safe simulation, Android SMS Gateway (`Traccar SMS Gateway`), Meta WhatsApp Cloud API, or Twilio WhatsApp Sandbox

---

## Quick Start

1. **Install dependencies** (if not already installed):
   ```powershell
   pip install -r requirements.txt
   ```
2. **Seed demo data** (if needed):
   ```powershell
   python scripts/seed.py
   ```
   Demo accounts (password: `ProctorPass123!`):
   - `harika@adityauniversity.in` (Information Technology)
   - `vikram.nair@adityauniversity.in` (Computer Science)
3. **Start the FastAPI backend** (Terminal 1):
   ```powershell
   uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload
   ```
4. **Start the Streamlit frontend** (Terminal 2):
   ```powershell
   streamlit run frontend/app.py
   ```
5. **Run automated tests**:
   ```powershell
   python -m pytest tests/test_proctor_api.py -v
   ```
