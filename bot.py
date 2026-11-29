# -*- coding: utf-8 -*-
"""
مُفرِّغ — بوت تفريغ خاص عبر تلغرام يعمل داخل GitHub Actions.

مرحلتان:
  python bot.py poll        يقرأ الرسائل الجديدة، ينفّذ أوامر المشرف، ويجهّز قائمة الأصوات.
  python bot.py transcribe  ينزّل كل صوت إلى المجلد المؤقت، يفرّغه، يرسل ملف txt، ثم يحذف كل شيء.

لا يُكتب أي صوت أو نص تفريغ خارج المجلد المؤقت، ولا يُطبع في السجلات أي اسم أو نص.
الحالة المحفوظة (state.json): المشرف، قائمة المسموح لهم، الحد اليومي، وعدّاد اليوم فقط.
"""
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None

TOKEN = os.environ.get("BOT_TOKEN", "").strip()
API = "https://api.telegram.org/bot" + TOKEN
FILE_API = "https://api.telegram.org/file/bot" + TOKEN
TMP = os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()
STATE_PATH = os.environ.get("STATE_PATH") or os.path.join(TMP, "state.json")
JOBS_PATH = os.environ.get("JOBS_PATH") or os.path.join(TMP, "jobs.json")
TZ_NAME = os.environ.get("BOT_TZ", "America/Detroit")
MODEL = os.environ.get("WHISPER_MODEL", "large-v3-turbo")

DEFAULT_LIMIT = 5                      # عدد الأصوات لكل شخص في اليوم
TG_MAX_DOWNLOAD = 20 * 1024 * 1024     # حد تلغرام لتنزيل البوتات
URL_MAX_DOWNLOAD = 1024 * 1024 * 1024  # 1 غيغابايت للروابط المباشرة
MAX_HOURS = 4                          # أقصى مدة للصوت الواحد
AUDIO_EXT = (".mp3", ".m4a", ".ogg", ".oga", ".opus", ".wav", ".aac", ".flac",
             ".wma", ".amr", ".mp4", ".mkv", ".webm", ".mov", ".3gp", ".m4b")

HELP_USER = (
    "أهلًا بك في «مُفرِّغ» 🎙\n\n"
    "أرسل لي أي مقطع صوتي (أو رابطًا مباشرًا للصوت) وسأردّ عليك بملف التفريغ "
    "الكامل الحرفي مع الدقائق.\n\n"
    "• إن كان الملف أكبر من 20 ميغابايت فأرسل رابطًا مباشرًا له بدل الملف.\n"
    "• يصل التفريغ بعد مدة تتناسب مع طول الصوت."
)
HELP_ADMIN = (
    "\n\n— أوامر المشرف —\n"
    "اضف 123456 الاسم  ← السماح لشخص\n"
    "احذف 123456  ← إلغاء السماح\n"
    "القائمة  ← عرض المسموح لهم\n"
    "الحد 5  ← عدد الأصوات لكل شخص في اليوم\n"
    "السجل  ← ما أُرسل اليوم"
)


# ───────────────────────── أدوات عامة ─────────────────────────

def log(msg):
    print(msg, flush=True)


def today():
    if ZoneInfo:
        try:
            return datetime.now(ZoneInfo(TZ_NAME)).strftime("%Y-%m-%d")
        except Exception:
            pass
    return datetime.utcnow().strftime("%Y-%m-%d")


