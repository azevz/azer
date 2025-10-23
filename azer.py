# app.py
import streamlit as st
import requests
import json
import time
from typing import List, Dict

st.set_page_config(page_title="HTTP Requester (Safe Streamlit)", layout="wide")

st.title("محاكي/مرسل طلبات HTTP — Streamlit")
st.markdown(
    """
تطبيق آمن لتحويل سكربت `requests` إلى واجهة تفاعلية. **لا تدخل بيانات حساسة** مثل كلمات السر أو توكنات إذا لم تكن متأكّنًا.
- استخدم *Dry run* لعرض ما سيتم إرساله دون تنفيذ.
- الحدّ الأقصى للتكرارات الافتراضي هو 50 لتجنّب تحميل الخوادم.
"""
)

# ----- Sidebar for general options -----
st.sidebar.header("خيارات عامة")
url = st.sidebar.text_input("URL", value="https://old.bitchute.com/video/EZvS0v6rrIKq/")
method = st.sidebar.selectbox("HTTP Method", ["GET", "POST", "PUT", "DELETE", "HEAD"], index=0)
content_type = st.sidebar.selectbox("Content-Type (عند وجود body)", ["application/json", "application/x-www-form-urlencoded", "text/plain"], index=0)
simulate = st.sidebar.checkbox("Dry run (لا ترسل طلبات فعليًا)", value=True)
max_requests = st.sidebar.slider("عدد الطلبات (حد أقصى)", min_value=1, max_value=200, value=20)
delay = st.sidebar.slider("تأخير بين الطلبات بالثواني", min_value=0.0, max_value=5.0, value=0.1, step=0.1)

# ----- Headers input -----
st.subheader("رؤوس (Headers)")
st.markdown("ادخل رؤوس HTTP كـ JSON. أمثلة:\n`{\"User-Agent\": \"Mozilla/5.0\", \"X-Forwarded-For\": \"1.2.3.4\"}`")
headers_raw = st.text_area("Headers (JSON)", value=json.dumps({
    "User-Agent": "Mozilla/5.0 (Windows NT 6.1; rv:109.0) Gecko/20100101 Firefox/115.0",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    # 'Authorization': '<REDACTED>',
}, indent=2), height=140)

# ----- Body input -----
st.subheader("جسم الطلب (Body)")
st.markdown("لو كان لديك JSON في السكربت الأصلي ضع هنا نسخة معدّلة/مؤمّنة (أو اترك فارغًا لطلبات GET).")
body_raw = st.text_area("Body (JSON or plain)", height=180, value=json.dumps({
    # مثال آمن؛ استبدل القيم قبل الإرسال الفعلي إذا لزم
    "password": "<REDACTED>",
    "age": "30",
    "birth_date": "1995-01-03",
    "email": "example@example.com",
    "tumblelog": "DefiantFrenzySwarm",
    "redirect_to": "/",
}, indent=2))

# ----- X-Forwarded-For generator or custom list -----
st.subheader("قوائم X-Forwarded-For (اختياري)")
mode = st.radio("اختر طريقة توليد عناوين IP:", ("قائمة يدوية", "مولّد متسلسل (آمن)"), index=1)

ip_list: List[str] = []
if mode == "قائمة يدوية":
    ips_text = st.text_area("أدخل عناوين IP سطراً بسطر (أو فارغ)", height=100)
    if ips_text.strip():
        ip_list = [line.strip() for line in ips_text.splitlines() if line.strip()]
else:
    base_prefix = st.text_input("بادئة IP (مثال: 192.0.2.)", value="198.51.100.")
    start = st.number_input("ابدأ من", min_value=0, max_value=254, value=1)
    count = st.number_input("كم عنوان تولّد؟", min_value=1, max_value=200, value=min(max_requests, 20))
    # توليد آمن لعناوين IPv4
    for i in range(int(count)):
        last = (int(start) + i) % 255
        ip_list.append(f"{base_prefix}{last}")

# Safety check: prevent huge lists
if len(ip_list) > 1000:
    st.warning("قائمة العناوين طويلة جداً — سيتم اقتصارها على أول 1000 عنوان.")
    ip_list = ip_list[:1000]

# ----- Action buttons -----
st.markdown("---")
col1, col2 = st.columns([1, 1])
with col1:
    if st.button("استعراض (Dry run preview)"):
        simulate = True
        st.session_state.get_preview = True
with col2:
    send_button = st.button("أرسل الطلبات الآن" + ("" if not simulate else " (لكن Dry run مفعل)"))

# ----- Parse headers and body safely -----
def parse_json_or_plain(text: str):
    text = text.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except Exception:
        return text  # نص عادي

try:
    headers = json.loads(headers_raw) if headers_raw.strip() else {}
except Exception as e:
    st.error(f"خطأ في صيغة الـ headers JSON: {e}")
    st.stop()

body_value = parse_json_or_plain(body_raw)

