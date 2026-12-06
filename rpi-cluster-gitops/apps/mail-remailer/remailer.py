import email, imaplib, os, re, smtplib, ssl, time, uuid
from email import policy
from email.message import EmailMessage
from email.utils import formatdate, getaddresses, parseaddr, parsedate_to_datetime

E = os.environ
OWNER = E["OWNER"].lower()
DOMAIN = E["DOMAIN"].lower()
AUTH_DOMAIN = E.get("AUTH_DOMAIN", OWNER.split("@")[1])
DEFAULT_ALIAS = E.get("DEFAULT_ALIAS", "hello")
LIMIT = int(E.get("MAX_PER_HOUR", "20"))
MAX_AGE = int(E.get("MAX_AGE_SECONDS", "21600"))
FOLDER = E.get("IMAP_FOLDER", "remail")
POLL = int(E.get("POLL_SECONDS", "60"))
ADDR = re.compile(r"^(?:([a-z0-9._-]+)\+)?([a-z0-9._+-]+)=([a-z0-9-]+(?:\.[a-z0-9-]+)+)$")
KEEP = {"subject", "mime-version", "content-type", "content-transfer-encoding",
        "content-disposition", "content-id", "content-language", "in-reply-to", "references"}
sent, seen = [], set()


def target(msg):
    to = getaddresses(msg.get_all("To", []))
    if len(to) != 1 or msg.get_all("Cc") or msg.get_all("Bcc"):
        return None
    local, _, dom = to[0][1].lower().rpartition("@")
    m = ADDR.match(local)
    if dom != DOMAIN or not m or m.group(3) == DOMAIN:
        return None
    return m.group(1) or DEFAULT_ALIAS, f"{m.group(2)}@{m.group(3)}"


def trusted(msg):
    if parseaddr(msg.get("From", ""))[1].lower() != OWNER:
        return False
    ar = (msg.get_all("Authentication-Results") or [""])[0]
    if not ar.lower().startswith("mx.google.com"):
        return False
    if not re.search(r"dkim=pass header\.(?:i=@|d=)" + re.escape(AUTH_DOMAIN) + r"\b", ar):
        return False
    sigs = [s for s in msg.get_all("DKIM-Signature", [])
            if re.search(r"\bd=" + re.escape(AUTH_DOMAIN) + r"\s*;", s)]
    for s in sigs:
        h = re.search(r"\bh=([^;]*)", s)
        if not h or not {"from", "to"} <= set(re.split(r"[\s:]+", h.group(1).lower())):
            return False
    if not sigs:
        return False
    try:
        age = time.time() - parsedate_to_datetime(msg["Date"]).timestamp()
    except Exception:
        return False
    return -300 <= age <= MAX_AGE and msg["Message-ID"] not in seen


def deliver(msg, alias, rcpt):
    for name in set(msg.keys()):
        if name.lower() not in KEEP:
            del msg[name]
    frm = f"{alias}@{DOMAIN}"
    msg["From"], msg["To"] = frm, rcpt
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = f"<{uuid.uuid4()}@{DOMAIN}>"
    smtp_send(msg, frm, rcpt)


def smtp_send(msg, frm, rcpt):
    with smtplib.SMTP(E["SMTP_HOST"], int(E.get("SMTP_PORT", "587")), timeout=30) as s:
        s.starttls(context=ssl.create_default_context())
        s.login(E["SMTP_USER"], E["SMTP_PASSWORD"])
        s.send_message(msg, from_addr=frm, to_addrs=[rcpt])


def notify(subject):
    n = EmailMessage()
    n["From"], n["To"], n["Subject"] = f"remailer@{DOMAIN}", OWNER, subject
    n.set_content(subject)
    smtp_send(n, n["From"], OWNER)


def once():
    m = imaplib.IMAP4_SSL(E.get("IMAP_HOST", "imap.gmail.com"))
    m.login(E["IMAP_USER"], E["IMAP_PASSWORD"])
    m.select(FOLDER)
    for num in m.search(None, "UNSEEN")[1][0].split():
        now = time.time()
        sent[:] = [t for t in sent if now - t < 3600]
        if len(sent) >= LIMIT:
            break
        msg = email.message_from_bytes(m.fetch(num, "(BODY.PEEK[])")[1][0][1], policy=policy.default)
        m.store(num, "+FLAGS", "\\Seen")
        t = target(msg)
        if not t or not trusted(msg):
            print("rejected", msg["Message-ID"], flush=True)
            continue
        seen.add(msg["Message-ID"])
        sent.append(now)
        try:
            deliver(msg, *t)
            print("sent", t[0], flush=True)
        except Exception as e:
            print("send failed", type(e).__name__, flush=True)
            notify("A message to " + t[1] + " was not sent")
    m.logout()


if __name__ == "__main__":
    while True:
        try:
            once()
            open("/tmp/ok", "w").close()
        except Exception as e:
            print("poll failed", type(e).__name__, flush=True)
        time.sleep(POLL)
