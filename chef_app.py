import streamlit as st
import google.generativeai as genai
from fpdf import FPDF
import os
import re
import requests
from requests.auth import HTTPBasicAuth
import streamlit.components.v1 as components
import markdown # 상단에 추가
import gspread
from google.oauth2.service_account import Credentials
from datetime import datetime, timezone, timedelta
import json

# --- [사용 횟수 정책: 무료 3회/일 + 광고 보상 티켓, 프리미엄은 무제한] ---
# 껍데기(앱인토스 미니앱 `bw-chef`)가 아래 쿼리를 붙여 이 화면을 띄웁니다.
#   ?premium=1            프리미엄: 무제한 분석(횟수 차감 없음)
#   ?free_ticket=N        리워드 광고로 받은 "무료 분석권" N장 (하루 최대 3장)
#   ?used=N&used_date=... 이 기기에서 오늘 이미 쓴 분석 횟수 (껍데기 localStorage 장부)
#   ?embed=true           상단 툴바 숨해 앱처럼 보이게(참고용, 동작에는 영향 없음)
DAILY_FREE_LIMIT = 3   # 무료 사용자 하루 기본 횟수
MAX_FREE_TICKETS = 3   # 광고 보상으로 받을 수 있는 하루 최대 티켓 수 (껍데기 장부와 같은 상한)
KST = timezone(timedelta(hours=9))


def today_key():
    """사용 횟수를 세는 날짜 키 (한국 시간 기준 YYYY-MM-DD). 껍데기의 todayKey()와 같은 날짜를 써요."""
    return datetime.now(KST).strftime("%Y-%m-%d")


def _safe_count(value, upper=None, default=0):
    """쿼리 문자열을 0 이상의 정수로 바꿔요. (망가진 값은 기본값)"""
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    if number < 0:
        return 0
    if upper is not None:
        return min(number, upper)
    return number


def notify_parent(message_type, **payload):
    """껍데기(앱인토스 미니앱)에 메시지를 보내요. 일반 브라우저에서는 아무 일도 일어나지 않아요.

    components.html은 Streamlit 페이지 안에 sandbox iframe을 하나 더 만들기 때문에,
    `window.parent`는 Streamlit 페이지 자신이에요. 껍데기까지 닿으려면 `window.top`을 써요.
    (sandbox라 origin이 'null'로 오니까 껍데기는 origin 'null'도 받아 줍니다)
    """
    try:
        body = json.dumps({"type": message_type, **payload})
        components.html(
            f"<script>window.top.postMessage({body}, '*');</script>",
            height=0,
        )
    except Exception:
        pass

# --- [구글 시트에서 미포스팅 목록 가져오기] ---
def get_pending_recipes():
    try:
        scope = ["https://spreadsheets.google.com/feeds", "https://www.googleapis.com/auth/drive"]
        creds_info = st.secrets["GCP_SERVICE_ACCOUNT"]
        creds = Credentials.from_service_account_info(creds_info, scopes=scope)
        client = gspread.authorize(creds)
        
        sheet = client.open("AI_Chef_Contents").sheet1
        all_records = sheet.get_all_records()
        
        # '포스팅여부'가 'No'인 행만 필터링 (행 번호도 같이 저장해야 나중에 'Yes'로 바꿀 수 있어유!)
        pending = []
        for i, row in enumerate(all_records):
            if row.get('포스팅여부') == 'No':
                row['row_idx'] = i + 2 # 헤더가 1번이라 데이터는 2번부터 시작!
                pending.append(row)
        return pending, sheet
    except Exception as e:
        st.error(f"시트 읽기 실패: {e}")
        return [], None
        
