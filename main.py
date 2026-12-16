import ipaddress, socket, urllib.parse, html, hmac, time, uuid, threading, smtplib, os, io, json, csv, zipfile, base64, re, hashlib, secrets, datetime as dt
from pathlib import Path
from fastapi import Request, FastAPI, Depends, HTTPException, UploadFile, File, Form, Header, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import create_engine, Column, Integer, String, Text, ForeignKey, DateTime
from sqlalchemy import inspect as sqlinspect, text as sqltext
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from email.message import EmailMessage
from itsdangerous import URLSafeTimedSerializer, BadSignature
import httpx
from PIL import Image, ImageChops

E = os.environ.get
_cf = Path(E("MARKETFORGE_CONFIG", "config.env"))   # keys saved from Admin > API keys (also used by the Docker deployment)
if _cf.exists():
    for _ln in _cf.read_text().splitlines():
        if "=" in _ln and not _ln.startswith("#"): _k, _v = _ln.split("=", 1); os.environ.setdefault(_k.strip(), _v.strip())
HERE = Path(__file__).parent
STORE = Path(E("STORAGE_DIR", "data/files")); STORE.mkdir(parents=True, exist_ok=True)
engine = create_engine(E("DATABASE_URL", "sqlite:///data/app.db"))
Base = declarative_base(); Sess = sessionmaker(engine)
signer = URLSafeTimedSerializer(E("SECRET_KEY", "dev-secret"))
def rules(m="takealot"):
    f = HERE / "rules" / (re.sub(r"\W", "", m) + ".json")
    if not f.exists(): raise HTTPException(404, "Unknown marketplace.")
    return json.loads(f.read_text())
LANGS = {"en": "South African English", "af": "Afrikaans"}
MARKETS = sorted(f.stem for f in (HERE / "rules").glob("*.json"))
now = dt.datetime.utcnow

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True); email = Column(String, unique=True); pw = Column(String)
    credits = Column(Integer, default=int(E("START_CREDITS", 50))); is_admin = Column(Integer, default=0); plan_until = Column(DateTime); team_of = Column(Integer); plan = Column(String, default="starter")
class Product(Base):
    __tablename__ = "products"
    id = Column(Integer, primary_key=True); user_id = Column(Integer, ForeignKey("users.id"))
    sku = Column(String, default=""); name = Column(String); brand = Column(String, default="")
    barcode = Column(String, default=""); details = Column(Text, default="")
    attrs = Column(Text, default="[]"); source_url = Column(String, default=""); source_text = Column(Text, default=""); status = Column(String, default="draft"); created = Column(DateTime, default=now)
class Asset(Base):
    __tablename__ = "assets"
    id = Column(Integer, primary_key=True); product_id = Column(Integer, ForeignKey("products.id"))
    kind = Column(String); recipe = Column(String, default=""); verdict = Column(Text, default=""); path = Column(String); created = Column(DateTime, default=now)
class Version(Base):
    __tablename__ = "versions"
    id = Column(Integer, primary_key=True); product_id = Column(Integer, ForeignKey("products.id"))
    n = Column(Integer); content = Column(Text); author = Column(String); created = Column(DateTime, default=now)
class Usage(Base):
    __tablename__ = "usage"
    id = Column(Integer, primary_key=True); user_id = Column(Integer); op = Column(String)
    provider = Column(String); cost = Column(Integer); created = Column(DateTime, default=now)
class Setting(Base):
    __tablename__ = "settings"
    key = Column(String, primary_key=True); value = Column(Text)
class Plan(Base):
    __tablename__ = "plans"
    name = Column(String, primary_key=True); price_cents = Column(Integer, default=0); monthly_credits = Column(Integer, default=0); max_products = Column(Integer, default=0); seats = Column(Integer, default=1)
class Payment(Base):
    __tablename__ = "payments"
    id = Column(Integer, primary_key=True); user_id = Column(Integer); checkout_id = Column(String, unique=True); kind = Column(String)
    plan = Column(String, default=""); credits = Column(Integer, default=0); amount_cents = Column(Integer); status = Column(String, default="pending"); created = Column(DateTime, default=now)
class Job(Base):
    __tablename__ = "jobs"
    id = Column(Integer, primary_key=True); user_id = Column(Integer); kind = Column(String); status = Column(String, default="running")
    total = Column(Integer, default=0); done = Column(Integer, default=0); error = Column(Text, default=""); payload = Column(Text, default="{}"); created = Column(DateTime, default=now)
Path("data").mkdir(exist_ok=True); Base.metadata.create_all(engine)
def migrate():  # adds columns introduced by newer versions to an existing database
    ins = sqlinspect(engine)
    for t in Base.metadata.sorted_tables:
        have = {c["name"] for c in ins.get_columns(t.name)}
        for c in t.columns:
            if c.name not in have:
                with engine.begin() as cx: cx.execute(sqltext("ALTER TABLE %s ADD COLUMN %s %s" % (t.name, c.name, c.type.compile(engine.dialect))))
migrate()
with Sess() as _s:
    if not _s.query(Plan).count():  # editable defaults, set real prices in the admin panel
        _s.add_all([Plan(name="starter", monthly_credits=50, max_products=20, seats=1), Plan(name="pro", monthly_credits=500, max_products=200, seats=3), Plan(name="business", monthly_credits=2000, max_products=2000, seats=10)]); _s.commit()
def cfg(k, d=""):
    with Sess() as q: r = q.get(Setting, k)
    return r.value if r and r.value else E(k, d)

# ---------- providers (swap by env var) ----------
def b64(path):
    im = Image.open(path).convert("RGB"); im.thumbnail((1600, 1600))
    b = io.BytesIO(); im.save(b, "JPEG", quality=90); return base64.b64encode(b.getvalue()).decode()

class ClaudeLLM:
    def json(self, prompt, paths):
        import anthropic
        parts = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64(p)}} for p in paths[:4]]
        r = anthropic.Anthropic().messages.create(model=cfg("ANTHROPIC_MODEL"), max_tokens=3000,
            messages=[{"role": "user", "content": parts + [{"type": "text", "text": prompt}]}])
        t = re.sub(r"^```(json)?|```$", "", r.content[0].text.strip(), flags=re.M).strip()
        return json.loads(t)

