import streamlit as st
from frontend.api_client import ApiError
from frontend.theme import LOGO_B64


def render_auth_screen(get_client):
    st.markdown(
        """
        <style>
          .stApp {
            background: linear-gradient(180deg, #f6faff 0%, #e7f1fc 100%) !important;
          }
          .cc-topbar {
            display: flex;
            align-items: center;
            justify-content: space-between;
            margin-bottom: 1.2rem;
          }
          .cc-topbar-brand {
            display: flex;
            align-items: center;
            gap: 0.75rem;
          }
          .cc-uni-top {
            font-size: 1.4rem;
            font-weight: 800;
            color: #f97316;
            line-height: 1;
            letter-spacing: 0.03em;
          }
          .cc-uni-bot {
            font-size: 1.05rem;
            font-weight: 800;
            color: #0b5aa8;
            line-height: 1.1;
            letter-spacing: 0.06em;
          }
          .cc-hero-wrap {
            display: flex;
            flex-direction: column;
            align-items: center;
            justify-content: center;
            text-align: center;
            padding: 2.2rem 1rem 1rem 1rem;
          }
          .cc-brand-title {
            font-size: 2.15rem;
            font-weight: 800;
            letter-spacing: 0.08em;
            color: #0f2d5c;
            line-height: 1.05;
            margin-top: 0.55rem;
          }
          .cc-brand-accent {
            font-size: 2.15rem;
            font-weight: 800;
            letter-spacing: 0.08em;
            color: #f97316;
            line-height: 1.08;
          }
          .cc-hero-sub {
            font-size: 0.92rem;
            color: #475569;
            margin-top: 0.85rem;
            max-width: 410px;
            line-height: 1.5;
          }
          .cc-feature-pills {
            display: flex;
            gap: 0.5rem;
            flex-wrap: wrap;
            justify-content: center;
            margin-top: 1rem;
          }
          .cc-pill {
            background: rgba(255, 255, 255, 0.85);
            border: 1px solid #bfdbfe;
            color: #0b5aa8;
            font-size: 0.75rem;
            font-weight: 600;
            padding: 0.25rem 0.75rem;
            border-radius: 999px;
          }
          /* Crisp thin-blue-border LOGIN card */
          [data-testid="stVerticalBlockBorderWrapper"]:has(.cc-login-head) {
            border: 1.5px solid #1d63b8 !important;
            border-radius: 16px !important;
            background: rgba(255, 255, 255, 0.97) !important;
            box-shadow: 0 14px 36px rgba(11, 90, 168, 0.12) !important;
            padding: 0.85rem 1.05rem !important;
          }
          .cc-login-head {
            text-align: center;
            font-size: 1.4rem;
            font-weight: 800;
            color: #0b5aa8;
            letter-spacing: 0.06em;
            padding-bottom: 0.65rem;
            border-bottom: 1.5px solid #dbeafe;
            margin-bottom: 0.65rem;
          }
          .cc-login-foot {
            text-align: center;
            font-size: 0.76rem;
            color: #64748b;
            margin-top: 0.75rem;
          }
          .cc-wave-bg {
            position: fixed;
            left: 0;
            bottom: 0;
            width: 100%;
            z-index: 0;
            pointer-events: none;
            line-height: 0;
          }
          .block-container {
            position: relative;
            z-index: 10 !important;
            padding-bottom: 135px !important;
          }
        </style>
        """,
        unsafe_allow_html=True,
    )

    logo_top = (
        f'<img src="data:image/png;base64,{LOGO_B64}" alt="Aditya University" '
        'style="height:56px;width:56px;object-fit:contain;border-radius:50%;background:#fff;padding:3px;border:1.5px solid #93c5fd;" />'
        if LOGO_B64
        else "🎓"
    )
    st.markdown(
        f"""
        <div class="cc-topbar">
          <div class="cc-topbar-brand">
            {logo_top}
            <div>
              <div class="cc-uni-top">ADITYA</div>
              <div class="cc-uni-bot">UNIVERSITY</div>
            </div>
          </div>
          <span class="cc-pill" style="background:#fff7ed;border-color:#fdba74;color:#c2410c;">Proctor Portal</span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    col_left, col_right, _ = st.columns([1.3, 0.92, 0.08], gap="large")
    with col_left:
        emblem_img = (
            f'<img src="data:image/png;base64,{LOGO_B64}" alt="Aditya University" '
            'style="height:58px;width:58px;object-fit:contain;border-radius:50%;" />'
            if LOGO_B64
            else '<span style="font-size:2rem;">🎓</span>'
        )
        st.markdown(
            f"""
            <div class="cc-hero-wrap">
              <div style="display:flex;align-items:center;justify-content:center;gap:1.8rem;flex-wrap:wrap;">
                <div>
                  <div style="width:92px;height:92px;margin:0 auto;border-radius:50%;background:#ffffff;border:4px solid #0b5aa8;box-shadow:0 0 0 4px rgba(249,115,22,0.22), 0 10px 24px rgba(11,90,168,0.14);display:flex;align-items:center;justify-content:center;">
                    {emblem_img}
                  </div>
                  <div class="cc-brand-title">PROCTOR</div>
                  <div class="cc-brand-accent">CONNECT</div>
                </div>
                <svg width="245" height="185" viewBox="0 0 245 185" fill="none" xmlns="http://www.w3.org/2000/svg">
                  <ellipse cx="122" cy="166" rx="92" ry="9" fill="#CBD5E1" fill-opacity="0.55"/>
                  <rect x="34" y="24" width="176" height="114" rx="14" fill="#FFFFFF" stroke="#93C5FD" stroke-width="2"/>
                  <rect x="46" y="36" width="152" height="20" rx="6" fill="#EFF6FF"/>
                  <circle cx="58" cy="46" r="4.5" fill="#F97316"/>
                  <rect x="69" y="42.5" width="76" height="7" rx="3.5" fill="#0B5AA8"/>
                  <rect x="46" y="66" width="88" height="58" rx="9" fill="#F8FAFC" stroke="#DBEAFE"/>
                  <rect x="56" y="76" width="64" height="7" rx="3.5" fill="#0B5AA8"/>
                  <rect x="56" y="90" width="52" height="5.5" rx="2.75" fill="#94A3B8"/>
                  <rect x="56" y="102" width="40" height="5.5" rx="2.75" fill="#F97316"/>
                  <rect x="142" y="66" width="56" height="58" rx="9" fill="url(#ccGrad)"/>
                  <path d="M158 95L166 103L183 85" stroke="#FFFFFF" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
                  <circle cx="204" cy="24" r="16" fill="#FFF7ED" stroke="#F97316" stroke-width="2"/>
                  <path d="M197 24H211M204 17V31" stroke="#F97316" stroke-width="2.4" stroke-linecap="round"/>
                  <circle cx="30" cy="116" r="13" fill="#EFF6FF" stroke="#0B5AA8" stroke-width="2"/>
                  <path d="M24 116L29 121L37 112" stroke="#0B5AA8" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
                  <rect x="100" y="138" width="44" height="14" rx="3" fill="#CBD5E1"/>
                  <rect x="78" y="152" width="88" height="7" rx="3.5" fill="#94A3B8"/>
                  <defs>
                    <linearGradient id="ccGrad" x1="142" y1="66" x2="198" y2="124" gradientUnits="userSpaceOnUse">
                      <stop stop-color="#0B5AA8"/>
                      <stop offset="1" stop-color="#1D75CC"/>
                    </linearGradient>
                  </defs>
                </svg>
              </div>
              <div class="cc-hero-sub">
                Smart student record filtering, counselling timelines, and approved parent SMS &amp; poll updates.
              </div>
              <div class="cc-feature-pills">
                <span class="cc-pill">Roll-Isolated Access</span>
                <span class="cc-pill">Student Timelines</span>
                <span class="cc-pill">Parent SMS &amp; Polls</span>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with col_right:
        st.write("")
        with st.container(border=True):
            st.markdown('<div class="cc-login-head">LOGIN</div>', unsafe_allow_html=True)
            tab_login, tab_reg = st.tabs(["Sign In", "Register"])

            with tab_login:
                email = st.text_input("University Email", placeholder="name@adityauniversity.in", key="login_email")
                password = st.text_input("Password", type="password", placeholder="••••••••", key="login_pass")
                if st.button("LOGIN", type="primary", width="stretch", key="login_submit_btn"):
                    try:
                        res = get_client().request("POST", "/api/auth/login", {"email": email, "password": password})
                        st.session_state["token"] = res["token"]
                        st.session_state["proctor"] = res["proctor"]
                        st.query_params["token"] = res["token"]
                        st.rerun()
                    except ApiError as exc:
                        st.error(str(exc))

            with tab_reg:
                r_name = st.text_input("Full Name", placeholder="Dr. Priya Nair", key="reg_name")
                r_email = st.text_input("University Email", placeholder="name@adityauniversity.in", key="reg_email")
                r_dept = st.text_input("Department", placeholder="Information Technology", key="reg_dept")
                r_pass = st.text_input("Password (8+ chars)", type="password", key="reg_pass")
                if st.button("CREATE ACCOUNT", type="primary", width="stretch", key="reg_submit_btn"):
                    try:
                        res = get_client().request(
                            "POST",
                            "/api/auth/register",
                            {"name": r_name, "email": r_email, "department": r_dept, "password": r_pass},
                        )
                        st.session_state["token"] = res["token"]
                        st.session_state["proctor"] = res["proctor"]
                        st.query_params["token"] = res["token"]
                        st.rerun()
                    except ApiError as exc:
                        st.error(str(exc))

            st.markdown(
                '<div class="cc-login-foot">Restricted to official <b>@adityauniversity.in</b> proctor accounts</div>',
                unsafe_allow_html=True,
            )

    st.markdown(
        """
        <div class="cc-wave-bg">
          <svg viewBox="0 0 1440 165" fill="none" xmlns="http://www.w3.org/2000/svg" preserveAspectRatio="none" style="width:100%;height:118px;">
            <path d="M0 68C260 15 480 118 760 70C1040 22 1260 94 1440 50" stroke="#F97316" stroke-opacity="0.45" stroke-width="2.5"/>
            <path d="M0 70C260 15 480 120 760 72C1040 24 1260 95 1440 52V165H0V70Z" fill="#2563EB" fill-opacity="0.22"/>
            <path d="M0 95C310 40 560 135 890 82C1160 38 1310 102 1440 76V165H0V95Z" fill="#0B5AA8" fill-opacity="0.68"/>
            <path d="M0 120C380 74 680 144 1020 98C1240 68 1360 114 1440 96V165H0V120Z" fill="#08488A"/>
          </svg>
        </div>
        """,
        unsafe_allow_html=True,
    )