# --- [구글 시트 기록 함수] ---
def save_to_google_sheet(ingredients, title, content):
    try:
        # 1. 인증 정보 설정 (Secrets의 GCP_SERVICE_ACCOUNT 사용)
        scope = ["https://spreadsheets.google.com/feeds", "https://www.googleapis.com/auth/drive"]
        creds_info = st.secrets["GCP_SERVICE_ACCOUNT"]
        creds = Credentials.from_service_account_info(creds_info, scopes=scope)
        client = gspread.authorize(creds)
        
        # 2. 시트 열기 (정확한 시트 이름 입력!)
        sheet = client.open("AI_Chef_Contents").sheet1
        
        # 3. 기록할 데이터 준비
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        # 날짜, 재료, 제목, 내용, 포스팅여부(No) 순서입니다요.
        row = [now, ingredients, title, content, "No"]
        
        sheet.append_row(row)
        return True
    except Exception as e:
        # 시트 저장은 사용자에게 에러를 보여줄 필요까진 없으니 로그만 남깁니다요.
        print(f"시트 기록 실패: {e}")
        return False

# --- [GitHub Issues 구독 예약자 연동 함수] ---
# --- [GitHub Issues 구독 예약자 연동 함수] ---
def save_to_github_issues(email):
    try:
        # 스트림릿 Secrets에서는 토큰과 레포 이름만 가져옵니다.
        token = st.secrets["GITHUB_TOKEN"]
        repo_name = st.secrets["GITHUB_REPO_NAME"]
        
        # 💡 형님의 깃허브 아이디(OWNER)를 여기에 직접 하드코딩해서 Secrets 누락 문제를 해결합니다!
        # (만약 깃허브 아이디가 다른 거라면 아래 "leebs" 대신 진짜 아이디를 적어주셔요 형님!)
        repo_owner = "leebs" 
        
        url = f"https://api.github.com/repos/{repo_owner}/{repo_name}/issues"
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"
        }
        
        title = f"🚀 [AI 흑백요리사 Pro] 월 구독 사전 예약 신청 ({email})"
        body = f"""### 👨‍🍳 AI 흑백요리사 Pro 월 구독 사전 예약
---
- **혜택을 받으실 이메일:** {email}
- **신청 상품:** 월 9,900원 요금제 (사전 예약 50% 할인 대상)
- **접수 시간:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
---
*본 이슈는 'AI 흑백요리사' 솔라매니저 스타일 구독 폼을 통해 자동 생성되었습니다.*"""
        
        payload = {
            "title": title,
            "body": body,
            "labels": ["bw-chef-pro", "subscription-pre-order"]
        }
        
        res = requests.post(url, headers=headers, json=payload)
        return res.status_code == 201
    except Exception as e:
        st.error(f"깃허브 전송 중 오류 발생: {e}")
        return False

# --- [1. 수익형 본문 정제 및 링크 삽입 함수] ---
def inject_monetization(text):
    # 지저분한 구분선 먼저 제거
    clean_text = text.replace("---", "")
    
    # 쿠팡 파트너스 키워드 및 링크 (형님의 실제 링크로 교체하셔요!)
    coupang_keywords = {
        "프라이팬": "https://link.coupang.com/a/dZQtZs",
        "냄비": "https://link.coupang.com/a/dZQvKh",
        "칼": "https://link.coupang.com/a/dZQzJx",
        "에어프라이어": "https://link.coupang.com/a/dZQAN5",
        "믹서기": "https://link.coupang.com/a/dZQBq0"
    }
    
    # 본문 내 키워드에 수익형 링크 삽입
    for word, link in coupang_keywords.items():
        if word in clean_text:
            # 텍스트 내 단어를 링크가 포함된 형태로 치환
            replacement = f'<strong>{word}</strong> <a href="{link}" style="color: #ff4200; font-weight: bold; text-decoration: none;">[🛒 최저가 확인]</a>'
            clean_text = clean_text.replace(word, replacement)

    # 마크다운을 정갈한 HTML로 변환 (### -> <h2> 등)
    html_body = markdown.markdown(clean_text)
    
    # 하단 서비스 홍보 문구 추가
    footer_html = f"""
    <div style="margin-top: 50px; padding: 20px; border-top: 2px solid #f0f0f0; background-color: #f9f9f9; border-radius: 10px; text-align: center;">
        <p style="color: #555; font-size: 16px; margin-bottom: 10px;">👨‍🍳 <b>이 레시피는 AI 흑백요리사가 분석한 맞춤형 식단입니다.</b></p>
        <p style="color: #888; font-size: 14px; margin-bottom: 20px;">더 많은 맞춤형 레시피와 영양 분석 리포트를 원하신다면 아래 서비스에 방문해 보세요!</p>
        <a href="https://bw-chef.streamlit.app" style="display: inline-block; padding: 12px 25px; background-color: #111827; color: #ffffff; text-decoration: none; border-radius: 5px; font-weight: bold;">나도 냉장고 분석 받기 🚀</a>
    </div>
    """
    
    return f'<div class="recipe-post" style="line-height: 1.8; font-size: 16px;">{html_body}{footer_html}</div>'