# detect sensitive-looking fields and warn
sensitive_keys = [k for k in headers.keys() if k.lower() in ("authorization", "cookie", "x-csrf", "x-xsrf-token")]
if sensitive_keys:
    st.warning(f"تم اكتشاف حقول حسّاسة في الرؤوس: {sensitive_keys}. تأكد أنك تريد إدخالها.")

if isinstance(body_value, dict):
    sensitive_in_body = [k for k in body_value.keys() if any(s in k.lower() for s in ("pass", "token", "auth", "secret"))]
    if sensitive_in_body:
        st.warning(f"حقول حساسة محتملة في الجسم: {sensitive_in_body} — لا تدخل بيانات حقيقية إن لم تكن متأكداً.")

# ----- Prepare results container -----
results = []
max_to_send = min(max_requests, len(ip_list) if ip_list else max_requests)

# ----- Execution (or preview) -----
def make_one_request(target_url: str, method: str, headers: Dict[str, str], body, ip_override: str = None):
    local_headers = dict(headers) if headers else {}
    if ip_override:
        local_headers["X-Forwarded-For"] = ip_override
    try:
        if method == "GET":
            r = requests.get(target_url, headers=local_headers, timeout=15)
        elif method == "POST":
            if content_type == "application/json" and isinstance(body, (dict, list)):
                r = requests.post(target_url, headers={**local_headers, "Content-Type": content_type}, json=body, timeout=15)
            else:
                r = requests.post(target_url, headers={**local_headers, "Content-Type": content_type}, data=body, timeout=15)
        elif method == "PUT":
            r = requests.put(target_url, headers=local_headers, json=body if isinstance(body, (dict, list)) else None, data=None if isinstance(body, (dict,list)) else body, timeout=15)
        elif method == "DELETE":
            r = requests.delete(target_url, headers=local_headers, timeout=15)
        else:
            r = requests.request(method, target_url, headers=local_headers, timeout=15)
        # capture summary
        text_snippet = r.text[:400] if r.text else ""
        return {"status_code": r.status_code, "headers": dict(r.headers), "snippet": text_snippet}
    except Exception as e:
        return {"error": str(e)}

# If user clicked preview or send, run loop
if st.session_state.get("get_preview", False) or send_button:
    st.session_state.get_preview = False
    st.info("جارٍ التنفيذ... (سيتم اقتصار العدد بحسب الإعدادات والقيود الأمنية)")
    progress_bar = st.progress(0)
    to_iterate = ip_list if ip_list else [None] * max_to_send
    # If ip_list smaller than requested, adjust
    total = min(len(to_iterate), max_to_send) if to_iterate else max_to_send
    if total == 0:
        st.warning("لا عناوين IP مُحددة. سيتم إرسال نفس الطلب مرّة واحدة بدون X-Forwarded-For.")
        total = 1
        to_iterate = [None]

    for idx, ip in enumerate(to_iterate[:total]):
        # Dry run: show what would be sent
        preview_payload = {
            "url": url,
            "method": method,
            "headers": {**headers, ("X-Forwarded-For" if ip else ""): ip} if ip else headers,
            "body": body_value
        }
        if simulate or not send_button:
            results.append({"index": idx+1, "ip": ip, "preview": preview_payload})
        else:
            # actual send
            res = make_one_request(url, method, headers, body_value, ip_override=ip)
            results.append({"index": idx+1, "ip": ip, "response": res})
            time.sleep(delay)
        progress_bar.progress(int(((idx+1)/total) * 100))

    st.success("انتهى التنفيذ (أو المعاينة).")
    # Display results
    if simulate or not send_button:
        st.subheader("معاينة الطلبات (Dry run)")
        for r in results:
            st.markdown(f"**#{r['index']} — X-Forwarded-For:** `{r['ip']}`")
            st.code(json.dumps(r["preview"], default=str, indent=2), language="json")
    else:
        st.subheader("نتائج الاستجابات")
        for r in results:
            st.markdown(f"**#{r['index']} — X-Forwarded-For:** `{r['ip']}`")
            resp = r.get("response", {})
            if "error" in resp:
                st.error(f"خطأ: {resp['error']}")
            else:
                st.write(f"Status: {resp.get('status_code')}")
                st.write("Headers (مقتطف):")
                st.write({k: resp["headers"].get(k) for k in list(resp.get("headers", {}).keys())[:5]})
                st.text_area("مقتطف من المحتوى", value=resp.get("snippet", ""), height=150)

    # download results
    st.download_button("تحميل النتائج كـ JSON", data=json.dumps(results, indent=2, ensure_ascii=False), file_name="results.json", mime="application/json")

st.markdown("---")
st.caption("تنبيه أمني: إرسال عدد كبير من الطلبات إلى خوادم طرف ثالث بدون إذن يُعد إساءة استخدام وقد يكون غير قانوني. استعمل هذا التطبيق بحكمة.")
