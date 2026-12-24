import base64
from pathlib import Path

LOGO_PATH = Path(__file__).resolve().parent / "assets" / "aditya_logo.png"


def _get_logo_b64() -> str:
    if LOGO_PATH.exists():
        return base64.b64encode(LOGO_PATH.read_bytes()).decode("ascii")
    return ""


LOGO_B64 = _get_logo_b64()
LOGO_IMG_HTML = (
    f'<img src="data:image/png;base64,{LOGO_B64}" alt="Aditya University" '
    'style="height:52px;width:52px;object-fit:contain;background:#ffffff;border-radius:10px;padding:4px;" />'
    if LOGO_B64
    else "🎓"
)


CUSTOM_CSS = """
<style>
  @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');
  html, body, [class*="css"] {
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
  }
  .stApp {
    background-color: #f6f9fe;
  }
  /* Hide Streamlit top toolbar & sidebar so top navbar renders cleanly without clipping */
  header[data-testid="stHeader"],
  [data-testid="stToolbar"],
  [data-testid="stSidebar"],
  [data-testid="collapsedControl"] {
    display: none !important;
  }
  .block-container {
    padding-top: 1.85rem !important;
    padding-bottom: 2.5rem !important;
    max-width: 1360px !important;
  }
  /* Primary & Secondary Buttons in Aditya Blue */
  button[data-testid="stBaseButton-primary"],
  button[data-testid="stBaseButton-primaryFormSubmit"],
  div.stButton > button[kind="primary"],
  div.stFormSubmitButton > button[kind="primary"] {
    background: linear-gradient(135deg, #0b5aa8 0%, #08488a 100%) !important;
    border: 1px solid #08488a !important;
    color: #ffffff !important;
    border-radius: 10px !important;
    font-weight: 600 !important;
    box-shadow: 0 2px 6px rgba(11, 90, 168, 0.2) !important;
  }
  button[data-testid="stBaseButton-primary"]:hover,
  button[data-testid="stBaseButton-primaryFormSubmit"]:hover,
  div.stButton > button[kind="primary"]:hover,
  div.stFormSubmitButton > button[kind="primary"]:hover {
    background: linear-gradient(135deg, #094d91 0%, #063b73 100%) !important;
  }
  button[data-testid="stBaseButton-secondary"],
  div.stButton > button[kind="secondary"] {
    background: #ffffff !important;
    border: 1px solid #bfdbfe !important;
    color: #0b5aa8 !important;
    border-radius: 10px !important;
    font-weight: 600 !important;
  }
  button[data-testid="stBaseButton-secondary"]:hover,
  div.stButton > button[kind="secondary"]:hover {
    background: #eff6ff !important;
    border-color: #0b5aa8 !important;
  }
  /* Clean soft-elevated cards instead of repetitive blue boxes */
  [data-testid="stVerticalBlockBorderWrapper"] {
    border: 1px solid #e2e8f0 !important;
    border-radius: 14px !important;
    background: #ffffff !important;
    box-shadow: 0 2px 10px rgba(15, 23, 42, 0.04) !important;
  }
  .aditya-topbar {
    background: linear-gradient(135deg, #0b5aa8 0%, #073f78 100%);
    color: #ffffff;
    border-radius: 16px;
    padding: 1rem 1.35rem;
    margin-bottom: 1rem;
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 0.75rem;
    box-shadow: 0 8px 24px rgba(11, 90, 168, 0.18);
  }
  .aditya-topbar-left {
    display: flex;
    align-items: center;
    gap: 0.85rem;
  }
  .aditya-topbar-title {
    font-size: 1.15rem;
    font-weight: 800;
    color: #ffffff;
    line-height: 1.15;
  }
  .aditya-topbar-sub {
    font-size: 0.8rem;
    color: #dbeafe;
    margin-top: 0.15rem;
  }
  .aditya-topbar-right {
    display: flex;
    align-items: center;
    gap: 0.65rem;
  }
  .proctor-chip {
    background: rgba(255, 255, 255, 0.14);
    border: 1px solid rgba(255, 255, 255, 0.25);
    color: #ffffff;
    padding: 0.32rem 0.8rem;
    border-radius: 999px;
    font-size: 0.78rem;
    font-weight: 600;
  }
  .proctor-strip {
    background: #ffffff;
    border: 1px solid #93c5fd;
    border-radius: 14px;
    padding: 0.9rem 1.15rem;
    margin-bottom: 0.9rem;
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 0.75rem;
    box-shadow: 0 2px 8px rgba(11, 90, 168, 0.05);
  }
  .proctor-strip-left {
    display: flex;
    align-items: center;
    gap: 0.75rem;
  }
  .proctor-accent {
    border-left: 4px solid #f97316;
    padding-left: 0.7rem;
  }
  .proctor-name {
    font-size: 1.05rem;
    font-weight: 700;
    color: #0f172a;
  }
  .proctor-meta {
    font-size: 0.8rem;
    color: #475569;
  }
  .badge-pill {
    display: inline-block;
    padding: 0.28rem 0.8rem;
    border-radius: 999px;
    font-size: 0.75rem;
    font-weight: 700;
  }
  .badge-dry { background: #fff7ed; color: #c2410c; border: 1px solid #fdba74; }
  .badge-live { background: #ecfdf5; color: #047857; border: 1px solid #6ee7b7; }
  .kpi-card {
    background: #ffffff;
    border: 1px solid #e2e8f0;
    border-top: 3px solid #0b5aa8;
    border-radius: 12px;
    padding: 0.85rem 1rem;
    box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04);
  }
  .kpi-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  .kpi-label {
    font-size: 0.72rem;
    font-weight: 700;
    color: #64748b;
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }
  .kpi-val { font-size: 1.55rem; font-weight: 800; color: #0b5aa8; margin-top: 0.3rem; }
  .kpi-hint { font-size: 0.75rem; color: #64748b; margin-top: 0.1rem; }
  .section-accent-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    background: #f0f6ff;
    border: 1px solid #bfdbfe;
    border-radius: 12px;
    padding: 0.7rem 1rem;
    margin: 0.9rem 0;
  }
  .section-accent-title {
    border-left: 4px solid #f97316;
    padding-left: 0.65rem;
    font-size: 1.05rem;
    font-weight: 700;
    color: #0f172a;
  }
  .section-accent-pill {
    background: #ffffff;
    color: #0b5aa8;
    border: 1px solid #93c5fd;
    font-size: 0.75rem;
    font-weight: 600;
    padding: 0.22rem 0.7rem;
    border-radius: 999px;
  }
  .assistant-box {
    background: linear-gradient(180deg, #eff6ff 0%, #f8fafc 100%);
    border: 1px solid #93c5fd;
    border-radius: 12px;
    padding: 1rem 1.2rem;
    margin-bottom: 1rem;
  }
  /* Polish Streamlit tabs, expanders, and inputs to match Aditya theme */
  [data-baseweb="tab-list"] {
    gap: 0.45rem;
    border-bottom: 1px solid #dbeafe !important;
    padding-bottom: 0.35rem;
  }
  button[data-baseweb="tab"] {
    border-radius: 8px !important;
    padding: 0.45rem 0.95rem !important;
    font-weight: 600 !important;
    color: #475569 !important;
  }
  button[data-baseweb="tab"][aria-selected="true"] {
    background: #eff6ff !important;
    color: #0b5aa8 !important;
    border-bottom: 2px solid #f97316 !important;
  }
  [data-testid="stExpander"] {
    border: 1px solid #dbeafe !important;
    border-radius: 12px !important;
    background: #ffffff !important;
    overflow: hidden !important;
  }
  [data-testid="stExpander"] details,
  [data-testid="stExpander"] summary {
    background: #f8fbff !important;
    color: #0f172a !important;
  }
  [data-testid="stDataFrame"] {
    border: 1px solid #e2e8f0 !important;
    border-radius: 10px !important;
    overflow: hidden !important;
  }
  [data-testid="stAlert"] {
    border-radius: 10px !important;
  }
  /* Aditya Blue multiselect tags instead of default Streamlit red */
  [data-baseweb="tag"] {
    background-color: #eff6ff !important;
    color: #0b5aa8 !important;
    border: 1px solid #93c5fd !important;
    border-radius: 999px !important;
    font-weight: 600 !important;
  }
  [data-baseweb="tag"] span,
  [data-baseweb="tag"] svg {
    color: #0b5aa8 !important;
    fill: #0b5aa8 !important;
  }
  /* Clean blue-tinted file uploader dropzone */
  [data-testid="stFileUploaderDropzone"] {
    background-color: #f8fbff !important;
    border: 1.5px dashed #60a5fa !important;
    border-radius: 12px !important;
  }
  [data-testid="stFileUploaderDropzone"]:hover {
    background-color: #eff6ff !important;
    border-color: #0b5aa8 !important;
  }
  input[type="checkbox"] {
    accent-color: #0b5aa8 !important;
  }
  /* Fix Streamlit red tab underline -> Aditya Orange */
  [data-baseweb="tab-highlight"] {
    background-color: #f97316 !important;
    height: 3px !important;
  }
  /* Keep forms borderless when nested inside cards; let border=True control card outlines */
  [data-testid="stForm"] {
    background: transparent !important;
    padding: 0 !important;
    border: none !important;
    box-shadow: none !important;
  }
  [data-baseweb="input"] > div,
  [data-baseweb="base-input"],
  [data-baseweb="textarea"] > div,
  [data-baseweb="select"] > div {
    background-color: #f8fbff !important;
    border: 1px solid #bfdbfe !important;
    border-radius: 10px !important;
    color: #0f172a !important;
    transition: border-color 0.15s ease, box-shadow 0.15s ease;
  }
  [data-baseweb="input"] input,
  [data-baseweb="base-input"] input,
  [data-baseweb="textarea"] textarea {
    background-color: transparent !important;
    color: #0f172a !important;
  }
  [data-baseweb="input"]:focus-within > div,
  [data-baseweb="base-input"]:focus-within,
  [data-baseweb="textarea"]:focus-within > div,
  [data-baseweb="select"] > div:focus-within {
    background-color: #ffffff !important;
    border-color: #0b5aa8 !important;
    box-shadow: 0 0 0 2px rgba(11, 90, 168, 0.15) !important;
  }
  /* Aditya Blue Guidelines / Highlight Card */
  .aditya-blue-card {
    background: linear-gradient(155deg, #0b5aa8 0%, #074485 100%);
    color: #ffffff;
    border-radius: 16px;
    padding: 1.35rem 1.35rem;
    box-shadow: 0 10px 26px rgba(11, 90, 168, 0.2);
  }
  .aditya-orange-pill {
    display: inline-block;
    background: #f97316;
    color: #ffffff;
    font-size: 0.74rem;
    font-weight: 700;
    padding: 0.24rem 0.75rem;
    border-radius: 999px;
    margin-bottom: 0.85rem;
  }
  .aditya-guide-item {
    background: rgba(255, 255, 255, 0.12);
    border: 1px solid rgba(255, 255, 255, 0.22);
    border-radius: 11px;
    padding: 0.72rem 0.9rem;
    margin-top: 0.65rem;
    font-size: 0.88rem;
    line-height: 1.45;
    color: #f8fafc;
  }
</style>
"""

IMPORT_ATTRIBUTES = [
    ("roll_no", "Roll Number (required)"),
    ("name", "Student Name"),
    ("parent_name", "Parent Name"),
    ("parent_phone", "Parent Phone"),
    ("mid1_marks", "Mid-1 Marks"),
    ("mid2_marks", "Mid-2 Marks"),
    ("semester_results", "Semester Results"),
    ("attendance", "Attendance"),
    ("fee_due", "Fee Due"),
    ("course_reg_status", "Course Reg Status"),
]
ATTR_KEY_TO_LABEL = dict(IMPORT_ATTRIBUTES)