# --- [2. 워드프레스 미디어 업로드 함수: 썸네일용] ---
def upload_wp_media(img_bytes, filename):
    try:
        wp_url = f"{st.secrets['WP_URL']}/wp-json/wp/v2/media"
        user = st.secrets["WP_USER"]
        app_pw = st.secrets["WP_APP_PW"]
        
        headers = {
            "Content-Disposition": f"attachment; filename={filename}",
            "Content-Type": "image/jpeg"
        }
        
        res = requests.post(wp_url, auth=HTTPBasicAuth(user, app_pw), headers=headers, data=img_bytes)
        if res.status_code == 201:
            return res.json()['id'] # 업로드된 이미지 ID 반환
        return None
    except:
        return None

# --- [3. 최종 통합 포스팅 함수] ---
def post_to_wordpress_pro(title, content, img_bytes):
    try:
        # 본문 정제 및 수익화 작업
        final_html = inject_monetization(content)
        
        # 썸네일 업로드 시도
        media_id = upload_wp_media(img_bytes, "chef_thumbnail.jpg")
        
        # 워드프레스 글 발행
        wp_url = f"{st.secrets['WP_URL']}/wp-json/wp/v2/posts"
        user = st.secrets["WP_USER"]
        app_pw = st.secrets["WP_APP_PW"]
        
        payload = {
            "title": title,
            "content": final_html,
            "status": "publish",
            "featured_media": media_id if media_id else None
        }
        
        res = requests.post(wp_url, auth=HTTPBasicAuth(user, app_pw), json=payload)
        return res.status_code == 201
    except Exception as e:
        st.error(f"포스팅 오류: {e}")
        return False

# --- [2. 축하 시스템] ---
def play_celebration():
    st.balloons()
    confetti_js = """
    <script src="https://cdn.jsdelivr.net/npm/canvas-confetti@1.6.0/dist/confetti.browser.min.js"></script>
    <script>
        var count = 200;
        var defaults = { origin: { y: 0.7 }, zIndex: 10000 };
        function fire(particleRatio, opts) {
          confetti(Object.assign({}, defaults, opts, { particleCount: Math.floor(count * particleRatio) }));
        }
        fire(0.25, { spread: 26, startVelocity: 55 });
        fire(0.2, { spread: 60 });
        fire(0.35, { spread: 100, decay: 0.91, scalar: 0.8 });
        fire(0.1, { spread: 120, startVelocity: 25, decay: 0.92, scalar: 1.2 });
        fire(0.1, { spread: 120, startVelocity: 45 });
    </script>
    """
    components.html(confetti_js, height=1)

# --- [4. 초기 설정] ---
if 'chef_result' not in st.session_state: st.session_state.chef_result = None

st.set_page_config(page_title="AI 흑백요리사", page_icon="👨‍🍳", layout="centered")

try:
    genai.configure(api_key=st.secrets["MY_API_KEY"])
except:
    st.error("⚠️ API 키가 설정되지 않았습니다. Secrets를 확인해 주셔요!")

