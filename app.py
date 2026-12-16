import os, re, json, time, hmac, hashlib, threading
from collections import deque
import requests
from flask import Flask, request, abort

# ================= SETTINGS (change these to your own) =================
API_VERSION = os.getenv("IG_API_VERSION", "v26.0")
BASE = os.getenv("IG_GRAPH_BASE", f"https://graph.facebook.com/{API_VERSION}")
IG_ID = os.getenv("INSTAGRAM_ACCOUNT_ID", "")   # Instagram account ID (17841...)
SEND_PATH = f"{IG_ID}/messages" if IG_ID else "me/messages"
ENABLE_REFRESH = os.getenv("IG_ENABLE_REFRESH", "0") == "1"  # keep 0: the token never expires

APP_SECRET = os.environ["INSTAGRAM_APP_SECRET"]
VERIFY_TOKEN = os.environ["INSTAGRAM_VERIFY_TOKEN"]
START_TOKEN = os.environ["INSTAGRAM_ACCESS_TOKEN"]  # only in Render Environment Variables

# ---- ZedKing links ----
SITE = "https://zedking.in"
COURSES = "https://zedking.in/courses"
ADMISSION = "https://zedking.in/admission"
WHATSAPP = "https://wa.me/919416111612"
TELEGRAM = "https://t.me/Zedking_Institute"
STUDY_APP = "https://play.google.com/store/apps/details?id=com.zedking"

# If a comment contains this keyword (as a whole word), send this message by DM
KEYWORD_REPLIES = {
    "link":  f"Hi! Here are all the courses of Zed King Institute: {COURSES}",
    "fees":  f"Fees and admission details: {ADMISSION} | WhatsApp: {WHATSAPP}",
    "price": f"Fees and admission details: {ADMISSION} | WhatsApp: {WHATSAPP}",
    "app":   f"Download the free Zed-King Study App: {STUDY_APP}",
}
PUBLIC_REPLY = "Check your DM, I have sent you the link!"   # leave "" for no public reply

# Fixed reply: used when the AI is off, has no key, or fails
DM_AUTO_REPLY = (f"Thanks for messaging Zed King Institute! Courses: {COURSES} | "
                 f"Admission: {ADMISSION} | WhatsApp: {WHATSAPP}")

# Comments WITHOUT a keyword (any other comment on a post, reel or video):
COMMENT_AI_PUBLIC = True    # True: the AI writes a short public reply under the comment
COMMENT_AI_DM = True        # True: the AI also sends the full answer to that person by DM
COMMENT_FALLBACK_PUBLIC = ("Thank you for your comment! Please check your DM for details."
                           if COMMENT_AI_DM else
                           "Thank you for your comment! WhatsApp us on +91 94161 11612.")

# ---- AI reply (Groq or Gemini) ----
AI_PROVIDER = os.getenv("AI_PROVIDER", "groq").lower()      # groq, gemini or off
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
AI_MEMORY = 6          # how many recent messages per person the AI remembers

# Everything the AI knows about you. Change it when anything changes.
BUSINESS_INFO = f"""You are the Instagram DM assistant of Zed King Institute
(Zed-King Group of Institute), Kaithal, Haryana, India, running since 2006.
Courses: NIELIT CCC, BCC and O Level, Python, Tally Prime, Digital Marketing,
AI Digital Pro, Java, C, Hardware and Networking, Office Automation,
HSSC and SSC coaching. Placement assistance and certificates are given.
Address: Kaithal - Pundri - Karnal Road, near New Bus Stand,
opp. Hanuman Vatika, Friends Colony, Kaithal 136027.
Phone and WhatsApp: +91 94161 11612
Website: {SITE}   All courses: {COURSES}   Admission and branches: {ADMISSION}
WhatsApp: {WHATSAPP}   Telegram: {TELEGRAM}   Study App: {STUDY_APP}

Course fees (from zedking.in/courses, December 2026; course - duration - fee):
3 months: CCC Rs 6000, CCC Plus Rs 6500, BCC Rs 4500, ACC Rs 3500,
DVP-BCC Rs 6000, DVP-CCC Rs 6000, Python Rs 7000, Java Rs 6000, C Language Rs 4000,
PHP and MySQL Rs 5000, IoT Rs 7500, Cyber Security Rs 10000, PFA Rs 7000,
Tally Prime (3-6 months) Rs 8000.
6 months: AI Digital Pro Rs 35000, Digital Marketing Assistant Rs 15000,
ECC Rs 10500, CCBA Rs 10500, CCWD Rs 12000, Data Entry and Office Assistant Rs 10500.
1 year: O Level Rs 20000, CCA Rs 20000, ACCA Rs 20000, CSD Rs 20000, CDP Rs 20000,
CDA Rs 20000, Web Technology Rs 23000, Office Automation Accounting and Publishing
Rs 20000, Data Analysis Associate/Assistant Rs 20000, Hardware and Networking
Rs 20000, Fire Technology and Industrial Safety Rs 32500, Sub Fire Officer Rs 35000,
Fireman Rs 25000, Health Sanitary Inspector Rs 32000, Stenography Rs 24000.
1.5 years: A Level Rs 36000.
Govt job coaching: SSC (6-12 months) Rs 12500, HSSC (4-8 months) Rs 2500,
Bank PO (4-10 months) Rs 3000, Stenographer (6-12 months) Rs 8000."""