class GeminiImage:
    def image(self, prompt, paths):
        parts = [{"text": prompt}] + [{"inlineData": {"mimeType": "image/jpeg", "data": b64(p)}} for p in paths[:4]]
        r = httpx.post("https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % cfg("GEMINI_IMAGE_MODEL"),
            headers={"x-goog-api-key": E("GEMINI_API_KEY", "")}, timeout=180,
            json={"contents": [{"parts": parts}], "generationConfig": {"responseModalities": ["IMAGE"]}})
        if r.status_code != 200: raise HTTPException(502, "Image provider error: " + r.text[:300])
        for p in r.json().get("candidates", [{}])[0].get("content", {}).get("parts", []):
            if "inlineData" in p: return base64.b64decode(p["inlineData"]["data"])
        raise HTTPException(502, "Image provider returned no image.")

LLM = {"claude": ClaudeLLM}[E("LLM_PROVIDER", "claude")]()
class OpenAIImage:
    def image(self, prompt, paths):
        files = [("image[]", ("p%d.jpg" % i, open(p, "rb"), "image/jpeg")) for i, p in enumerate(paths[:4])]
        r = httpx.post("https://api.openai.com/v1/images/edits", headers={"Authorization": "Bearer " + E("OPENAI_API_KEY", "")},
            data={"model": cfg("OPENAI_IMAGE_MODEL"), "prompt": prompt, "size": "1024x1024"}, files=files, timeout=300)
        if r.status_code != 200: raise HTTPException(502, "Image provider error: " + r.text[:300])
        return base64.b64decode(r.json()["data"][0]["b64_json"])
IMGS = {"gemini": GeminiImage(), "openai": OpenAIImage()}

RECIPES = {
 "main": "Professional e-commerce packshot: the single product, front facing, label toward camera, centred on pure white #FFFFFF, soft studio light, faint natural shadow. No props, no added text.",
 "lifestyle": "Realistic lifestyle photograph of the same product in a natural setting suited to its use. Product is the clear focus. No added text or logos.",
 "angle": "The same product turned 30 to 45 degrees, pure white background, studio lit, no props, no added text.",
 "label": "Sharp close-up of the front label on a white background. Reproduce the label exactly.",
 "back": "The same product from the back or side on white. If a back photo is supplied reproduce it exactly; otherwise show a side view and do NOT invent text, ingredients, barcodes or claims."}