# --- [5. 메인 UI] ---
st.markdown("""
    <style>
    /* 메인 배경 및 폰트 설정 */
    .main { background-color: #0f172a; color: #f8fafc; }
    .stButton>button {
        width: 100%;
        border-radius: 10px;
        background: linear-gradient(45deg, #1e293b, #334155);
        color: white;
        border: 1px solid #475569;
        font-weight: bold;
        padding: 0.6rem;
    }
    .stButton>button:hover { background: #475569; border-color: #94a3b8; }
    
    /* 카드 스타일 컨테이너 */
    .report-card {
        background-color: #1e293b;
        padding: 2rem;
        border-radius: 15px;
        border: 1px solid #334155;
        box-shadow: 0 10px 15px -3px rgba(0, 0, 0, 0.1);
        margin-bottom: 2rem;
    }

    /* 솔라매니저 스타일: 상단 Pro 시작 버튼 컴포넌트 */
    .sol-pro-badge {
        display: inline-block;
        background-color: #ffffff;
        color: #333333;
        border: 1px solid #e2e8f0;
        padding: 6px 14px;
        border-radius: 6px;
        font-size: 14px;
        font-weight: bold;
        margin-bottom: 12px;
        box-shadow: 0 1px 2px rgba(0,0,0,0.05);
    }
    /* 솔라매니저 스타일: 파란색 사전 예약 안내 문구 */
    .sol-notice-box {
        background-color: #ebf5ff;
        color: #1e40af;
        padding: 14px 18px;
        border-radius: 8px;
        font-size: 14.5px;
        font-weight: 500;
        margin-bottom: 15px;
    }
    </style>
""", unsafe_allow_html=True)

# --- [마스터 계정 진입용 쿼리 파라미터 제어 (히든 메뉴)] ---
# URL 뒤에 ?mode=admin 을 붙이면 관리자 모드로 곡간 관리가 가능합니다 형님!
query_params = st.query_params
is_admin = query_params.get("mode") == "admin"

# --- [사용 가능 횟수 계산] ---
# 프리미엄이면 무제한, 무료 사용자는 "하루 기본 3회 + 광고 보상 티켓"만큼 분석할 수 있어요.
is_premium = str(query_params.get("premium", "0")) == "1"
bonus_tickets = _safe_count(query_params.get("free_ticket", "0"), upper=MAX_FREE_TICKETS)
usage_limit = DAILY_FREE_LIMIT + bonus_tickets

# 사용 횟수는 session_state(Streamlit 세션)와 URL(?used=&used_date=) 중 큰 값을 써요.
# iframe이 다시 뜨거나 새로 고쳐도 남은 횟수가 되살아나지 않게 하려는 장치예요.
#   - 세션 안에서의 연속 분석: session_state로 유지
#   - 화면 리로드: 껍데기가 붙여 주는 ?used= 값을 session_state와 합쳐 복원
today = today_key()
url_used = (
    _safe_count(query_params.get("used", "0"))
    if str(query_params.get("used_date", "")) == today
    else 0
)
if st.session_state.get("usage_date") != today:
    st.session_state.usage_date = today
    st.session_state.used_count = 0
st.session_state.used_count = max(int(st.session_state.get("used_count", 0)), url_used)
used_today = int(st.session_state.used_count)

if is_premium:
    remaining_uses = None  # 무제한
    is_locked = False
else:
    remaining_uses = max(0, usage_limit - used_today)
    is_locked = remaining_uses <= 0

# --- [메인 헤더 및 상단 이미지 정렬 섹션] ---
img_bot_col1, img_bot_col2, img_bot_col3 = st.columns([1, 8, 1])
with img_bot_col2:
    st.image("chef2.png", use_container_width=True)

st.markdown('<div style="text-align: center; padding: 1rem 0;">', unsafe_allow_html=True)
st.markdown('<h1 style="font-size: 2.5rem; font-weight: 800; color: #475569;">👨‍🍳 AI 흑백요리사(영양사)</h1>', unsafe_allow_html=True)
st.markdown('<p style="color: #94a3b8; font-size: 1.1rem;">당신의 냉장고 사진 한 장으로 시작되는 미식 대결</p>', unsafe_allow_html=True)
st.markdown('</div>', unsafe_allow_html=True)