AI_RULES = """Rules: Reply in the same language and style as the user (Hindi,
English or Hinglish). Keep it short: 2 to 4 lines, under 600 characters, plain
text, no markdown. Use only the facts above. When you tell a fee, say that fees
can change and they should confirm on WhatsApp +91 94161 11612. Never invent
fees for courses not listed, dates, batch timings, discounts or results: for
these ask them to call or WhatsApp +91 94161 11612 or open the admission page.
Be polite. If the message is not about the institute or its courses, answer
briefly and bring it back politely."""

# Extra rules for the public reply under a comment (everyone can see it)
COMMENT_RULES = """This message is a PUBLIC comment on our Instagram post, reel
or video. Write ONE short, friendly public reply: 1 to 2 lines, under 200
characters, in the same language as the comment. No links, no fees and no
personal details in public. If they ask something, answer in one line"""
COMMENT_RULES += (" and say that you have sent them the details by DM."
                  if COMMENT_AI_DM else " and ask them to WhatsApp +91 94161 11612.")
# ===================================================================

TOKEN_FILE = "token.json"
app = Flask(__name__)
lock = threading.Lock()
seen = set()            # avoids handling the same webhook twice
history = {}            # sender id -> the last few messages (AI memory)

# ---------------- Token handling ----------------
def load_token():
    if os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE) as f:
            return json.load(f)
    data = {"token": START_TOKEN, "refreshed_at": time.time()}
    save_token(data)
    return data

def save_token(data):
    with open(TOKEN_FILE, "w") as f:
        json.dump(data, f)

def get_token():
    if not ENABLE_REFRESH:
        return START_TOKEN
    with lock:
        return load_token()["token"]

def refresh_loop():
    """Checks daily; refreshes the token when it is 30 days old."""
    while True:
        try:
            with lock:
                data = load_token()
                age_days = (time.time() - data["refreshed_at"]) / 86400
                if age_days >= 30:
                    r = requests.get(
                        "https://graph.instagram.com/refresh_access_token",
                        params={"grant_type": "ig_refresh_token",
                                "access_token": data["token"]},
                        timeout=20)
                    j = r.json()
                    if "access_token" in j:
                        save_token({"token": j["access_token"],
                                    "refreshed_at": time.time()})
                        print("Token refreshed")
                    else:
                        print("Token refresh FAIL:", j)
        except Exception as e:
            print("refresh error:", e)
        time.sleep(86400)

# ---------------- AI reply ----------------
def ask_groq(system, messages):
    body = {"model": GROQ_MODEL, "temperature": 0.4, "max_completion_tokens": 1024,
            "messages": [{"role": "system", "content": system}] + messages}
    if GROQ_MODEL.startswith("openai/gpt-oss"):
        body["reasoning_effort"] = "low"
    r = requests.post("https://api.groq.com/openai/v1/chat/completions",
                      headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
                      json=body, timeout=25)
    r.raise_for_status()
    return r.json()["choices"][0]["message"].get("content") or ""

def ask_gemini(system, messages):
    contents = [{"role": "model" if m["role"] == "assistant" else "user",
                 "parts": [{"text": m["content"]}]} for m in messages]
    r = requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
        headers={"x-goog-api-key": GEMINI_API_KEY},
        json={"systemInstruction": {"parts": [{"text": system}]},
              "contents": contents,
              "generationConfig": {"temperature": 0.4, "maxOutputTokens": 1024}},
        timeout=25)
    r.raise_for_status()
    parts = r.json()["candidates"][0]["content"].get("parts", [])
    return "".join(p.get("text", "") for p in parts if not p.get("thought"))