def api(method, params=None, timeout=60):
    """نداء JSON إلى تلغرام. لا يطبع الرابط أبدًا (فيه التوكن)."""
    data = json.dumps(params or {}).encode("utf-8")
    req = urllib.request.Request(API + "/" + method, data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf-8"))
        except Exception:
            return {"ok": False, "description": "HTTP %s" % e.code}
    except Exception as e:
        return {"ok": False, "description": type(e).__name__}


def send(chat_id, text, reply_to=None):
    p = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
    if reply_to:
        p["reply_parameters"] = {"message_id": reply_to,
                                 "allow_sending_without_reply": True}
    return api("sendMessage", p)


def send_document(chat_id, path, filename, caption="", reply_to=None):
    boundary = "----mufarrigh" + uuid.uuid4().hex
    fields = {"chat_id": str(chat_id)}
    if caption:
        fields["caption"] = caption[:1000]
    if reply_to:
        fields["reply_parameters"] = json.dumps(
            {"message_id": reply_to, "allow_sending_without_reply": True})
    body = bytearray()
    for k, v in fields.items():
        body += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                 % (boundary, k, v)).encode("utf-8")
    safe = filename.replace('"', "'")
    body += ("--%s\r\nContent-Disposition: form-data; name=\"document\"; "
             "filename=\"%s\"\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n"
             % (boundary, safe)).encode("utf-8")
    with open(path, "rb") as f:
        body += f.read()
    body += ("\r\n--%s--\r\n" % boundary).encode("utf-8")
    req = urllib.request.Request(
        API + "/sendDocument", data=bytes(body),
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        return {"ok": False, "description": type(e).__name__}


def load_state():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            s = json.load(f)
    except Exception:
        s = {}
    s.setdefault("admin", None)
    s.setdefault("allowed", {})
    s.setdefault("limit", DEFAULT_LIMIT)
    s.setdefault("day", today())
    s.setdefault("counts", {})
    env_admin = os.environ.get("ADMIN_ID", "").strip()
    if env_admin.isdigit():
        s["admin"] = int(env_admin)
    if s["day"] != today():
        s["day"] = today()
        s["counts"] = {}
    return s


def save_state(s):
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, sort_keys=True, indent=1)


def norm(text):
    t = (text or "").strip().lstrip("/")
    for a in "أإآ":
        t = t.replace(a, "ا")
    return t


def to_ascii_digits(s):
    return s.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))


def clean_title(name):
    name = re.sub(r"[\\/:*?\"<>|\r\n\t]+", " ", name or "").strip(" .")
    name = re.sub(r"\s+", " ", name)
    return name[:100] or "تفريغ"


def stem(filename):
    base = os.path.basename(filename or "")
    root, ext = os.path.splitext(base)
    return root if ext.lower() in AUDIO_EXT or len(ext) <= 5 else base


def fmt_time(sec, hours):
    sec = int(sec)
    h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
    return "%d:%02d:%02d" % (h, m, s) if hours else "%02d:%02d" % (m, s)


# ───────────────────────── المرحلة الأولى: القراءة ─────────────────────────

def extract_media(msg):
    """يعيد (file_id, size, title) إن كانت الرسالة صوتًا/فيديو، وإلا None."""
    caption = (msg.get("caption") or "").strip().split("\n")[0]
    if "audio" in msg:
        a = msg["audio"]
        title = a.get("title") or stem(a.get("file_name")) or caption
        return a["file_id"], a.get("file_size", 0), title
    if "voice" in msg:
        v = msg["voice"]
        return v["file_id"], v.get("file_size", 0), caption or "رسالة صوتية"
    if "video" in msg:
        v = msg["video"]
        return v["file_id"], v.get("file_size", 0), stem(v.get("file_name")) or caption or "مقطع"
    if "video_note" in msg:
        v = msg["video_note"]
        return v["file_id"], v.get("file_size", 0), caption or "مقطع"
    if "document" in msg:
        d = msg["document"]
        mime = d.get("mime_type") or ""
        fname = d.get("file_name") or ""
        if mime.startswith(("audio/", "video/")) or fname.lower().endswith(AUDIO_EXT):
            return d["file_id"], d.get("file_size", 0), stem(fname) or caption
    return None