# --- [사용 현황 배지] 프리미엄은 무제한, 무료는 오늘 남은 횟수를 보여 줘요. ---
if is_premium:
    st.markdown(
        '<div style="text-align:center; margin: 4px 0 14px;">'
        '<span style="background:#facc15; color:#111827; padding:6px 14px; border-radius:999px;'
        ' font-weight:700; font-size:14px;">프리미엄 · 무제한 분석</span></div>',
        unsafe_allow_html=True,
    )
else:
    ticket_note = f" + 광고 보상 {bonus_tickets}회" if bonus_tickets else ""
    st.markdown(
        '<div style="text-align:center; margin: 4px 0 14px;">'
        '<span style="background:#1e293b; color:#e2e8f0; padding:6px 14px; border-radius:999px;'
        ' font-weight:600; font-size:14px; border:1px solid #334155;">'
        f"오늘 남은 무료 분석 {remaining_uses}회 (하루 {DAILY_FREE_LIMIT}회{ticket_note})"
        '</span></div>',
        unsafe_allow_html=True,
    )

uploaded_img = st.file_uploader("📸 냉장고 사진 업로드", type=["jpg", "jpeg", "png"])

if uploaded_img:
    st.image(uploaded_img, use_container_width=True)

if is_locked:
    # 남은 횟수가 0이면 분석을 막고, 리워드 광고나 프리미엄으로 안내해요.
    st.warning("오늘 무료 분석을 모두 사용했어요. 하단의 리워드 광고를 보거나 프리미엄으로 업그레이드해 주세요")
    if st.button("🎁 무료 분석권 더 받기 / 프리미엄 업그레이드"):
        # 껍데기의 페이월(리워드 광고 + 프리미엄 결제)을 열어 달라고 알려 줘요.
        notify_parent("SHOW_PAYWALL")
    st.session_state.chef_result = None
elif uploaded_img:
    if st.button("🔥 레시피 대결 시작!"):
        with st.status("👨‍🍳 셰프들이 재료를 분석하고 있습니다...", expanded=True) as status:
            try:
                model = genai.GenerativeModel('models/gemini-2.5-flash')
                img_data = uploaded_img.read()
                img_part = {"mime_type": uploaded_img.type, "data": img_data}
                
                prompt = """사진 속 식재료를 분석해서 다음 양식으로 작성해줘:
                1. 분석된 식재료 리스트
                2. [백수저 레시피] - 건강과 영양 중심
                3. [흑수저 레시피] - 자극적이고 맛 중심
                4. 영양사 총평 (블로그 포스팅에 적합한 말투로 부탁해)"""
                
                response = model.generate_content([prompt, img_part])
                st.session_state.chef_result = response.text
                status.update(label="✅ 레시피 완성!", state="complete", expanded=False)
                play_celebration()

                # 분석 1회를 사용으로 기록해요. (프리미엄은 차감하지 않아요)
                if not is_premium:
                    st.session_state.used_count = used_today + 1
                    st.session_state.usage_date = today
                    # 화면을 새로 고쳐도 남은 횟수가 남도록 URL에도 함께 남겨요.
                    try:
                        st.query_params["used"] = str(st.session_state.used_count)
                        st.query_params["used_date"] = today
                    except Exception:
                        pass
                    # 껍데기(앱인토스 미니앱) localStorage 장부에도 알려 줘요.
                    notify_parent(
                        "BW_CHEF_USAGE",
                        used=st.session_state.used_count,
                        date=today,
                        limit=usage_limit,
                    )
            except Exception as e:
                st.error(f"🚨 오류 발생: {e}")