def finish(raw, white):
    im = Image.open(io.BytesIO(raw))
    if "A" in im.getbands(): bg = Image.new("RGB", im.size, "white"); bg.paste(im, mask=im.split()[-1]); im = bg
    else: im = im.convert("RGB")
    if white:
        bbox = ImageChops.difference(im, Image.new("RGB", im.size, (255, 255, 255))).point(lambda v: 255 if v > 12 else 0).getbbox()
        if bbox: im = im.crop(bbox)
    S = 1200; s = (S * (0.9 if white else 1)) / max(im.size)
    im = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.LANCZOS)
    out = Image.new("RGB", (S, S), "white"); out.paste(im, ((S - im.width) // 2, (S - im.height) // 2))
    b = io.BytesIO(); out.save(b, "JPEG", quality=93); return b.getvalue()

# ---------- auth ----------
def hp(pw, salt=None):
    salt = salt or secrets.token_hex(8); return salt + "$" + hashlib.scrypt(pw.encode(), salt=salt.encode(), n=2**14, r=8, p=1).hex()
def db():
    s = Sess()
    try: yield s
    finally: s.close()
def me(s: Session = Depends(db), authorization: str = Header(None), t: str = Query(None)):
    tok = (authorization or "").replace("Bearer ", "") or t
    try: uid = signer.loads(tok, max_age=7 * 86400)
    except (BadSignature, TypeError): raise HTTPException(401, "Please log in.")
    return s.get(User, uid)
def own(u): return u.team_of or u.id          # team members work on the owner's catalogue and credits
def bank(s, u): return s.get(User, own(u))
def charge(s, u, op, provider, cost):
    o = bank(s, u)
    if o.credits < cost: raise HTTPException(402, "Not enough credits.")
    o.credits -= cost; s.add(Usage(user_id=u.id, op=op, provider=provider, cost=cost)); s.commit()
def safe(s, u, cost, fn, *a):
    try: return fn(*a)
    except Exception as e:
        bank(s, u).credits += cost; s.commit()
        if isinstance(e, HTTPException): raise
        raise HTTPException(502, "The AI provider failed (%s). Your credits were not used. Check your API keys and model ids in .env." % type(e).__name__)
def eff_plan(u):  # a purchased plan lasts 30 days, then the account falls back to starter
    return "starter" if u.plan != "starter" and u.plan_until and u.plan_until < now() else u.plan
def room(s, u, n):
    pl = s.get(Plan, eff_plan(bank(s, u)))
    if pl and pl.max_products and s.query(Product).filter_by(user_id=own(u)).count() + n > pl.max_products:
        raise HTTPException(402, "Your plan allows %d products. Ask your admin to upgrade it." % pl.max_products)
def mine(s, u, pid):
    p = s.get(Product, pid)
    if not p or p.user_id != own(u): raise HTTPException(404, "Product not found.")
    return p
def latest(s, pid):
    v = s.query(Version).filter_by(product_id=pid).order_by(Version.n.desc()).first()
    return json.loads(v.content) if v else None

app = FastAPI(title="MarketForge")

@app.post("/api/register")
def register(d: dict, s: Session = Depends(db)):
    em = (d.get("email") or "").strip().lower()
    if "@" not in em or len(d.get("password", "")) < 8: raise HTTPException(400, "Enter a valid email and a password of 8+ characters.")
    if s.query(User).filter_by(email=em).first(): raise HTTPException(409, "That email is already registered.")
    u = User(email=em, pw=hp(d["password"]), is_admin=0 if s.query(User).count() else 1); s.add(u); s.commit()
    return {"token": signer.dumps(u.id)}
@app.post("/api/login")
def login(d: dict, s: Session = Depends(db)):
    u = s.query(User).filter_by(email=(d.get("email") or "").strip().lower()).first()
    if not u or not secrets.compare_digest(u.pw, hp(d.get("password", ""), u.pw.split("$")[0])): raise HTTPException(401, "Wrong email or password.")
    return {"token": signer.dumps(u.id)}
@app.get("/api/me")
def whoami(s: Session = Depends(db), u: User = Depends(me)):
    o = bank(s, u)
    return {"email": u.email, "credits": o.credits, "admin": bool(u.is_admin), "plan": eff_plan(o), "markets": MARKETS, "image_providers": list(IMGS), "languages": LANGS}

# ---------- products ----------
def pdict(s, p):
    a = s.query(Asset).filter_by(product_id=p.id).order_by(Asset.id).all()
    return {"id": p.id, "sku": p.sku, "name": p.name, "brand": p.brand, "barcode": p.barcode, "details": p.details,
            "status": p.status, "attrs": json.loads(p.attrs), "listing": latest(s, p.id),
            "source_url": p.source_url, "has_source": bool(p.source_text),
            "assets": [{"id": x.id, "kind": x.kind, "recipe": x.recipe, "verdict": json.loads(x.verdict) if x.verdict else None} for x in a]}
@app.post("/api/products")
def create(name: str = Form(...), brand: str = Form(""), sku: str = Form(""), barcode: str = Form(""), details: str = Form(""),
           files: list[UploadFile] = File(default=[]), s: Session = Depends(db), u: User = Depends(me)):
    room(s, u, 1)
    p = Product(user_id=own(u), name=name, brand=brand, sku=sku, barcode=barcode, details=details); s.add(p); s.commit()
    for f in files:
        try: Image.open(f.file).verify(); f.file.seek(0)
        except Exception: raise HTTPException(400, f.filename + " is not a valid image (use JPG or PNG).")
        path = STORE / ("o%d_%s.jpg" % (p.id, secrets.token_hex(4)))
        Image.open(f.file).convert("RGB").save(path, "JPEG", quality=95)
        s.add(Asset(product_id=p.id, kind="original", path=str(path)))
    s.commit(); return pdict(s, p)
@app.get("/api/products")
def plist(s: Session = Depends(db), u: User = Depends(me)):
    return [{"id": p.id, "name": p.name, "brand": p.brand, "status": p.status} for p in s.query(Product).filter_by(user_id=own(u)).order_by(Product.id.desc())]
@app.get("/api/products/{pid}")
def get(pid: int, s: Session = Depends(db), u: User = Depends(me)): return pdict(s, mine(s, u, pid))
@app.get("/api/assets/{aid}")
def asset(aid: int, s: Session = Depends(db), u: User = Depends(me)):
    a = s.get(Asset, aid); mine(s, u, a.product_id) if a else None
    if not a: raise HTTPException(404)
    return FileResponse(a.path)

def do_listing(s, u, p, style="professional", market="takealot", language="en"):
    R = rules(market); paths = [a.path for a in s.query(Asset).filter_by(product_id=p.id, kind="original")]
    cost = int(cfg("COST_LISTING", "1")); charge(s, u, "listing", cfg("LLM_PROVIDER", "claude"), cost)
    lim = "; ".join(f"{k.replace('_', ' ')} {R[k]}" for k in ("title_max", "subtitle_max", "description_min", "description_max") if R.get(k))
    prompt = f"""Write a {market} product listing in {LANGS.get(language, LANGS["en"])}, style: {style}.
{R.get("format_hint", "")}
Limits (chars): {lim or 'none known; keep it concise'}. Plain text only. No ALL CAPS words, prices, promotions, delivery info, URLs, emojis. Never use: {', '.join(R.get('banned', []))}.
Use ONLY facts below or legible on the attached photos. NEVER invent specifications, ingredients, certifications or benefits.
Return JSON: title, subtitle, description, bullets[], keywords[], box, category_suggestion,
attributes[] of {{key,value,provenance}} where provenance is "user_supplied", "visible_on_photo", "from_source" (only if stated in SUPPLIER SOURCE; add a "source" field) or "missing" (value empty when missing),
warnings[] (facts the seller must confirm).
PRODUCT: name={p.name}; brand={p.brand}; barcode={p.barcode}; sku={p.sku}; details={p.details}
{("SUPPLIER SOURCE (" + p.source_url + "):\n" + p.source_text[:12000]) if p.source_text else ""}"""
    j = safe(s, u, cost, LLM.json, prompt, paths)
    p.attrs = json.dumps(j.pop("attributes", [])); p.status = "draft"
    s.add(Version(product_id=p.id, n=s.query(Version).filter_by(product_id=p.id).count() + 1, content=json.dumps(j), author="ai")); s.commit()
def do_image(s, u, p, recipe, provider=None):
    if recipe not in RECIPES: raise HTTPException(404, "Unknown image type.")
    prov = provider or cfg("IMAGE_PROVIDER", "gemini")
    if prov not in IMGS: raise HTTPException(400, "Unknown image provider.")
    paths = [a.path for a in s.query(Asset).filter_by(product_id=p.id, kind="original")]
    if not paths: raise HTTPException(400, "Upload at least one product photo first.")
    cost = int(cfg("COST_IMAGE_" + prov.upper(), cfg("COST_IMAGE", "3"))); charge(s, u, "image:" + recipe, prov, cost)
    text = (f"Product: {p.name} by {p.brand}.\n{RECIPES[recipe]}\nSquare 1:1. The attached photos show the REAL product. "
            "Keep its shape, colours, cap, label design and every word on the label identical. Change only camera view and surroundings.")
    path = STORE / ("g%d_%s_%s.jpg" % (p.id, recipe, secrets.token_hex(3)))
    path.write_bytes(finish(safe(s, u, cost, IMGS[prov].image, text, paths), recipe != "lifestyle"))
    a = Asset(product_id=p.id, kind="generated", recipe=recipe, path=str(path)); s.add(a); p.status = "draft"; s.commit()
    if recipe in ("main", "label", "back") and cfg("VERIFY_IMAGES", "1") != "0": do_verify(s, u, p, a)
@app.post("/api/products/{pid}/listing/generate")
def generate(pid: int, style: str = "professional", marketplace: str = "takealot", language: str = "en", s: Session = Depends(db), u: User = Depends(me)):
    p = mine(s, u, pid); do_listing(s, u, p, style, marketplace, language); return pdict(s, p)

@app.put("/api/products/{pid}/listing")
def edit(pid: int, d: dict, s: Session = Depends(db), u: User = Depends(me)):
    p = mine(s, u, pid); n = s.query(Version).filter_by(product_id=pid).count() + 1
    s.add(Version(product_id=pid, n=n, content=json.dumps(d), author="user")); p.status = "draft"; s.commit(); return pdict(s, p)

@app.post("/api/products/{pid}/images/{recipe}")
def make_image(pid: int, recipe: str, provider: str = None, s: Session = Depends(db), u: User = Depends(me)):
    p = mine(s, u, pid); do_image(s, u, p, recipe, provider); return pdict(s, p)

# ---------- validation, approval, export ----------
def gtin_ok(c):
    if not c.isdigit() or len(c) not in (8, 12, 13, 14): return False
    d = [int(x) for x in c[::-1]]
    return (10 - sum(d[i] * (3 if i % 2 else 1) for i in range(1, len(d))) % 10) % 10 == d[0]
def check(s, p, m="takealot"):
    R = rules(m); L = latest(s, p.id) or {}; r = []
    def add(name, ok, msg, hard=True): r.append({"check": name, "ok": ok, "msg": msg, "hard": hard})
    def span(v, lo, hi): return (lo is None or v >= lo) and (hi is None or v <= hi)
    add("Listing written", bool(L), "Generate or write the listing first.")
    t, st, de = L.get("title", ""), L.get("subtitle", ""), L.get("description", "")
    add("Title length", bool(t) and span(len(t), None, R.get("title_max")), f"{len(t)} chars (max {R.get('title_max') or 'unknown'})")
    add("Subtitle length", span(len(st), None, R.get("subtitle_max")), f"{len(st)} chars (max {R.get('subtitle_max') or 'unknown'})")
    add("Description length", bool(de) and span(len(de), R.get("description_min"), R.get("description_max")), f"{len(de)} chars (min {R.get('description_min') or 'unknown'})")
    txt = t + " " + st + " " + de; low = txt.lower()
    bad = [w for w in R.get("banned", []) if re.search(r"(?<!\w)" + re.escape(w) + r"(?!\w)", low)]
    add("No risky or promotional claims", not bad, "Found: " + ", ".join(bad) if bad else "Clean")
    add("No ALL CAPS words", not re.search(r"\b[A-Z]{4,}\b", txt), "Remove words in capitals")
    if R.get("ascii_only"): add("Basic Latin letters only", all(ord(c) < 128 for c in txt), "This marketplace rejects accented or non-Latin characters")
    if R.get("no_contact"): add("No contact details or links", not re.search(r"https?://|www\.|\S+@\S+\.\S+|\+27|\b0\d{9}\b", txt), "Remove phone numbers, emails and web addresses")
    if R.get("no_html"): add("No HTML", not re.search(r"<[a-z/][^>]*>", txt, re.I), "Use plain text")
    for f in R["required"]: add("Has " + f, bool(getattr(p, f)), "Missing " + f)
    if p.barcode:
        add("Barcode check digit", gtin_ok(p.barcode), "Not a valid GTIN. Confirm the barcode is correct.", hard=False)
        if R.get("barcode_max"): add("Barcode length", len(p.barcode) <= R["barcode_max"], f"Max {R['barcode_max']} characters")
    gen = s.query(Asset).filter_by(product_id=p.id, kind="generated").all()
    add("Images", len(gen) >= R.get("min_images", 1), f"{len(gen)} generated image(s)")
    I = R.get("image")
    if I and gen:
        badi = []
        for a in gen:
            try:
                im = Image.open(a.path); w, h = im.size
                if im.format not in I["formats"] or min(w, h) < I["min_px"] or max(w, h) > I["max_px"] or os.path.getsize(a.path) / 1048576 > I["max_mb"]: badi.append(a.id)
                if a.recipe in ("main", "cutout") and I.get("fill_min"):
                    g = ImageChops.difference(im.convert("RGB"), Image.new("RGB", im.size, (255, 255, 255))).point(lambda v: 255 if v > 12 else 0).getbbox()
                    if g and not (I["fill_min"] - 0.03 <= max(g[2] - g[0], g[3] - g[1]) / max(w, h) <= I["fill_max"] + 0.03): badi.append(a.id)
            except Exception: badi.append(a.id)
        add("Image size, format and framing", not badi, "Check image(s): " + ", ".join(map(str, badi)) if badi else "Within limits")
    vs = [json.loads(a.verdict) for a in gen if a.verdict]
    add("Images match the real product", not any(v.get("matches") is False and not v.get("accepted") for v in vs), "Review flagged images, then regenerate or accept them")
    add("Image checks completed", not any(v.get("matches") is None for v in vs), "An image check failed to run; run it again", hard=False)
    miss = [a["key"] for a in json.loads(p.attrs) if a.get("provenance") == "missing"]
    add("Missing facts confirmed", not miss, "Unconfirmed: " + ", ".join(miss) if miss else "None", hard=False)
    if not R["verified"]: add("Rules verified", False, "The %s rules are not verified against official documentation yet." % m, hard=False)
    return {"score": round(100 * sum(x["ok"] for x in r) / len(r)), "ready": all(x["ok"] for x in r if x["hard"]), "checks": r}
@app.get("/api/products/{pid}/validate")
def validate(pid: int, marketplace: str = "takealot", s: Session = Depends(db), u: User = Depends(me)): return check(s, mine(s, u, pid), marketplace)
@app.post("/api/products/{pid}/approve")
def approve(pid: int, marketplace: str = "takealot", s: Session = Depends(db), u: User = Depends(me)):
    p = mine(s, u, pid)
    if not check(s, p, marketplace)["ready"]: raise HTTPException(400, "Fix the failed checks before approving.")
    p.status = "approved"; s.commit(); return pdict(s, p)
def export_zip(s, ps, m):
    R = rules(m); b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        o = io.StringIO(); w = csv.writer(o); w.writerow(R["export_columns"])
        for p in ps:
            row = {"sku": p.sku, "brand": p.brand, "barcode": p.barcode, **(latest(s, p.id) or {})}
            w.writerow([row.get(c, "") for c in R["export_columns"]])
            for a in s.query(Asset).filter_by(product_id=p.id, kind="generated"): z.write(a.path, "images/%s_%s_%d.jpg" % (p.sku or p.id, a.recipe, a.id))
        z.writestr("listing_%s.csv" % m, "\ufeff" + o.getvalue())
    b.seek(0); return StreamingResponse(b, media_type="application/zip", headers={"Content-Disposition": "attachment; filename=export_%s.zip" % m})
@app.get("/api/products/{pid}/export")
def export(pid: int, marketplace: str = "takealot", s: Session = Depends(db), u: User = Depends(me)):
    p = mine(s, u, pid)
    if p.status != "approved": raise HTTPException(400, "Approve the listing before exporting.")
    return export_zip(s, [p], marketplace)
@app.get("/api/export")
def export_all(marketplace: str = "takealot", s: Session = Depends(db), u: User = Depends(me)):
    ps = s.query(Product).filter_by(user_id=own(u), status="approved").all()
    if not ps: raise HTTPException(400, "No approved products to export.")
    return export_zip(s, ps, marketplace)

# ---------- bulk ----------
def norm(x): return re.sub(r"[^a-z0-9]", "", str(x).lower())
def pickf(row, *names):
    for k, v in row.items():
        if norm(k) in names and str(v).strip(): return str(v).strip()
    return ""
def read_sheet(f):
    raw = f.file.read()
    if f.filename.lower().endswith(".csv"): return list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    import openpyxl
    it = openpyxl.load_workbook(io.BytesIO(raw), read_only=True).active.iter_rows(values_only=True)
    h = [str(x or "") for x in next(it)]; return [dict(zip(h, ["" if v is None else str(v) for v in r])) for r in it]
@app.post("/api/bulk")
def bulk(sheet: UploadFile = File(None), images: UploadFile = File(None), style: str = Form("professional"), marketplace: str = Form("takealot"),
         recipes: str = Form("main"), provider: str = Form(None), language: str = Form("en"), s: Session = Depends(db), u: User = Depends(me)):
    rows = read_sheet(sheet) if sheet else []
    items = [(pickf(r, "productname", "name", "title"), r) for r in rows]; items = [(n, r) for n, r in items if n]
    if not items: raise HTTPException(400, "The sheet needs a 'Product Name' column with at least one row.")
    room(s, u, len(items)); ps = []
    for n, r in items:
        p = Product(user_id=own(u), name=n, sku=pickf(r, "sku", "code", "itemcode"), brand=pickf(r, "brand"), barcode=pickf(r, "barcode", "ean", "gtin"),
                    details="; ".join(f"{k}: {v}" for k, v in r.items() if str(v).strip() and norm(k) not in ("price", "cost", "stock", "qty")))
        s.add(p); ps.append(p)
    s.commit()
    if images:
        with zipfile.ZipFile(io.BytesIO(images.file.read())) as z:
            for m in z.namelist():
                base = Path(m).stem.lower()
                if not re.search(r"\.(jpe?g|png|webp)$", m, re.I) or "__MACOSX" in m: continue
                hit = sorted([p for p in ps if p.sku and (base == p.sku.lower() or (base.startswith(p.sku.lower()) and not base[len(p.sku)].isalnum()))], key=lambda p: -len(p.sku))
                if hit:
                    path = STORE / ("o%d_%s.jpg" % (hit[0].id, secrets.token_hex(4)))
                    try: Image.open(io.BytesIO(z.read(m))).convert("RGB").save(path, "JPEG", quality=95)
                    except Exception: continue
                    s.add(Asset(product_id=hit[0].id, kind="original", path=str(path)))
        s.commit()
    j = Job(user_id=u.id, kind="bulk", total=len(ps), payload=json.dumps({"ids": [p.id for p in ps], "style": style, "marketplace": marketplace,
            "recipes": [x for x in recipes.split(",") if x in RECIPES], "provider": provider or None, "language": language})); j.status = "queued"; s.add(j); s.commit()
    return {"job": j.id, "total": j.total}
@app.get("/api/jobs/{jid}")
def job(jid: int, s: Session = Depends(db), u: User = Depends(me)):
    j = s.get(Job, jid)
    if not j or (j.user_id != u.id and not u.is_admin): raise HTTPException(404)
    return {"id": j.id, "status": j.status, "total": j.total, "done": j.done, "error": j.error}

# ---------- research, verification, image tools ----------
def safe_url(u):
    pu = urllib.parse.urlparse(u)
    if pu.scheme not in ("http", "https") or not pu.hostname: raise HTTPException(400, "Enter a full http(s) address.")
    try: infos = socket.getaddrinfo(pu.hostname, None)
    except OSError: raise HTTPException(400, "Could not find that website.")
    for i in infos:
        ip = ipaddress.ip_address(i[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved: raise HTTPException(400, "That address is not allowed.")
def fetch_text(url):
    for _ in range(4):
        safe_url(url); r = httpx.get(url, timeout=20, follow_redirects=False, headers={"User-Agent": "MarketForge/1.0"})
        if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"): url = urllib.parse.urljoin(url, r.headers["location"]); continue
        r.raise_for_status(); t = r.text; break
    else: raise HTTPException(400, "Too many redirects.")
    t = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", t); t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", html.unescape(t)).strip()[:20000]
@app.post("/api/products/{pid}/source")
def add_source(pid: int, url: str = Form(""), file: UploadFile = File(None), s: Session = Depends(db), u: User = Depends(me)):
    p = mine(s, u, pid); parts = []
    if url:
        try: parts.append(fetch_text(url)); p.source_url = url
        except httpx.HTTPError as e: raise HTTPException(400, "Could not read that page (%s)." % type(e).__name__)
    if file:
        from pypdf import PdfReader
        try: parts.append(" ".join((pg.extract_text() or "") for pg in PdfReader(file.file).pages)[:20000])
        except Exception: raise HTTPException(400, "Could not read that PDF.")
    if not any(parts): raise HTTPException(400, "Give a web address or a PDF with readable text.")
    p.source_text = "\n".join(parts)[:30000]; s.commit(); return pdict(s, p)

def do_verify(s, u, p, a):  # compares a generated image with the real photos so changed labels or logos get flagged
    try:
        orig = [x.path for x in s.query(Asset).filter_by(product_id=p.id, kind="original")][:2]
        cost = int(cfg("COST_VERIFY", "1")); charge(s, u, "verify", cfg("LLM_PROVIDER", "claude"), cost)
        j = safe(s, u, cost, LLM.json, 'The first image(s) are the ORIGINAL product photos. The last image is an AI-generated product image. Compare brand name, every word of label text, logos, colours and shape. Return JSON only: {"matches": true or false, "differences": ["..."]}. Only differences that could mislead a buyer count.', orig + [a.path])
        a.verdict = json.dumps({"matches": bool(j.get("matches")), "differences": j.get("differences", [])})
    except Exception as e: a.verdict = json.dumps({"matches": None, "error": str(getattr(e, "detail", e))})
    s.commit()
def asset_of(s, u, aid):
    a = s.get(Asset, aid)
    if not a: raise HTTPException(404)
    return a, mine(s, u, a.product_id)
@app.post("/api/assets/{aid}/verify")
def verify_asset(aid: int, s: Session = Depends(db), u: User = Depends(me)):
    a, p = asset_of(s, u, aid); do_verify(s, u, p, a); return pdict(s, p)
@app.post("/api/assets/{aid}/accept")
def accept_asset(aid: int, s: Session = Depends(db), u: User = Depends(me)):
    a, p = asset_of(s, u, aid); v = json.loads(a.verdict or "{}"); v["accepted"] = True; a.verdict = json.dumps(v); s.commit(); return pdict(s, p)

class PhotoroomBG:
    def cutout(self, data):
        r = httpx.post("https://sdk.photoroom.com/v1/segment", headers={"x-api-key": E("PHOTOROOM_API_KEY", "")}, files={"image_file": ("p.jpg", data, "image/jpeg")}, timeout=120)
        if r.status_code != 200: raise HTTPException(502, "Background removal error: " + r.text[:200])
        return r.content
BGS = {"photoroom": PhotoroomBG()}
@app.post("/api/assets/{aid}/remove-bg")
def remove_bg(aid: int, s: Session = Depends(db), u: User = Depends(me)):
    a, p = asset_of(s, u, aid); prov = cfg("BG_PROVIDER", "photoroom")
    if prov not in BGS: raise HTTPException(400, "Unknown background provider.")
    cost = int(cfg("COST_BG", "1")); charge(s, u, "remove-bg", prov, cost)
    raw = safe(s, u, cost, BGS[prov].cutout, Path(a.path).read_bytes())
    path = STORE / ("c%d_%s.jpg" % (p.id, secrets.token_hex(3))); path.write_bytes(finish(raw, True))
    s.add(Asset(product_id=p.id, kind="generated", recipe="cutout", path=str(path))); p.status = "draft"; s.commit(); return pdict(s, p)
@app.post("/api/assets/{aid}/edit")
def edit_asset(aid: int, d: dict, s: Session = Depends(db), u: User = Depends(me)):
    a, p = asset_of(s, u, aid); im = Image.open(a.path).convert("RGB")
    if d.get("crop"):
        l, t, r, b = [int(x) for x in d["crop"]]; im = im.crop((max(0, l), max(0, t), min(im.width, r), min(im.height, b)))
    if d.get("size"):
        k = max(100, min(5000, int(d["size"]))) / max(im.size); im = im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))), Image.LANCZOS)
    path = STORE / ("e%d_%s.jpg" % (p.id, secrets.token_hex(3))); im.save(path, "JPEG", quality=95)
    s.add(Asset(product_id=p.id, kind="generated", recipe="edited", path=str(path))); p.status = "draft"; s.commit(); return pdict(s, p)