def admin_command(s, chat_id, text):
    """ينفّذ أمر المشرف. يعيد True إن كان النص أمرًا."""
    t = to_ascii_digits(norm(text))
    parts = t.split()
    if not parts:
        return False
    cmd = parts[0]
    raw = text.strip().lstrip("/").split()  # الاسم يؤخذ كما كُتب
    if cmd in ("اضف", "اضافة", "add") and len(parts) >= 2 and parts[1].isdigit():
        name = " ".join(raw[2:]) or "بلا اسم"
        s["allowed"][parts[1]] = name[:40]
        send(chat_id, "✅ أُضيف %s (%s)." % (name, parts[1]))
        send(int(parts[1]), "✅ أُذن لك باستعمال البوت.\n\n" + HELP_USER)
        return True
    if cmd in ("احذف", "حذف", "remove") and len(parts) >= 2 and parts[1].isdigit():
        if s["allowed"].pop(parts[1], None) is not None:
            send(chat_id, "🗑 حُذف %s من القائمة." % parts[1])
        else:
            send(chat_id, "هذا الرقم ليس في القائمة.")
        return True
    if cmd in ("القائمة", "قائمة", "list"):
        if not s["allowed"]:
            send(chat_id, "القائمة فارغة. لا أحد مسموح له غيرك.")
        else:
            lines = ["• %s — %s" % (n, i) for i, n in s["allowed"].items()]
            send(chat_id, "المسموح لهم (%d):\n%s\n\nالحد اليومي لكل شخص: %d"
                 % (len(lines), "\n".join(lines), s["limit"]))
        return True
    if cmd in ("الحد", "حد", "limit"):
        if len(parts) >= 2 and parts[1].isdigit() and int(parts[1]) > 0:
            s["limit"] = int(parts[1])
            send(chat_id, "✅ الحد اليومي لكل شخص الآن: %d" % s["limit"])
        else:
            send(chat_id, "الحد اليومي الحالي: %d\nلتغييره أرسل مثلًا: الحد 5" % s["limit"])
        return True
    if cmd in ("السجل", "سجل", "log"):
        if not s["counts"]:
            send(chat_id, "لم يُرسَل شيء اليوم (%s)." % s["day"])
        else:
            lines = []
            for uid, n in s["counts"].items():
                who = "أنت" if str(s["admin"]) == uid else s["allowed"].get(uid, uid)
                lines.append("• %s: %d" % (who, n))
            send(chat_id, "ما أُرسل اليوم (%s):\n%s" % (s["day"], "\n".join(lines)))
        return True
    return False


def handle_message(s, msg, jobs):
    chat = msg.get("chat") or {}
    user = msg.get("from") or {}
    if chat.get("type") != "private" or not user.get("id"):
        return
    chat_id, uid, mid = chat["id"], user["id"], msg["message_id"]
    text = (msg.get("text") or "").strip()
    cmd = norm(text).split()[0].lower() if norm(text) else ""

    # أول من يرسل /start يصير المشرف (ما لم يُحدَّد ADMIN_ID في الأسرار)
    if s["admin"] is None and cmd.startswith("start"):
        s["admin"] = uid
        send(chat_id, "✅ أنت الآن مشرف البوت.\n\n" + HELP_USER + HELP_ADMIN)
        return

    is_admin = s["admin"] == uid
    allowed = is_admin or str(uid) in s["allowed"]

    if not allowed:
        send(chat_id, "هذا البوت خاص 🔒\nرقمك: %d\nأرسل هذا الرقم للمشرف ليأذن لك." % uid)
        if cmd.startswith("start") and s["admin"]:
            name = ((user.get("first_name") or "") + " " + (user.get("last_name") or "")).strip()
            send(s["admin"], "🔔 %s يطلب الإذن.\nللسماح له أرسل:\nاضف %d %s"
                 % (name or "شخص", uid, name))
        return

    if cmd.startswith("start") or cmd in ("مساعدة", "help"):
        send(chat_id, HELP_USER + (HELP_ADMIN if is_admin else ""))
        return
    if is_admin and text and admin_command(s, chat_id, text):
        return

    job = None
    media = extract_media(msg)
    if media:
        file_id, size, title = media
        if size and size > TG_MAX_DOWNLOAD:
            send(chat_id, "⚠️ الملف أكبر من 20 ميغابايت، وتلغرام لا يسمح للبوتات "
                          "بتنزيله.\nأرسل رابطًا مباشرًا للصوت بدل الملف.", mid)
            return
        job = {"kind": "file", "file_id": file_id, "title": clean_title(title)}
    else:
        m = re.search(r"https?://\S+", text)
        if m:
            url = m.group(0)
            rest = (text[:m.start()] + " " + text[m.end():]).strip()
            job = {"kind": "url", "url": url, "title": clean_title(rest) if rest else ""}

    if not job:
        send(chat_id, "أرسل مقطعًا صوتيًا أو رابطًا مباشرًا للصوت.\n"
                      "للمساعدة أرسل: مساعدة", mid)
        return

    used = s["counts"].get(str(uid), 0)
    if not is_admin and used >= s["limit"]:
        send(chat_id, "⛔ بلغتَ الحد اليومي (%d). حاول غدًا إن شاء الله." % s["limit"], mid)
        return
    s["counts"][str(uid)] = used + 1
    job.update({"chat_id": chat_id, "message_id": mid, "user_id": uid})
    jobs.append(job)
    send(chat_id, "📥 استلمتُه، وسيصلك ملف التفريغ هنا عند الانتهاء.", mid)


