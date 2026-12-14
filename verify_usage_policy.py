"""chef_app.py 사용 횟수 정책 검증 (Streamlit AppTest, 무거운 의존성은 스텁)"""
import datetime
import sys
import types

# --- 무거운 의존성 스텁 (AppTest는 스크립트를 그대로 import하지 않고 실행하므로 sys.modules에 등록) ---
def stub(name, **attrs):
    module = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(module, key, value)
    sys.modules[name] = module
    return module

google = __import__("google")  # 실제 namespace 패키지(protobuf가 함께 써요)에 가짜 하위 모듈만 끼워요
genai = stub("google.generativeai")
genai.configure = lambda **kwargs: None
genai.GenerativeModel = lambda *args, **kwargs: types.SimpleNamespace(
    generate_content=lambda *a, **k: types.SimpleNamespace(text="스텁 결과")
)
google.generativeai = genai
oauth2 = stub("google.oauth2")
oauth2.service_account = stub("google.oauth2.service_account", Credentials=object)
google.oauth2 = oauth2
stub("gspread", authorize=lambda creds: None)
stub("fpdf", FPDF=object)
stub("markdown", markdown=lambda text: text)

from streamlit.testing.v1 import AppTest  # noqa: E402


def run(**params):
    at = AppTest.from_file("chef_app.py", default_timeout=60)
    for key, value in params.items():
        at.query_params[key] = value
    at.run()
    return at


def texts(at):
    out = []
    for element in list(at.markdown) + list(at.warning) + list(at.caption) + list(at.info):
        out.append(getattr(element, "value", "") or "")
    return "\n".join(out)


def button_labels(at):
    return [button.label for button in at.button]


TODAY = (datetime.datetime.utcnow() + datetime.timedelta(hours=9)).strftime("%Y-%m-%d")

failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  ← {detail}"))
    if not condition:
        failures.append(name)


# 1) 기본(무료): 하루 3회, 남은 3회
at = run(embed="true")
body = texts(at)
check("무료 기본: 남은 3회 표시", "오늘 남은 무료 분석 3회" in body, body[:400])
check("무료 기본: 예외 없음", not at.exception, at.exception)
check("무료 기본: 분석 버튼 대신 안내는 없음", not any("무료 분석을 모두 사용" in t for t in [body]))

# 2) 프리미엄: 무제한 배지
at = run(embed="true", premium="1")
body = texts(at)
check("프리미엄: 무제한 배지", "프리미엄 · 무제한 분석" in body, body[:400])
check("프리미엄: 남은 횟수 문구 없음", "오늘 남은 무료 분석" not in body)
check("프리미엄: 예외 없음", not at.exception, at.exception)

# 3) 무료 3회를 다 쓴 상태(껍데기가 used=3을 붙임): 분석 막고 안내
at = run(embed="true", used="3", used_date=TODAY)
body = texts(at)
check("잠금: 안내 문구", "오늘 무료 분석을 모두 사용했어요. 하단의 리워드 광고를 보거나 프리미엄으로 업그레이드해 주세요" in body, body[:600])
check("잠금: 남은 0회 표시", "오늘 남은 무료 분석 0회" in body, body[:400])
labels = button_labels(at)
check("잠금: 레시피 버튼 숨김", "🔥 레시피 대결 시작!" not in labels, labels)
check("잠금: 업그레이드 버튼 보임", any("무료 분석권 더 받기" in l for l in labels), labels)

# 4) 보상 티켓 2장(free_ticket=2) + used=3 → 남은 2회
at = run(embed="true", used="3", used_date=TODAY, free_ticket="2")
body = texts(at)
check("티켓: 남은 2회", "오늘 남은 무료 분석 2회" in body, body[:400])
check("티켓: 광고 보상 표기", "광고 보상 2회" in body, body[:400])

# 5) used_date가 어제면 오늘 사용 0으로 리셋
at = run(embed="true", used="3", used_date="2020-01-01")
body = texts(at)
check("날짜 지남: 남은 3회로 리셋", "오늘 남은 무료 분석 3회" in body, body[:400])

# 6) free_ticket 상한(3장)
at = run(embed="true", free_ticket="9")
body = texts(at)
check("티켓 상한: 3+3=6회", "오늘 남은 무료 분석 6회" in body, body[:400])

# 7) 망가진 파라미터에도 앱이 죽지 않음
at = run(embed="true", used="abc", free_ticket="-5", premium="yes")
body = texts(at)
check("망가진 값: 예외 없음", not at.exception, at.exception)
check("망가진 값: 무료 3회", "오늘 남은 무료 분석 3회" in body, body[:400])

# 8) 관리자 모드 유지
at = run(embed="true", mode="admin")
body = texts(at)
check("관리자 모드: 안내 유지", "관리자 전용: 콘텐츠 곡간(구글 시트) 관리 모드" in body, body[:600])

# 9) 실제 분석 1회: 남은 횟수 차감·URL(?used=) 반영 (Gemini는 스텁)
TINY_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c6300010000050001"
    "0d0a2db40000000049454e44ae426082"
)
at = AppTest.from_file("chef_app.py", default_timeout=60)
at.query_params["embed"] = "true"
at.run()
at.file_uploader[0].set_value(("fridge.png", TINY_PNG, "image/png"))
at.run()
labels = button_labels(at)
check("분석 전: 레시피 버튼 보임", "🔥 레시피 대결 시작!" in labels, labels)
analyze = [b for b in at.button if b.label == "🔥 레시피 대결 시작!"][0]
analyze.click()
at.run()
check("분석 1회: 예외 없음", not at.exception, at.exception)
check("분석 1회: session_state.used_count == 1", at.session_state["used_count"] == 1, at.session_state["used_count"])
check("분석 1회: URL used=1", at.query_params.get("used") == "1", dict(at.query_params))
check("분석 1회: URL used_date 오늘", at.query_params.get("used_date") == TODAY, dict(at.query_params))
check("분석 1회: 결과 렌더", "스텁 결과" in texts(at) or "스텁 결과" in str(at.session_state["chef_result"]), texts(at)[:300])

# 9-1) 3번째까지 쓰면 잠금
at = run(embed="true", used="3", used_date=TODAY)
at.file_uploader[0].set_value(("fridge.png", TINY_PNG, "image/png"))
at.run()
check("잠금: 사진을 올려도 분석 불가", "🔥 레시피 대결 시작!" not in button_labels(at), button_labels(at))

# 9-2) 프리미엄은 차감 없음
at = run(embed="true", premium="1")
at.file_uploader[0].set_value(("fridge.png", TINY_PNG, "image/png"))
at.run()
[b for b in at.button if b.label == "🔥 레시피 대결 시작!"][0].click()
at.run()
check("프리미엄: used_count 그대로 0", at.session_state["used_count"] == 0, at.session_state["used_count"])
check("프리미엄: used 쿼리 없음", at.query_params.get("used") is None, dict(at.query_params))

print()
print("실패:", failures if failures else "없음")
sys.exit(1 if failures else 0)