def ai_reply(sender, text, extra_rules="", limit=900):
    """Returns the AI's answer, or None so that the fixed reply is sent instead.
    sender=None: no memory (used for the public reply under a comment)."""
    if AI_PROVIDER == "off":
        return None
    key = GROQ_API_KEY if AI_PROVIDER == "groq" else GEMINI_API_KEY
    if AI_PROVIDER not in ("groq", "gemini") or not key:
        print("ai_reply: no API key for", AI_PROVIDER)
        return None
    text = text[:1000]
    with lock:
        past = list(history.get(sender, [])) if sender else []
    past.append({"role": "user", "content": text})
    system = BUSINESS_INFO + "\n\n" + AI_RULES
    if extra_rules:
        system += "\n\n" + extra_rules
    try:
        if AI_PROVIDER == "groq":
            answer = ask_groq(system, past)
        else:
            answer = ask_gemini(system, past)
    except Exception as e:
        body = getattr(getattr(e, "response", None), "text", "") or ""
        print("ai_reply FAIL:", AI_PROVIDER, e, body[:300])
        return None
    answer = answer.strip()[:limit]     # an Instagram DM allows up to 1000 characters
    if not answer:
        print("ai_reply: empty answer")
        return None
    if not sender:
        print("ai_reply:", AI_PROVIDER, "ok (comment)")
        return answer
    with lock:
        if len(history) > 1000:
            history.clear()
        h = history.setdefault(sender, deque(maxlen=AI_MEMORY))
        h.append({"role": "user", "content": text})
        h.append({"role": "assistant", "content": answer})
    print("ai_reply:", AI_PROVIDER, "ok")
    return answer

# ---------------- Instagram API calls ----------------
def send_dm(recipient, text):
    """recipient = {"id": IGSID} or {"comment_id": "..."} (private reply)"""
    r = requests.post(
        f"{BASE}/{SEND_PATH}",
        params={"access_token": get_token()},
        json={"recipient": recipient, "message": {"text": text}},
        timeout=20)
    print("send_dm:", r.status_code, r.text)

def reply_to_comment(comment_id, text):
    r = requests.post(
        f"{BASE}/{comment_id}/replies",
        params={"access_token": get_token()},
        data={"message": text}, timeout=20)
    print("reply_comment:", r.status_code, r.text)

def has_keyword(text, kw):
    return re.search(r"\b" + re.escape(kw) + r"\b", text) is not None

# ---------------- Webhook ----------------
@app.get("/webhook")
def verify():
    if (request.args.get("hub.mode") == "subscribe"
            and request.args.get("hub.verify_token") == VERIFY_TOKEN):
        return request.args.get("hub.challenge", ""), 200
    abort(403)

def valid_signature(raw, header):
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(APP_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.split("=", 1)[1])

@app.post("/webhook")
def webhook():
    raw = request.get_data()
    if not valid_signature(raw, request.headers.get("X-Hub-Signature-256")):
        abort(403)
    payload = request.get_json(silent=True) or {}
    threading.Thread(target=handle, args=(payload,), daemon=True).start()
    return "ok", 200

def handle(payload):
    for entry in payload.get("entry", []):
        my_id = entry.get("id")

        # ---- 1) A DM arrived: the AI answers it ----
        for m in entry.get("messaging", []):
            msg = m.get("message", {})
            sender = m.get("sender", {}).get("id")
            if not sender or sender == my_id or msg.get("is_echo"):
                continue
            mid = msg.get("mid")
            if mid in seen:
                continue
            seen.add(mid)
            if msg.get("text"):
                reply = ai_reply(sender, msg["text"]) or DM_AUTO_REPLY
                send_dm({"id": sender}, reply)

        # ---- 2) A comment arrived: keyword -> link by DM ----
        for ch in entry.get("changes", []):
            if ch.get("field") != "comments":
                continue
            v = ch.get("value", {})
            cid = v.get("id")
            raw = (v.get("text") or "").strip()
            text = raw.lower()
            if not cid or not raw or v.get("from", {}).get("id") == my_id or cid in seen:
                continue
            seen.add(cid)
            keyword_found = False
            for kw, dm_text in KEYWORD_REPLIES.items():
                if has_keyword(text, kw):
                    keyword_found = True
                    send_dm({"comment_id": cid}, dm_text)   # private reply
                    if PUBLIC_REPLY:
                        reply_to_comment(cid, PUBLIC_REPLY)
                    break
            if keyword_found:
                continue

            # ---- 3) Any other comment: the AI replies ----
            if COMMENT_AI_DM:
                dm = ai_reply(None, "Comment on our post: " + raw) or DM_AUTO_REPLY
                send_dm({"comment_id": cid}, dm)           # private reply by DM
            if COMMENT_AI_PUBLIC:
                public = ai_reply(None, raw, COMMENT_RULES, limit=300) or COMMENT_FALLBACK_PUBLIC
                reply_to_comment(cid, public)

@app.get("/")
def home():
    return "Bot chal raha hai", 200     # Hinglish for: the bot is running

if ENABLE_REFRESH:
    threading.Thread(target=refresh_loop, daemon=True).start()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)))