def poll():
    s = load_state()
    jobs, offset, total = [], None, 0
    for _ in range(20):
        p = {"timeout": 0, "limit": 100, "allowed_updates": ["message"]}
        if offset is not None:
            p["offset"] = offset
        r = api("getUpdates", p)
        if not r.get("ok"):
            log("getUpdates failed: %s" % r.get("description"))
            break
        ups = r.get("result") or []
        if not ups:
            break
        for u in ups:
            offset = u["update_id"] + 1
            total += 1
            msg = u.get("message")
            if not msg:
                continue
            try:
                handle_message(s, msg, jobs)
            except Exception as e:
                log("message error: %s" % type(e).__name__)
    if offset is not None:
        # تأكيد الاستلام: يحذف تلغرام ما سبق فلا يُعالَج مرتين
        api("getUpdates", {"offset": offset, "timeout": 0, "limit": 1})
    save_state(s)
    with open(JOBS_PATH, "w", encoding="utf-8") as f:
        json.dump(jobs, f, ensure_ascii=False)
    log("updates: %d, audio jobs: %d" % (total, len(jobs)))
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write("has_jobs=%s\n" % ("true" if jobs else "false"))


# ───────────────────────── المرحلة الثانية: التفريغ ─────────────────────────

class UserError(Exception):
    """خطأ يُعرض نصه للمستخدم."""


def download_telegram(file_id, dest_dir):
    r = api("getFile", {"file_id": file_id})
    if not r.get("ok"):
        if "too big" in (r.get("description") or ""):
            raise UserError("الملف أكبر من 20 ميغابايت. أرسل رابطًا مباشرًا للصوت بدل الملف.")
        raise UserError("تعذّر تنزيل الملف من تلغرام. أعد إرساله.")
    fp = r["result"]["file_path"]
    dest = os.path.join(dest_dir, "audio" + (os.path.splitext(fp)[1] or ".bin"))
    req = urllib.request.Request(FILE_API + "/" + urllib.parse.quote(fp))
    with urllib.request.urlopen(req, timeout=120) as resp, open(dest, "wb") as f:
        shutil.copyfileobj(resp, f, 1024 * 1024)
    return dest