# ---------- team seats ----------
@app.get("/api/team")
def team(s: Session = Depends(db), u: User = Depends(me)):
    o = bank(s, u); pl = s.get(Plan, eff_plan(o))
    return {"owner": o.email, "seats": (pl.seats if pl and pl.seats else 1), "can_manage": u.id == o.id,
            "members": [{"id": x.id, "email": x.email} for x in s.query(User).filter_by(team_of=o.id)]}
@app.post("/api/team/invite")
def invite(d: dict, s: Session = Depends(db), u: User = Depends(me)):
    t = team(s, u); em = (d.get("email") or "").strip().lower()
    if not t["can_manage"]: raise HTTPException(403, "Only the account owner can invite people.")
    if "@" not in em: raise HTTPException(400, "Enter a valid email.")
    if len(t["members"]) + 1 >= t["seats"]: raise HTTPException(402, "Your plan has no free seats. Upgrade it to add people.")
    if s.query(User).filter_by(email=em).first(): raise HTTPException(409, "That email is already registered.")
    m = User(email=em, pw=hp(secrets.token_hex(16)), team_of=u.id, credits=0); s.add(m); s.commit()
    mail(em, "You were invited to MarketForge", "Set your password: %s/?reset=%s (valid for one hour; use Forgot password later if it expires)." % (E("APP_URL", "http://localhost:8000"), URLSafeTimedSerializer(E("SECRET_KEY", "dev-secret"), salt="reset").dumps(m.id)))
    return {"ok": True}