# --- [6. 결과 출력 및 솔라매니저 구독 사전 예약 폼 영역] ---
if st.session_state.chef_result:
    st.markdown('<div class="report-card">', unsafe_allow_html=True)
    st.subheader("🏁 AI 셰프들의 요리 제안")
    st.write(st.session_state.chef_result)
    st.markdown('</div>', unsafe_allow_html=True)
    
    st.markdown("---")
    
    # 🌟 솔라매니저 AI 스타일 월 구독형 사전 예약 UI (2.png 단독 반영)
    st.markdown('<div class="sol-pro-badge">월 9,900원에 Pro 시작하기</div>', unsafe_allow_html=True)
    st.markdown('<div class="sol-notice-box">현재 Pro 버전은 사전 예약 중입니다. 특별 혜택을 놓치지 마세요!</div>', unsafe_allow_html=True)
    
    with st.container():
        st.markdown('<div style="color: #f8fafc; font-weight: 500; font-size: 14px; margin-bottom: 5px;">혜택을 받으실 이메일</div>', unsafe_allow_html=True)
        p_email = st.text_input("혜택을 받으실 이메일", placeholder="example@email.com", key="premium_email", label_visibility="collapsed")
        
        st.markdown('<div style="margin-top: 10px;"></div>', unsafe_allow_html=True)
        
        if st.button("사전 예약하고 50% 할인받기"):
            if not p_email.strip():
                st.error("❌ 이메일 주소를 입력해 주셔요!")
            elif "@" not in p_email:
                st.error("❌ 올바른 이메일 형식이 아닙니다.")
            else:
                with st.spinner("예약 신청 정보를 전송 중입니다..."):
                    success = save_to_github_issues(p_email)
                    if success:
                        st.markdown("""
                            <div style="background-color: #e6f4ea; color: #137333; padding: 12px; border-radius: 6px; font-weight: bold; margin-top: 15px; font-size: 15px;">
                                ✅ 예약 완료!
                            </div>
                        """, unsafe_allow_html=True)
                    else:
                        st.error("❌ 등록에 실패했습니다. 관리자 Secrets 세팅(GITHUB_TOKEN 등)을 확인해 주셔요.")

# --- [7. 히든 관리자 모드 메뉴] ---
# 형님이 워드프레스/곡간 관리를 하실 때는 서비스 주소 뒤에 ?mode=admin 을 붙여서 접속하시면 입력창 없이 바로 뜹니다!
if is_admin:
    st.markdown("---")
    st.warning("😎 관리자 전용: 콘텐츠 곡간(구글 시트) 관리 모드")
    
    if st.button("📦 곡간에서 미발행 레시피 불러오기"):
        pending_list, sheet = get_pending_recipes()
        st.session_state.pending_recipes = pending_list
        st.success(f"총 {len(pending_list)}개의 새 레시피를 찾았습니다요!")

    if 'pending_recipes' in st.session_state and st.session_state.pending_recipes:
        for idx, item in enumerate(st.session_state.pending_recipes):
            with st.expander(f"📌 [{item['날짜']}] {item['레시피제목']}"):
                st.write(f"**분석된 재료:** {item['분석된재료']}")
                st.markdown("---")
                new_title = st.text_input(f"제목 수정 ({idx})", value=item['레시피제목'], key=f"title_{idx}")
                new_content = st.text_area(f"본문 수정 ({idx})", value=item['레시피내용'], height=200, key=f"content_{idx}")
                
                if st.button(f"🚀 이 글 바로 포스팅하기 ({idx})", key=f"btn_{idx}"):
                    with st.spinner("워드프레스 전송 및 시트 업데이트 중..."):
                        success = post_to_wordpress_pro(new_title, new_content, None) 
                        if success:
                            _, sheet = get_pending_recipes()
                            sheet.update_cell(item['row_idx'], 5, "Yes")
                            st.success("💰 포스팅 성공 및 곡간 업데이트 완료!")
                            st.rerun()
                        else:
                            st.error("❌ 포스팅 실패. 로그를 확인하셔요.")