def download_url(url, dest_dir):
    """ينزّل رابطًا مباشرًا. يعيد (المسار، عنوان مستنتج من الرابط)."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        resp = urllib.request.urlopen(req, timeout=120)
    except Exception:
        raise UserError("تعذّر فتح الرابط. تأكد أنه رابط مباشر للصوت ويعمل.")
    with resp:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if ctype.startswith("text/") or "html" in ctype:
            raise UserError("هذا الرابط صفحة وليس ملفًا صوتيًا. أرسل رابطًا مباشرًا للصوت "
                            "(ينتهي غالبًا بـ mp3 أو m4a).")
        name = ""
        cd = resp.headers.get("Content-Disposition") or ""
        m = re.search(r"filename\*=(?:UTF-8'')?([^;]+)", cd, re.I) or \
            re.search(r'filename="?([^";]+)"?', cd, re.I)
        if m:
            name = urllib.parse.unquote(m.group(1).strip())
        if not name:
            name = urllib.parse.unquote(
                os.path.basename(urllib.parse.urlparse(resp.geturl()).path))
        ext = os.path.splitext(name)[1].lower()
        dest = os.path.join(dest_dir, "audio" + (ext if ext in AUDIO_EXT else ".bin"))
        size = 0
        with open(dest, "wb") as f:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > URL_MAX_DOWNLOAD:
                    raise UserError("الملف أكبر من 1 غيغابايت.")
                f.write(chunk)
    return dest, stem(name)


def build_text(title, segments, duration):
    """يبني نص التفريغ: فقرة لكل دقيقة تقريبًا، وقبلها توقيتها."""
    hours = duration >= 3600
    blocks, cur, cur_start = [], [], None
    for seg in segments:
        txt = seg.text.strip()
        if not txt:
            continue
        if cur_start is None:
            cur_start = seg.start
        elif seg.start - cur_start >= 60:
            blocks.append((cur_start, " ".join(cur)))
            cur, cur_start = [], seg.start
        cur.append(txt)
    if cur:
        blocks.append((cur_start, " ".join(cur)))
    head = "%s\nالمدة: %s\n%s\n" % (title, fmt_time(duration, hours), "─" * 20)
    body = "\n\n".join("[%s]\n%s" % (fmt_time(st, hours), tx) for st, tx in blocks)
    return head + "\n" + body + "\n", len(blocks)


def transcribe():
    try:
        with open(JOBS_PATH, encoding="utf-8") as f:
            jobs = json.load(f)
    except Exception:
        jobs = []
    if not jobs:
        return
    s = load_state()
    from faster_whisper import WhisperModel
    t0 = time.time()
    model = WhisperModel(MODEL, device="cpu", compute_type="int8",
                         cpu_threads=os.cpu_count() or 2)
    log("model ready in %ds" % (time.time() - t0))

    for n, job in enumerate(jobs, 1):
        chat_id, mid = job["chat_id"], job["message_id"]
        work = tempfile.mkdtemp(prefix="mufarrigh_", dir=TMP)
        ok = False
        try:
            title = job.get("title") or ""
            if job["kind"] == "file":
                path = download_telegram(job["file_id"], work)
            else:
                path, guessed = download_url(job["url"], work)
                title = title or clean_title(guessed)
            title = title or "تفريغ"
            try:
                segments, info = model.transcribe(
                    path, language="ar", beam_size=5, vad_filter=True,
                    condition_on_previous_text=False)
            except Exception:
                raise UserError("تعذّر قراءة الملف. تأكد أنه ملف صوتي سليم.")
            if info.duration > MAX_HOURS * 3600:
                raise UserError("الصوت أطول من %d ساعات. قسّمه وأرسل كل جزء وحده." % MAX_HOURS)
            send(chat_id, "🎧 بدأ التفريغ (مدة الصوت %s)…"
                 % fmt_time(info.duration, info.duration >= 3600), mid)
            t1 = time.time()
            text, nblocks = build_text(title, segments, info.duration)
            log("job %d/%d: audio %ds, took %ds" % (n, len(jobs), info.duration, time.time() - t1))
            if nblocks == 0:
                raise UserError("لم أجد كلامًا في هذا الصوت.")
            out = os.path.join(work, "out.txt")
            with open(out, "w", encoding="utf-8") as f:
                f.write(text)
            r = send_document(chat_id, out, title + ".txt", "📄 " + title, mid)
            if not r.get("ok"):
                raise UserError("اكتمل التفريغ لكن تعذّر إرسال الملف. أعد إرسال الصوت.")
            ok = True
        except UserError as e:
            send(chat_id, "⚠️ " + str(e), mid)
        except Exception as e:
            log("job %d error: %s" % (n, type(e).__name__))
            send(chat_id, "⚠️ حدث خطأ أثناء التفريغ. أعد إرسال الصوت.", mid)
        finally:
            shutil.rmtree(work, ignore_errors=True)  # حذف الصوت والنص من الجهاز المؤقت
        if not ok:
            # لا يُحسب الفاشل من الحد اليومي
            uid = str(job["user_id"])
            if s["counts"].get(uid, 0) > 0 and s["day"] == today():
                s["counts"][uid] -= 1
                if s["counts"][uid] == 0:
                    del s["counts"][uid]
    save_state(s)
    try:
        os.remove(JOBS_PATH)
    except OSError:
        pass


if __name__ == "__main__":
    if not TOKEN:
        sys.exit("BOT_TOKEN غير موجود في الأسرار (Secrets).")
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "poll":
        poll()
    elif mode == "transcribe":
        transcribe()
    else:
        sys.exit("usage: bot.py poll|transcribe")