@app.delete("/api/team/{uid}")
def remove_member(uid: int, s: Session = Depends(db), u: User = Depends(me)):
    m = s.get(User, uid)
    if not m or m.team_of != u.id: raise HTTPException(404)
    s.delete(m); s.commit(); return {"ok": True}

# ---------- durable job queue (database-backed workers) ----------
def work(jid):
    s = Sess()
    try:
        j = s.get(Job, jid); c = json.loads(j.payload); u = s.get(User, j.user_id)
        for pid in c["ids"][j.done:]:   # resumes where an interrupted job stopped
            s.refresh(j)
            if j.status == "cancelled": return
            p = s.get(Product, pid)
            try:
                do_listing(s, u, p, c["style"], c["marketplace"], c.get("language", "en"))
                for r in c["recipes"]: do_image(s, u, p, r, c.get("provider"))
            except Exception as e: s.rollback(); j.error = (j.error or "") + "%s: %s\n" % (p.name, getattr(e, "detail", e))
            j.done += 1; s.commit()
        j.status = "done"; s.commit()
    finally: s.close()
def claim():
    with Sess() as q:
        j = q.query(Job).filter_by(status="queued").order_by(Job.id).first()
        if j and q.query(Job).filter_by(id=j.id, status="queued").update({"status": "running"}) == 1: q.commit(); return j.id
def worker_loop():
    while True:
        try:
            jid = claim()
            if jid: work(jid)
            else: time.sleep(2)
        except Exception as e: print("worker error:", e); time.sleep(5)
@app.on_event("startup")
def start_workers():   # run ONE server process; jobs interrupted by a restart go back in the queue
    with Sess() as q: q.query(Job).filter_by(status="running").update({"status": "queued"}); q.commit()
    for _ in range(int(E("WORKERS", "2"))): threading.Thread(target=worker_loop, daemon=True).start()
@app.post("/api/jobs/{jid}/cancel")
def cancel_job(jid: int, s: Session = Depends(db), u: User = Depends(me)):
    j = s.get(Job, jid)
    if not j or (j.user_id != u.id and not u.is_admin): raise HTTPException(404)
    if j.status in ("queued", "running"): j.status = "cancelled"; s.commit()
    return {"ok": True}

# ---------- password reset ----------
def mail(to, subject, body):
    if not E("SMTP_HOST"): print("[mail to %s] %s\n%s" % (to, subject, body)); return
    m = EmailMessage(); m["From"] = E("SMTP_FROM", "no-reply@localhost"); m["To"] = to; m["Subject"] = subject; m.set_content(body)
    with smtplib.SMTP(E("SMTP_HOST"), int(E("SMTP_PORT", 587))) as c:
        c.starttls(); c.login(E("SMTP_USER", ""), E("SMTP_PASS", "")); c.send_message(m)
@app.post("/api/forgot")
def forgot(d: dict, s: Session = Depends(db)):
    u = s.query(User).filter_by(email=(d.get("email") or "").strip().lower()).first()
    if u: mail(u.email, "Reset your MarketForge password", "Open %s/?reset=%s within one hour." % (E("APP_URL", "http://localhost:8000"), URLSafeTimedSerializer(E("SECRET_KEY", "dev-secret"), salt="reset").dumps(u.id)))
    return {"ok": True}
@app.post("/api/reset")
def reset(d: dict, s: Session = Depends(db)):
    try: uid = URLSafeTimedSerializer(E("SECRET_KEY", "dev-secret"), salt="reset").loads(d.get("token", ""), max_age=3600)
    except BadSignature: raise HTTPException(400, "This reset link is invalid or expired.")
    if len(d.get("password", "")) < 8: raise HTTPException(400, "Use a password of 8+ characters.")
    s.get(User, uid).pw = hp(d["password"]); s.commit(); return {"ok": True}

def admin(u: User = Depends(me)):
    if not u.is_admin: raise HTTPException(403, "Admins only.")
    return u

# ---------- billing (Yoco Checkout API) ----------
YOCO = "https://payments.yoco.com/api"
def pack():
    c, p = int(cfg("CREDIT_PACK_CREDITS", "0") or 0), int(cfg("CREDIT_PACK_PRICE_CENTS", "0") or 0)
    return {"credits": c, "price_cents": p} if c and p else None
@app.get("/api/billing")
def billing(s: Session = Depends(db), u: User = Depends(me)):
    return {"enabled": bool(E("YOCO_SECRET_KEY")), "plan": eff_plan(bank(s, u)), "until": str(bank(s, u).plan_until or ""), "pack": pack(),
            "plans": [{"name": x.name, "price_cents": x.price_cents, "monthly_credits": x.monthly_credits, "max_products": x.max_products, "seats": x.seats or 1} for x in s.query(Plan)]}
@app.post("/api/billing/checkout")
def checkout(d: dict, s: Session = Depends(db), u: User = Depends(me)):
    if not E("YOCO_SECRET_KEY"): raise HTTPException(503, "Payments are not set up yet.")
    if d.get("plan"):
        pl = s.get(Plan, d["plan"])
        if not pl or pl.price_cents <= 0: raise HTTPException(400, "That plan is not for sale.")
        kind, plan, credits, amount = "plan", pl.name, 0, pl.price_cents
    elif d.get("pack") and pack(): kind, plan, credits, amount = "credits", "", pack()["credits"], pack()["price_cents"]
    else: raise HTTPException(400, "Choose a plan or credit pack.")
    base = E("APP_URL", "http://localhost:8000")
    r = httpx.post(YOCO + "/checkouts", timeout=30, headers={"Authorization": "Bearer " + E("YOCO_SECRET_KEY"), "Idempotency-Key": str(uuid.uuid4())},
        json={"amount": amount, "currency": "ZAR", "successUrl": base + "/?paid=1", "cancelUrl": base + "/?paid=0", "failureUrl": base + "/?paid=0",
              "metadata": {"userId": str(u.id), "kind": kind}})
    if r.status_code >= 300: raise HTTPException(502, "Yoco refused the checkout: " + r.text[:200])
    j = r.json(); s.add(Payment(user_id=own(u), checkout_id=j["id"], kind=kind, plan=plan, credits=credits, amount_cents=amount)); s.commit()
    return {"url": j["redirectUrl"]}
def yoco_ok(body, h):
    sec = E("YOCO_WEBHOOK_SECRET", "")
    if not sec: return False
    key = base64.b64decode(sec.split("_", 1)[1] if sec.startswith("whsec_") else sec)
    try:
        if abs(time.time() - int(h.get("webhook-timestamp", ""))) > 180: return False  # Yoco recommends a 3 minute window
    except ValueError: return False
    exp = base64.b64encode(hmac.new(key, ("%s.%s." % (h.get("webhook-id", ""), h.get("webhook-timestamp", ""))).encode() + body, hashlib.sha256).digest()).decode()
    return any(hmac.compare_digest(exp, x.split(",", 1)[1]) for x in h.get("webhook-signature", "").split() if "," in x)
@app.post("/api/yoco/webhook")
async def yoco_webhook(request: Request, s: Session = Depends(db)):
    body = await request.body()
    if not yoco_ok(body, request.headers): raise HTTPException(401, "Bad signature.")
    ev = json.loads(body); cid = ((ev.get("payload") or {}).get("metadata") or {}).get("checkoutId")
    pay = s.query(Payment).filter_by(checkout_id=cid).first() if cid else None
    if not pay or pay.status == "paid": return {"ok": True}   # other account payments, or a repeat delivery
    if ev.get("type") == "payment.succeeded":
        u = s.get(User, pay.user_id)
        if pay.kind == "plan":
            pl = s.get(Plan, pay.plan); u.plan = pl.name; u.plan_until = now() + dt.timedelta(days=30); u.credits += pl.monthly_credits
        else: u.credits += pay.credits
        pay.status = "paid"
    elif ev.get("type") == "payment.failed": pay.status = "failed"
    s.commit(); return {"ok": True}
@app.post("/api/admin/yoco/register-webhook")
def yoco_register(s: Session = Depends(db), a: User = Depends(admin)):
    r = httpx.post(YOCO + "/webhooks", timeout=30, headers={"Authorization": "Bearer " + E("YOCO_SECRET_KEY", "")},
                   json={"name": "marketforge", "url": E("APP_URL", "http://localhost:8000") + "/api/yoco/webhook"})
    if r.status_code >= 300: raise HTTPException(502, "Yoco error: " + r.text[:200])
    return {"secret": r.json().get("secret"), "note": "Put this in YOCO_WEBHOOK_SECRET and restart. It is shown only once."}

# ---------- admin ----------
SETTING_KEYS = ["IMAGE_PROVIDER", "LLM_PROVIDER", "ANTHROPIC_MODEL", "GEMINI_IMAGE_MODEL", "OPENAI_IMAGE_MODEL", "COST_LISTING", "COST_IMAGE", "COST_IMAGE_GEMINI", "COST_IMAGE_OPENAI", "BG_PROVIDER", "VERIFY_IMAGES", "COST_VERIFY", "COST_BG", "CREDIT_PACK_CREDITS", "CREDIT_PACK_PRICE_CENTS"]
@app.get("/api/admin")
def admin_view(s: Session = Depends(db), a: User = Depends(admin)):
    return {"users": [{"id": x.id, "email": x.email, "credits": x.credits, "plan": x.plan, "admin": bool(x.is_admin), "products": s.query(Product).filter_by(user_id=x.id).count()} for x in s.query(User)],
            "plans": [{"name": x.name, "price_cents": x.price_cents, "monthly_credits": x.monthly_credits, "max_products": x.max_products, "seats": x.seats or 1} for x in s.query(Plan)],
            "settings": {k: cfg(k) for k in SETTING_KEYS}, "usage": [{"user_id": x.user_id, "op": x.op, "provider": x.provider, "cost": x.cost, "at": str(x.created)} for x in s.query(Usage).order_by(Usage.id.desc()).limit(50)],
            "jobs": [{"id": x.id, "user_id": x.user_id, "status": x.status, "done": x.done, "total": x.total, "error": x.error} for x in s.query(Job).order_by(Job.id.desc()).limit(20)]}
@app.put("/api/admin/settings")
def admin_settings(d: dict, s: Session = Depends(db), a: User = Depends(admin)):
    for k, v in d.items():
        if k in SETTING_KEYS: s.merge(Setting(key=k, value=str(v)))
    s.commit(); return {"ok": True}
@app.put("/api/admin/plans/{name}")
def admin_plan(name: str, d: dict, s: Session = Depends(db), a: User = Depends(admin)):
    s.merge(Plan(name=name, price_cents=int(d.get("price_cents", 0)), monthly_credits=int(d.get("monthly_credits", 0)), max_products=int(d.get("max_products", 0)), seats=int(d.get("seats", 1)))); s.commit(); return {"ok": True}
@app.put("/api/admin/users/{uid}")
def admin_user(uid: int, d: dict, s: Session = Depends(db), a: User = Depends(admin)):
    x = s.get(User, uid)
    if not x: raise HTTPException(404)
    x.credits += int(d.get("add_credits", 0))
    if d.get("plan"):
        pl = s.get(Plan, d["plan"])
        if not pl: raise HTTPException(400, "Unknown plan.")
        x.plan = pl.name; x.credits += pl.monthly_credits if d.get("grant_plan_credits") else 0  # payment provider plugs in here
    if "admin" in d: x.is_admin = int(bool(d["admin"]))
    s.commit(); return {"ok": True}

KEY_NAMES = ["ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY", "PHOTOROOM_API_KEY", "YOCO_SECRET_KEY", "YOCO_WEBHOOK_SECRET", "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASS", "SMTP_FROM", "APP_URL"]
KEYFILE = Path(E("MARKETFORGE_CONFIG", "config.env"))
@app.get("/api/admin/keys")
def admin_keys(a: User = Depends(admin)):   # never returns the secret values, only whether each is set
    return {k: bool(E(k)) for k in KEY_NAMES}
@app.put("/api/admin/keys")
def admin_keys_save(d: dict, a: User = Depends(admin)):
    cur = {}
    if KEYFILE.exists():
        for ln in KEYFILE.read_text().splitlines():
            if "=" in ln and not ln.startswith("#"): k, v = ln.split("=", 1); cur[k.strip()] = v.strip()
    for k, v in d.items():
        v = str(v).strip().replace("\n", "")
        if k in KEY_NAMES and v: cur[k] = v; os.environ[k] = v   # blank = leave unchanged
    KEYFILE.write_text("".join("%s=%s\n" % kv for kv in cur.items())); return {"ok": True}

app.mount("/", StaticFiles(directory=HERE / "static", html=True))
