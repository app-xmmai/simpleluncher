#!/usr/bin/env python3
# SimpleLauncher - (c) XMM AI Corporation
import os, sys, json, threading, time, hashlib, zipfile, shutil, secrets, re, subprocess, shlex, mimetypes, traceback
import urllib.request, urllib.parse, urllib.error
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path

VER = "1.6.0"
UA = "SimpleLauncher/" + VER
CF_KEY = r'$2a$10$c1I/lE7bHOI/QTw9KNtjfeURieFt/hZ1pzMiYrdhnRnzdIi9LjqRC'
HOME = Path.home()
def app_dir(env, fallback):
    base = Path(os.environ.get(env, HOME / fallback))
    old = base / "xmm-launcher"          # keep using the old folder so games and accounts carry over
    return old if old.exists() else base / "simplelauncher"
WIN = sys.platform == "win32"
OSN = "windows" if WIN else "linux"
NOWIN = {"creationflags": 0x08000000, "stdin": subprocess.DEVNULL} if WIN else {}   # no console windows on Windows
if WIN:
    DATA = Path(os.environ.get("LOCALAPPDATA") or HOME / "AppData/Local") / "SimpleLauncher"
    CONF = Path(os.environ.get("APPDATA") or HOME / "AppData/Roaming") / "SimpleLauncher"
else:
    DATA = app_dir("XDG_DATA_HOME", ".local/share")
    CONF = app_dir("XDG_CONFIG_HOME", ".config")


def opener(x):
    if WIN: os.startfile(x)
    else: subprocess.Popen(["xdg-open", x])
APP = Path(__file__).resolve().parent
MC = DATA / "mc"
TMP = DATA / "tmp"
TOKEN = secrets.token_urlsafe(24)
JAVA_ALL = "https://launchermeta.mojang.com/v1/products/java-runtime/2ec0cc96c44e5a76b9c8b7c39df7210883d12871/all.json"
KINDS = {"mods": (6, "mods"), "resourcepacks": (12, "resourcepacks"), "shaders": (6552, "shaderpacks"), "datapacks": (6945, "datapacks")}
CLASS_DIR = {6: "mods", 12: "resourcepacks", 6552: "shaderpacks", 6945: "datapacks"}
MIRROR = True
_B = "https://bmclapi2.bangbang93.com"
MIRRORS = [("https://launchermeta.mojang.com", _B), ("https://launcher.mojang.com", _B), ("https://piston-meta.mojang.com", _B),
           ("https://piston-data.mojang.com", _B), ("https://libraries.minecraft.net", _B + "/maven"),
           ("https://resources.download.minecraft.net", _B + "/assets"), ("https://meta.fabricmc.net", _B + "/fabric-meta"),
           ("https://maven.fabricmc.net", _B + "/maven"), ("https://maven.minecraftforge.net", _B + "/maven"),
           ("https://maven.neoforged.net/releases", _B + "/maven")]


def urls(u):
    if MIRROR:
        for a, b in MIRRORS:
            if u.startswith(a): return [b + u[len(a):], u]
    return [u]


LT = {"forge": 1, "fabric": 4, "quilt": 5, "neoforge": 6}


class ApiError(Exception):
    def __init__(s, code, msg, body=""):
        super().__init__(msg); s.code = code; s.msg = msg; s.body = body
    def __str__(s): return s.msg


class Cancelled(Exception):
    pass


# ---------- utils ----------
def jload(p, d):
    try: return json.loads(Path(p).read_text())
    except Exception: return d


def jsave(p, o, private=False):
    p = Path(p); p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if private else 0o644)
    with os.fdopen(fd, "w") as f: json.dump(o, f, indent=1)
    os.replace(tmp, p)


def _http(url, data=None, headers=None, method=None, timeout=30):
    h = {"User-Agent": UA, **(headers or {})}
    if data is not None and not isinstance(data, bytes):
        data = json.dumps(data).encode(); h["Content-Type"] = "application/json"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h, method=method), timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf8", "ignore")
        raise ApiError(e.code, f"HTTP {e.code} from {urllib.parse.urlparse(url).netloc}", body)
    except urllib.error.URLError as e:
        raise ApiError(0, f"Network error: {e.reason}")


def http(url, data=None, headers=None, method=None, timeout=30):
    last = None
    for u in urls(url):
        try: return _http(u, data, headers, method, min(timeout, 10) if u != url else timeout)
        except ApiError as e: last = e
    raise last


def jget(url, **kw): return json.loads(http(url, **kw))


_cache = {}
def cached(key, ttl, fn):
    v = _cache.get(key)
    if v and time.time() - v[0] < ttl: return v[1]
    r = fn(); _cache[key] = (time.time(), r); return r


def sha1_file(p):
    h = hashlib.sha1()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()


# ---------- settings / accounts ----------
def settings():
    return {"ram": 2048, "cf_key": "", **jload(CONF / "settings.json", {})}


def cf(path, params=None, body=None):
    key = settings()["cf_key"] or CF_KEY
    url = "https://api.curseforge.com" + path + ("?" + urllib.parse.urlencode(params) if params else "")
    try:
        return jget(url, data=body, headers={"x-api-key": key, "Accept": "application/json"}, method="POST" if body is not None else "GET")
    except ApiError as e:
        if e.code in (401, 403): raise ApiError(e.code, "CurseForge rejected the API key. Check it in Settings.")
        raise


ELY = "https://authserver.ely.by/auth"
def accounts(): return jload(CONF / "accounts.json", {"active": None, "list": []})
def save_accounts(a): jsave(CONF / "accounts.json", a, private=True)


def ely(path, body):
    try: return jget(ELY + path, data=body, method="POST")
    except ApiError as e:
        try: msg = json.loads(e.body).get("errorMessage")
        except Exception: msg = None
        raise ApiError(0 if e.code == 0 else 400, msg or e.msg)


def ely_login(user, pw):
    ct = secrets.token_hex(16)
    r = ely("/authenticate", {"username": user, "password": pw, "clientToken": ct, "requestUser": True})
    p = r["selectedProfile"]
    a = accounts()
    a["list"] = [x for x in a["list"] if x["id"] != p["id"]] + [{"id": p["id"], "name": p["name"], "access": r["accessToken"], "client": ct}]
    a["active"] = p["id"]; save_accounts(a)


def refresh_active():
    a = accounts()
    acc = next((x for x in a["list"] if x["id"] == a["active"]), None)
    if not acc: raise ApiError(400, "Add an Ely.by account first (Accounts page).")
    try:
        r = ely("/refresh", {"accessToken": acc["access"], "clientToken": acc["client"]})
        acc["access"] = r["accessToken"]; save_accounts(a)
    except ApiError as e:
        if e.code == 0: return acc, True
        raise ApiError(400, "Ely.by session expired. Sign in again on the Accounts page.")
    return acc, False


# ---------- jobs & downloads ----------
JOBS = {}
POOL = ThreadPoolExecutor(4)


class Job:
    def __init__(s, title, inst=None, kind="install"):
        s.id = secrets.token_hex(4); s.title = title; s.inst = inst; s.kind = kind
        s.state = "queued"; s.msg = ""; s.err = ""; s.n = 0; s.N = 0; s.bytes = 0; s.warn = []
        s.cancel = False; s.run = threading.Event(); s.run.set(); s.lock = threading.Lock(); s.fn = None
    def gate(s):
        while not s.run.is_set():
            if s.cancel: raise Cancelled()
            s.run.wait(0.4)
        if s.cancel: raise Cancelled()
    def tick(s, k=1):
        with s.lock: s.n += k
    def view(s):
        st = "paused" if s.state == "running" and not s.run.is_set() else s.state
        return {"id": s.id, "title": s.title, "inst": s.inst, "kind": s.kind, "state": st, "msg": s.msg, "err": s.err,
                "pct": (s.n / s.N if s.N else 0), "mb": round(s.bytes / 1048576, 1), "warn": s.warn}


def start(title, fn, inst=None, kind="install"):
    j = Job(title, inst, kind); j.fn = fn; JOBS[j.id] = j; POOL.submit(run_job, j); return j


def run_job(j):
    j.state = "running"; j.err = ""
    try:
        j.fn(j); j.state = "cancelled" if j.cancel else "done"
    except Cancelled: j.state = "cancelled"
    except Exception as e:
        traceback.print_exc(); j.state = "error"; j.err = str(e) or e.__class__.__name__


def job_action(j, act):
    if act == "pause" and j.state == "running": j.run.clear()
    elif act == "resume": j.run.set()
    elif act == "cancel":
        j.cancel = True; j.run.set()
        if j.state == "queued": j.state = "cancelled"
    elif act == "retry" and j.state in ("error", "cancelled"):
        j.cancel = False; j.run.set(); j.n = j.N = 0; j.warn = []; j.state = "queued"; POOL.submit(run_job, j)
    elif act == "dismiss" and j.state in ("done", "error", "cancelled"): JOBS.pop(j.id, None)


def fetch(url, dest, job=None, sha1=None, size=None, retries=4):
    dest = Path(dest)
    # Existing files are never overwritten: they may be game files the user copied in.
    if dest.is_file() and dest.stat().st_size > 0: return
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    attempt = 0; cand = urls(url)
    while True:
        if job: job.gate()
        have = part.stat().st_size if part.exists() else 0
        h = {"User-Agent": UA}
        if have: h["Range"] = f"bytes={have}-"
        paused = False
        try:
            with urllib.request.urlopen(urllib.request.Request(cand[attempt % len(cand)], headers=h), timeout=20) as r:
                if have and r.status != 206: have = 0
                with open(part, "ab" if have else "wb") as f:
                    while True:
                        if job and (job.cancel or not job.run.is_set()): paused = True; break
                        b = r.read(131072)
                        if not b: break
                        f.write(b)
                        if job: job.bytes += len(b)
            if paused: continue
            break
        except Cancelled: raise
        except urllib.error.HTTPError as e:
            if e.code == 416: break
            if e.code in (403, 404) and attempt + 1 < len(cand): attempt += 1; continue
            attempt += 1
            if attempt > retries or e.code in (403, 404): raise ApiError(e.code, f"Download failed (HTTP {e.code}): {dest.name}")
            time.sleep(min(2 ** attempt, 10))
        except Exception:
            attempt += 1
            if attempt > retries: raise ApiError(0, f"Download failed after {retries} retries: {dest.name}")
            time.sleep(min(2 ** attempt, 10))
    if sha1 and sha1_file(part) != sha1:
        part.unlink(missing_ok=True); raise ApiError(0, f"Checksum mismatch: {dest.name}")
    os.replace(part, dest)


def fetch_many(job, items, workers=12):
    uniq = {}
    for it in items: uniq[str(it[1])] = it
    items = list(uniq.values()); job.N += len(items)
    def one(it):
        job.gate(); fetch(it[0], it[1], job, it[2], it[3]); job.tick()
    ex = ThreadPoolExecutor(workers)
    try:
        for f in [ex.submit(one, i) for i in items]: f.result()
    finally:
        ex.shutdown(wait=False, cancel_futures=True)


# ---------- Minecraft ----------
def version_manifest():
    def get():
        f = DATA / "version_manifest.json"
        try:
            j = jget("https://launchermeta.mojang.com/mc/game/version_manifest_v2.json", timeout=8); jsave(f, j); return j
        except ApiError:
            j = jload(f, None)
            if j: return j
            raise
    return cached("vm", 600, get)


def ensure_json(job, vid):
    vj = MC / "versions" / vid / f"{vid}.json"
    if not vj.exists():
        e = next((v for v in version_manifest()["versions"] if v["id"] == vid), None)
        if not e: raise ApiError(404, f"Unknown Minecraft version {vid}")
        fetch(e["url"], vj, job, e.get("sha1"))


def load_version(vid):
    j = json.loads((MC / "versions" / vid / f"{vid}.json").read_text())
    if "inheritsFrom" in j:
        p = load_version(j["inheritsFrom"])
        seen, libs = set(), []
        for l in j.get("libraries", []) + p.get("libraries", []):
            n = l["name"].split(":"); k = ":".join(n[:2] + n[3:4])
            if k not in seen: seen.add(k); libs.append(l)
        m = {**p, **j}; m["libraries"] = libs; m["_root"] = p.get("_root", j["inheritsFrom"])
        if "arguments" in p or "arguments" in j:
            pa, ja = p.get("arguments", {}), j.get("arguments", {})
            m["arguments"] = {k: pa.get(k, []) + ja.get(k, []) for k in ("game", "jvm")}
        return m
    j["_root"] = vid
    return j


def allowed(rules, feats=None):
    if not rules: return True
    res = False
    for r in rules:
        ok = True
        o = r.get("os")
        if o:
            if o.get("name") not in (None, OSN): ok = False
            if o.get("arch") == "x86": ok = False
        for k, v in r.get("features", {}).items():
            if (feats or {}).get(k, False) != v: ok = False
        if ok: res = r["action"] == "allow"
    return res


def lib_files(libs):
    out = []
    for l in libs:
        if not allowed(l.get("rules")): continue
        d = l.get("downloads")
        if d:
            a = d.get("artifact")
            if a and a.get("path"): out.append((a["path"], a.get("url", ""), a.get("sha1") or None, a.get("size"), False, l))
            cl = l.get("natives", {}).get(OSN)
            if cl:
                a = d.get("classifiers", {}).get(cl.replace("${arch}", "64"))
                if a: out.append((a["path"], a["url"], a.get("sha1"), a.get("size"), True, l))
        else:
            g, a, v, *c = l["name"].split(":")
            path = f"{g.replace('.', '/')}/{a}/{v}/{a}-{v}{'-' + c[0] if c else ''}.jar"
            out.append((path, l.get("url", "https://libraries.minecraft.net/") + path, None, None, False, l))
    return out


def ensure_java(job, comp):
    root = DATA / "runtime" / comp; exe = root / "bin" / ("java.exe" if WIN else "java")
    if (root / ".ok").exists() and exe.exists(): return str(exe)
    job.msg = "Downloading Java runtime"
    try: ent = jget(JAVA_ALL).get("windows-x64" if WIN else "linux", {}).get(comp)
    except ApiError:
        if exe.is_file(): exe.chmod(0o755); return str(exe)
        sj = shutil.which("java")
        if sj: return sj
        raise
    if not ent:
        sj = shutil.which("java")
        if sj: return sj
        raise ApiError(500, f"No Java runtime '{comp}' available for this system. Install a JDK and set its path in instance settings.")
    files = jget(ent[0]["manifest"]["url"])["files"]
    items = [(f["downloads"]["raw"]["url"], root / p, f["downloads"]["raw"]["sha1"], f["downloads"]["raw"]["size"]) for p, f in files.items() if f["type"] == "file"]
    fetch_many(job, items, 16)
    for p, f in files.items():
        t = root / p
        if f["type"] == "file" and f.get("executable"): t.chmod(0o755)
        elif f["type"] == "link" and not t.exists() and not t.is_symlink():
            t.parent.mkdir(parents=True, exist_ok=True)
            try: os.symlink(f["target"], t)
            except OSError: pass
    exe.chmod(0o755); (root / ".ok").touch()
    return str(exe)


def install_files(job, vid):
    ensure_json(job, vid)
    m = load_version(vid); root = m["_root"]
    ensure_json(job, root)
    job.msg = f"Preparing {vid}"
    items = []
    dl = m.get("downloads", {}).get("client")
    if dl: items.append((dl["url"], MC / "versions" / root / f"{root}.jar", dl.get("sha1"), dl.get("size")))
    libs = lib_files(m["libraries"])
    for p, u, s, z, nat, l in libs:
        if u: items.append((u, MC / "libraries" / p, s, z))
    ai = m.get("assetIndex")
    if ai:
        idx = MC / "assets" / "indexes" / f"{ai['id']}.json"
        fetch(ai["url"], idx, job, ai.get("sha1"))
        for o in json.loads(idx.read_text())["objects"].values():
            h = o["hash"]
            items.append((f"https://resources.download.minecraft.net/{h[:2]}/{h}", MC / "assets" / "objects" / h[:2] / h, h, o["size"]))
    job.msg = "Downloading game files"
    fetch_many(job, items, 32)
    nd = MC / "versions" / vid / "natives"
    nats = [x for x in libs if x[4]]
    if nats and not (nd / ".ok").exists():
        for p, u, s, z, nat, l in nats:
            ex = l.get("extract", {}).get("exclude", [])
            with zipfile.ZipFile(MC / "libraries" / p) as zf:
                for n in zf.namelist():
                    if not n.endswith("/") and not any(n.startswith(e) for e in ex) and not (nd / n).exists(): zf.extract(n, nd)
        nd.mkdir(parents=True, exist_ok=True); (nd / ".ok").touch()
    ensure_java(job, m.get("javaVersion", {}).get("component", "jre-legacy"))


def run_installer(job, url, mc):
    jar = DATA / "installers" / url.rsplit("/", 1)[1]
    job.msg = "Downloading loader installer"; fetch(url, jar, job)
    java = ensure_java(job, load_version(mc).get("javaVersion", {}).get("component", "jre-legacy"))
    lp = MC / "launcher_profiles.json"
    if not lp.exists(): MC.mkdir(parents=True, exist_ok=True); lp.write_text('{"profiles":{}}')
    vd = MC / "versions"; before = set(os.listdir(vd))
    p = subprocess.Popen([java, "-jar", str(jar), "--installClient", str(MC)], cwd=str(MC), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **NOWIN)
    tail = []
    for line in p.stdout:
        line = line.strip()
        if line: tail = (tail + [line])[-6:]; job.msg = line[:90]
        if job.cancel: p.kill(); raise Cancelled()
    if p.wait() != 0: raise ApiError(500, "Loader installer failed: " + " | ".join(tail[-3:]))
    return sorted(set(os.listdir(vd)) - before)


def find_loader_version(mc, loader):
    out = []
    for v in os.listdir(MC / "versions"):
        j = jload(MC / "versions" / v / f"{v}.json", {})
        if j.get("inheritsFrom") != mc: continue
        if loader == "neoforge" and v.startswith("neoforge") or loader == "forge" and "forge" in v and "neoforge" not in v: out.append(v)
    return sorted(out)[-1] if out else None


def vkey(v): return [int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", v)]


def install_loader(job, mc, loader, want=None):
    if loader == "vanilla": return mc
    if loader in ("fabric", "quilt"):
        base = {"fabric": "https://meta.fabricmc.net/v2/versions/loader", "quilt": "https://meta.quiltmc.org/v3/versions/loader"}[loader]
        if not want:
            lst = jget(f"{base}/{mc}")
            if not lst: raise ApiError(400, f"{loader.title()} does not support Minecraft {mc}")
            want = next((x for x in lst if x["loader"].get("stable", True)), lst[0])["loader"]["version"]
        prof = jget(f"{base}/{mc}/{want}/profile/json")
        vid = prof["id"]; p = MC / "versions" / vid / f"{vid}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        if not p.is_file() or not p.stat().st_size: p.write_text(json.dumps(prof))
        return vid
    if loader == "forge":
        if not want:
            pr = jget("https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json")["promos"]
            want = pr.get(f"{mc}-recommended") or pr.get(f"{mc}-latest")
            if not want: raise ApiError(400, f"No Forge build for Minecraft {mc}")
        full = f"{mc}-{want}"
        url = f"https://maven.minecraftforge.net/net/minecraftforge/forge/{full}/forge-{full}-installer.jar"
    else:
        if not want:
            pt = mc.split("."); pre = f"{pt[1]}.{pt[2] if len(pt) > 2 else 0}."
            vs = jget("https://maven.neoforged.net/api/maven/versions/releases/net/neoforged/neoforge")["versions"]
            c = sorted([v for v in vs if v.startswith(pre)], key=vkey)
            if not c: raise ApiError(400, f"No NeoForge build for Minecraft {mc}")
            want = ([v for v in c if "beta" not in v and "alpha" not in v] or c)[-1]
        url = f"https://maven.neoforged.net/releases/net/neoforged/neoforge/{want}/neoforge-{want}-installer.jar"
    new = run_installer(job, url, mc)
    vid = next((v for v in new if (MC / "versions" / v / f"{v}.json").exists()), None) or find_loader_version(mc, loader)
    if not vid: raise ApiError(500, "Loader installed but its version profile was not found")
    return vid


def do_install(job, iid):
    d = get_inst(iid)
    install_files(job, d["mc"])
    vid = d.get("version_id") or install_loader(job, d["mc"], d["loader"], d.get("loader_version") or None)
    if vid != d["mc"]:
        patch_inst(iid, version_id=vid)
        install_files(job, vid)
    patch_inst(iid, version_id=vid, installed=True)


# ---------- instances ----------
IL = threading.RLock()
RUNNING = {}
def meta_dir(i): return DATA / "instances" / i
def get_inst(i):
    d = jload(meta_dir(i) / "xmm.json", None)
    if not d: raise ApiError(404, "Instance not found")
    return d


def patch_inst(i, **kw):
    with IL:
        d = get_inst(i); d.update(kw); jsave(meta_dir(i) / "xmm.json", d); return d


def mutate(i, fn):
    with IL:
        d = get_inst(i); fn(d); jsave(meta_dir(i) / "xmm.json", d); return d


def list_inst():
    out = []
    base = DATA / "instances"
    for p in sorted(base.glob("*/xmm.json"), key=lambda p: p.stat().st_mtime) if base.exists() else []:
        d = jload(p, None)
        if d: out.append(d)
    return out


def new_inst(b):
    if not b.get("mc"): raise ApiError(400, "Pick a Minecraft version")
    loader = b.get("loader", "vanilla")
    if loader not in ("vanilla", *LT): raise ApiError(400, "Unknown loader")
    i = secrets.token_hex(4)
    d = {"id": i, "name": (b.get("name") or f"Minecraft {b['mc']}").strip()[:60], "mc": b["mc"], "loader": loader,
         "loader_version": b.get("loader_version") or "", "ram": int(b.get("ram") or settings()["ram"]), "java": b.get("java", ""),
         "jvm": b.get("jvm", ""), "dir": b.get("dir") or str(meta_dir(i) / "minecraft"), "mods": [], "installed": False,
         "version_id": None, "icon": None, "bg": None, "created": time.time()}
    jsave(meta_dir(i) / "xmm.json", d); Path(d["dir"]).mkdir(parents=True, exist_ok=True)
    return d


def view(d):
    p = RUNNING.get(d["id"])
    return {**d, "running": bool(p and p.poll() is None), "lver": loader_ver(d)}


def loader_ver(d):
    v = d.get("version_id") or ""
    try:
        if d["loader"] in ("fabric", "quilt"): return v.split("-")[2]
        if d["loader"] == "forge": return v.split("-forge-")[1]
        if d["loader"] == "neoforge": return v.split("neoforge-")[1]
    except Exception: pass
    return d.get("loader_version", "")


# ---------- games copied in by the user ----------
def found_versions():
    vd = MC / "versions"
    if not vd.is_dir(): return []
    if any(j.state in ("queued", "running") and j.kind == "install" for j in list(JOBS.values())): return []
    used = set()
    for d in list_inst(): used |= {d.get("version_id"), d.get("mc")}
    out = []
    for p in sorted(vd.iterdir(), key=lambda p: p.name, reverse=True):
        v = p.name; j = jload(p / f"{v}.json", None)
        if v in used or not isinstance(j, dict) or not (j.get("mainClass") or j.get("inheritsFrom")): continue
        if not j.get("inheritsFrom") and not (p / f"{v}.jar").is_file(): continue
        sig = " ".join([v, str(j.get("mainClass", ""))] + [str(l.get("name", "")) for l in j.get("libraries", [])]).lower()
        loader = next((x for x in ("neoforge", "quilt", "fabric") if x in sig), None) or ("forge" if "minecraftforge" in sig or "forge" in v.lower() else "vanilla")
        root, seen = v, set()
        while root not in seen:
            seen.add(root); par = jload(vd / root / f"{root}.json", {}).get("inheritsFrom")
            if not par: break
            root = par
        out.append({"id": v, "mc": root, "loader": loader})
    return out


def adopt(vid):
    f = next((x for x in found_versions() if x["id"] == vid), None)
    if not f: raise ApiError(404, "That game was not found in the versions folder")
    d = new_inst({"name": vid, "mc": f["mc"], "loader": f["loader"]})
    kw = {"version_id": vid, "installed": True}
    if any((MC / n).exists() for n in ("saves", "mods", "resourcepacks", "options.txt")):
        try: Path(d["dir"]).rmdir()
        except OSError: pass
        kw["dir"] = str(MC)
    return view(patch_inst(d["id"], **kw))


# ---------- launching ----------
def authlib_path(): return DATA / "authlib-injector.jar"
def has_skins(): return authlib_path().is_file() and authlib_path().stat().st_size > 0


def ensure_authlib(job):
    p = authlib_path()
    if has_skins(): return p
    job.msg = "Downloading Ely.by skin support"
    last = None
    for u in ("https://authlib-injector.yushi.moe/artifact/latest.json",
              _B + "/mirrors/authlib-injector/artifact/latest.json"):
        try:
            fetch(jget(u, timeout=10)["download_url"], p, job, retries=2); return p
        except Cancelled: raise
        except Exception as e: last = e
    raise last


def sub(s, v):
    return re.sub(r"\$\{(\w+)\}", lambda m: str(v.get(m.group(1), m.group(0))), s)


def proc_args(lst, v):
    out = []
    for a in lst:
        if isinstance(a, str): out.append(sub(a, v))
        elif allowed(a.get("rules")):
            val = a["value"]; out += [sub(x, v) for x in ([val] if isinstance(val, str) else val)]
    return out


def do_launch(job, iid, skins=False):
    d = get_inst(iid)
    if not d["installed"]: raise ApiError(400, "Instance is not installed yet")
    if iid in RUNNING and RUNNING[iid].poll() is None: raise ApiError(400, "Already running")
    acc, offline = refresh_active()
    vid = d["version_id"]
    install_files(job, vid)
    m = load_version(vid); root = m["_root"]
    java = d.get("java") or ensure_java(job, m.get("javaVersion", {}).get("component", "jre-legacy"))
    # Skin support is only downloaded when the user said yes.
    authlib = None
    if not offline:
        if has_skins(): authlib = authlib_path()
        elif skins:
            try: authlib = ensure_authlib(job)
            except Cancelled: raise
            except Exception as e: job.warn.append(f"Skin support could not be downloaded, started without it ({e})")
    if offline:
        import uuid
        acc = {**acc, "id": uuid.uuid3(uuid.NAMESPACE_OID, "OfflinePlayer:" + acc["name"]).hex, "access": "0"}
    libs = lib_files(m["libraries"])
    cp = list(dict.fromkeys([str(MC / "libraries" / p) for p, u, s, z, nat, l in libs if not nat] + [str(MC / "versions" / root / f"{root}.jar")]))
    gd = Path(d["dir"]); gd.mkdir(parents=True, exist_ok=True)
    assets = MC / "assets"
    ai = m.get("assetIndex", {}); game_assets = assets
    if ai:
        idx = json.loads((assets / "indexes" / f"{ai['id']}.json").read_text())
        if idx.get("virtual") or idx.get("map_to_resources"):
            game_assets = assets / "virtual" / "legacy" if idx.get("virtual") else gd / "resources"
            for name, o in idx["objects"].items():
                t = game_assets / name
                if not t.exists(): t.parent.mkdir(parents=True, exist_ok=True); shutil.copy(assets / "objects" / o["hash"][:2] / o["hash"], t)
    v = {"auth_player_name": acc["name"], "version_name": vid, "game_directory": str(gd), "assets_root": str(assets),
         "assets_index_name": ai.get("id", ""), "auth_uuid": acc["id"], "auth_access_token": acc["access"], "auth_session": acc["access"],
         "clientid": "", "auth_xuid": "", "user_type": "mojang", "version_type": "SimpleLauncher", "user_properties": "{}", "game_assets": str(game_assets),
         "natives_directory": str(MC / "versions" / vid / "natives"), "launcher_name": "SimpleLauncher", "launcher_version": VER,
         "classpath": os.pathsep.join(cp), "classpath_separator": os.pathsep, "library_directory": str(MC / "libraries")}
    ram = int(d["ram"])
    cmd = [java, f"-Xmx{ram}M", f"-Xms{min(512, ram)}M", ] + ([f"-javaagent:{authlib}=ely.by"] if authlib else []) + shlex.split(d.get("jvm", ""))
    if "arguments" in m:
        cmd += proc_args(m["arguments"].get("jvm", []), v) + [m["mainClass"]] + proc_args(m["arguments"].get("game", []), v)
    else:
        cmd += [f"-Djava.library.path={v['natives_directory']}", "-cp", v["classpath"], m["mainClass"]] + [sub(x, v) for x in m.get("minecraftArguments", "").split()]
    (DATA / "logs").mkdir(parents=True, exist_ok=True)
    log = open(DATA / "logs" / f"{iid}.log", "w")
    log.write(" ".join(cmd).replace(acc["access"], "***") + "\n"); log.flush()
    job.msg = "Game started"
    RUNNING[iid] = subprocess.Popen(cmd, cwd=str(gd), stdout=log, stderr=subprocess.STDOUT, **({"creationflags": 0x08000000, "stdin": subprocess.DEVNULL} if WIN else {"start_new_session": True}))
    patch_inst(iid, last_played=time.time())


# ---------- CurseForge ----------
def pick_file(mod_id, mc, loader, kind):
    p = {"pageSize": 50}
    if mc: p["gameVersion"] = mc
    if kind == "mods" and loader in LT: p["modLoaderType"] = LT[loader]
    fs = cf(f"/v1/mods/{mod_id}/files", p)["data"]
    if not fs: return None
    return max([f for f in fs if f["releaseType"] == 1] or fs, key=lambda f: f["fileDate"])


def cf_install(job, iid, mod_id, kind, seen=None, top=True):
    seen = seen if seen is not None else set()
    if mod_id in seen: return
    seen.add(mod_id); job.gate()
    inst = get_inst(iid)
    f = pick_file(mod_id, inst["mc"], inst["loader"], kind)
    info = cf(f"/v1/mods/{mod_id}")["data"]
    if not f: raise ApiError(404, f"No file of {info['name']} for Minecraft {inst['mc']} / {inst['loader']}")
    cur = next((t for t in inst["mods"] if t["projectId"] == mod_id), None)
    if cur and cur["fileId"] == f["id"] and not top: return
    for dep in f.get("dependencies", []):
        if dep["relationType"] == 3:
            try: cf_install(job, iid, dep["modId"], "mods", seen, False)
            except ApiError as e: job.warn.append(f"Dependency skipped: {e}")
    url = f.get("downloadUrl")
    if not url:
        job.warn.append(f"{info['name']}: the author disabled third-party downloads. Get it from {info['links'].get('websiteUrl', 'CurseForge')}"); return
    folder = Path(inst["dir"]) / KINDS[kind][1]
    job.msg = f"Installing {info['name']}"
    sha = next((h["value"] for h in f.get("hashes", []) if h["algo"] == 1), None)
    dest = folder / f["fileName"]
    mine = bool(cur.get("mine")) if cur and cur["fileName"] == f["fileName"] else dest.exists()
    fetch(url, dest, job, sha, f.get("fileLength"))
    def rec(d):
        if cur and cur["fileName"] != f["fileName"] and not cur.get("mine"): (folder / cur["fileName"]).unlink(missing_ok=True)
        d["mods"] = [t for t in d["mods"] if t["projectId"] != mod_id] + [{"projectId": mod_id, "fileId": f["id"], "fileName": f["fileName"], "name": info["name"], "kind": kind, "mine": mine}]
    mutate(iid, rec)


def cf_remove(iid, pid):
    d = get_inst(iid); t = next((x for x in d["mods"] if x["projectId"] == pid), None)
    if t and not t.get("mine"): (Path(d["dir"]) / KINDS[t["kind"]][1] / t["fileName"]).unlink(missing_ok=True)
    mutate(iid, lambda d: d.update(mods=[x for x in d["mods"] if x["projectId"] != pid]))


def update_mods(job, iid):
    d = get_inst(iid); job.N += len(d["mods"])
    for t in d["mods"]:
        job.gate()
        f = pick_file(t["projectId"], d["mc"], d["loader"], t["kind"])
        if f and f["id"] != t["fileId"]: cf_install(job, iid, t["projectId"], t["kind"], set(), True)
        job.tick()


def safe_extract(z, prefix, dest):
    dest = Path(dest).resolve()
    for n in z.namelist():
        if not n.startswith(prefix) or n.endswith("/"): continue
        t = (dest / n[len(prefix):]).resolve()
        if dest not in t.parents: continue
        t.parent.mkdir(parents=True, exist_ok=True)
        with z.open(n) as s, open(t, "wb") as o: shutil.copyfileobj(s, o)


def import_pack(job, zpath):
    zpath = Path(zpath)
    with zipfile.ZipFile(zpath) as z:
        try: man = json.loads(z.read("manifest.json"))
        except KeyError: raise ApiError(400, "Not a CurseForge modpack (manifest.json missing)")
        mc = man["minecraft"]["version"]; mls = man["minecraft"].get("modLoaders", [])
        ml = next((l for l in mls if l.get("primary")), mls[0] if mls else None)
        loader, lv = ("vanilla", "")
        if ml:
            loader, _, lv = ml["id"].partition("-")
            if loader not in LT: loader, lv = "vanilla", ""
        d = new_inst({"name": man.get("name", "Imported pack"), "mc": mc, "loader": loader, "loader_version": lv})
        job.inst = d["id"]; job.title = f"Importing {d['name']}"
        do_install(job, d["id"])
        files = man.get("files", [])
        ids = [f["fileID"] for f in files]; pids = [f["projectID"] for f in files]
        fdata, mdata = {}, {}
        for i in range(0, len(ids), 400):
            job.gate()
            for x in cf("/v1/mods/files", body={"fileIds": ids[i:i + 400]})["data"]: fdata[x["id"]] = x
            for x in cf("/v1/mods", body={"modIds": pids[i:i + 400]})["data"]: mdata[x["id"]] = x
        items, recs = [], []
        for f in files:
            fi, mi = fdata.get(f["fileID"]), mdata.get(f["projectID"], {})
            if not fi: job.warn.append(f"File {f['fileID']} not found"); continue
            if not fi.get("downloadUrl"):
                job.warn.append(f"{mi.get('name', fi['fileName'])}: third-party downloads disabled. Get it from {mi.get('links', {}).get('websiteUrl', 'CurseForge')}"); continue
            kind = next((k for k, (c, _) in KINDS.items() if c == mi.get("classId")), "mods")
            sha = next((h["value"] for h in fi.get("hashes", []) if h["algo"] == 1), None)
            items.append((fi["downloadUrl"], Path(d["dir"]) / KINDS[kind][1] / fi["fileName"], sha, fi.get("fileLength")))
            recs.append({"projectId": f["projectID"], "fileId": f["fileID"], "fileName": fi["fileName"], "name": mi.get("name", fi["fileName"]), "kind": kind})
        job.msg = "Downloading mods"; fetch_many(job, items, 8)
        job.msg = "Extracting overrides"
        safe_extract(z, man.get("overrides", "overrides") + "/", d["dir"])
        mutate(d["id"], lambda x: x.update(mods=recs))
    zpath.unlink(missing_ok=True)


def export_pack(iid):
    d = get_inst(iid); gd = Path(d["dir"])
    man = {"minecraft": {"version": d["mc"], "modLoaders": ([{"id": f"{d['loader']}-{loader_ver(d)}", "primary": True}] if d["loader"] != "vanilla" else [])},
           "manifestType": "minecraftModpack", "manifestVersion": 1, "name": d["name"], "version": "1.0", "author": "SimpleLauncher",
           "files": [{"projectID": t["projectId"], "fileID": t["fileId"], "required": True} for t in d["mods"]], "overrides": "overrides"}
    tracked = {(KINDS[t["kind"]][1], t["fileName"]) for t in d["mods"]}
    out = (HOME / "Downloads" if (HOME / "Downloads").is_dir() else HOME) / (re.sub(r"[^\w.-]+", "_", d["name"]) + ".zip")
    base, k = out.stem, 2
    while out.exists(): out = out.with_name(f"{base}_{k}.zip"); k += 1
    with zipfile.ZipFile(out, "x", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(man, indent=1))
        for folder in ("config", "mods", "resourcepacks", "shaderpacks", "datapacks", "kubejs", "scripts", "defaultconfigs"):
            for p in (gd / folder).rglob("*"):
                if p.is_file() and not (p.parent == gd / folder and (folder, p.name) in tracked):
                    z.write(p, "overrides/" + str(p.relative_to(gd)))
    return str(out)


def install_cf_pack(job, pid):
    f = pick_file(pid, None, None, "modpacks")
    if not f or not f.get("downloadUrl"): raise ApiError(400, "This modpack cannot be downloaded through the API. Open it on CurseForge instead.")
    dest = TMP / f["fileName"]; fetch(f["downloadUrl"], dest, job, None, f.get("fileLength"))
    import_pack(job, dest)


# ---------- news ----------
NEWS = "https://launchercontent.mojang.com"
def news():
    j = cached("news", 600, lambda: jget(NEWS + "/v2/javaPatchNotes.json", timeout=6))
    return [{"title": e["title"], "type": e.get("type", ""), "version": e.get("version", ""), "date": e.get("date", ""),
             "img": NEWS + e["image"]["url"] if e.get("image") else "", "path": e["contentPath"]} for e in j["entries"][:40]]


def news_body(path):
    if not path.startswith("/v2/") or ".." in path: raise ApiError(400, "Bad path")
    b = jget(NEWS + path).get("body", "")
    b = re.sub(r"<(script|style|iframe|object|embed)[\s\S]*?</\1>", "", b, flags=re.I)
    b = re.sub(r"\son\w+\s*=\s*(\"[^\"]*\"|'[^']*')", "", b, flags=re.I)
    return re.sub(r'(src|href)="/', r'\1="' + NEWS + "/", b)


# ---------- official artwork (loaded from Mojang's launcher feed, cached locally) ----------
ART_LOCK = threading.Lock()
ART_RE = re.compile(r"[a-f0-9]{16}\.(png|jpg|jpeg|webp)")


def art_sources():
    found = {}
    for feed in ("/v2/news.json", "/v2/javaPatchNotes.json"):
        try: entries = jget(NEWS + feed, timeout=8).get("entries", [])
        except Exception: continue
        n = 0
        for e in entries:
            if feed.endswith("news.json") and "java" not in str(e.get("category", "")).lower(): continue
            for k in ("newsPageImage", "playPageImage", "image"):
                u = e[k].get("url") if isinstance(e.get(k), dict) else None
                if not u: continue
                if u.startswith("/"): u = NEWS + u
                if u.startswith(NEWS + "/") and u not in found:
                    found[u] = {"title": e.get("title", ""), "version": e.get("version", "")}; n += 1
            if n >= 12: break
    return found


def art_size(p):
    try:
        from gi.repository import GdkPixbuf
        _, w, h = GdkPixbuf.Pixbuf.get_file_info(str(p)); return w, h
    except Exception: return 0, 0


def art_list():
    folder = DATA / "art"; index = folder / "index.json"
    with ART_LOCK:
        old = [x for x in jload(index, []) if (folder / x["file"]).is_file()]
        if old and time.time() - index.stat().st_mtime < 6 * 3600: return old
        def one(item):
            u, info = item
            ext = Path(urllib.parse.urlparse(u).path).suffix.lower()
            name = hashlib.sha1(u.encode()).hexdigest()[:16] + ext
            if not ART_RE.fullmatch(name): return None
            try: fetch(u, folder / name, retries=1)
            except Exception: return None
            return {"file": name, **info}
        with ThreadPoolExecutor(6) as ex: new = [x for x in ex.map(one, art_sources().items()) if x]
        if not new: return old
        def rank(x):          # wide, large pictures make the best backgrounds
            w, h = art_size(folder / x["file"]); return (bool(h) and w / h >= 1.4, w)
        new.sort(key=rank, reverse=True); jsave(index, new)
        return new


def bundled_art():
    return [{"file": p.name, "bundled": True, "title": "", "version": ""} for p in sorted((APP / "ui" / "art").glob("*.jpg"))]


def custom_bg():
    return next((p for p in sorted(CONF.glob("background.*")) if p.suffix in (".png", ".jpg", ".jpeg", ".webp")), None)


def bg_view():
    p = custom_bg(); return {"custom": f"{p.name}-{int(p.stat().st_mtime)}" if p else None}


def set_bg(src=None):
    if src and src.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"): raise ApiError(400, "Choose a PNG, JPG or WebP picture")
    old = custom_bg()
    if old: old.unlink()
    if src: shutil.copy(src, CONF / ("background" + src.suffix.lower())); src.unlink(missing_ok=True)
    return bg_view()


# ---------- API ----------
def tmp_path(p):
    p = Path(p).resolve()
    if TMP.resolve() not in p.parents: raise ApiError(400, "Bad file")
    return p


def api(m, P, q, b):
    n = len(P)
    if P == ["boot"]:
        return {"version": VER, "instances": [view(d) for d in list_inst()], "accounts": acc_view(), "settings": set_view(),
                "skins": has_skins(), "found": found_versions(), "game_dir": str(MC), "bundled": bundled_art(), **bg_view()}
    if P == ["instances"]:
        if m == "GET": return [view(d) for d in list_inst()]
        d = new_inst(b); start(f"Installing {d['name']}", lambda j: do_install(j, d["id"]), d["id"]); return view(d)
    if P[0] == "instances" and n >= 2:
        iid = P[1]; d = get_inst(iid)
        if n == 2:
            if m == "DELETE":
                p = RUNNING.get(iid)
                if p and p.poll() is None: p.terminate()
                for j in JOBS.values():
                    if j.inst == iid and j.state in ("queued", "running"): job_action(j, "cancel")
                md = meta_dir(iid)
                for k in ("icon", "bg"):
                    if d.get(k): (md / d[k]).unlink(missing_ok=True)
                (md / "xmm.json").unlink(missing_ok=True)
                for q_ in (Path(d["dir"]), md):
                    try: q_.rmdir()          # only succeeds when empty
                    except OSError: pass
                return {"kept": d["dir"] if Path(d["dir"]).exists() else ""}
            def ed(x):
                for k in ("name", "java", "jvm", "dir"):
                    if k in b: x[k] = str(b[k]).strip()
                if "ram" in b: x["ram"] = max(512, int(b["ram"]))
            return view(mutate(iid, ed))
        act = P[2]
        if act == "launch":
            sk = bool(b.get("skins"))
            start(f"Launching {d['name']}", lambda j: do_launch(j, iid, sk), iid, "launch"); return {}
        if act == "kill":
            p = RUNNING.get(iid)
            if p and p.poll() is None: p.terminate()
            return {}
        if act == "update":
            def up(j): do_install(j, iid); update_mods(j, iid)
            start(f"Updating {d['name']}", up, iid); return {}
        if act == "export": return {"path": export_pack(iid)}
        if act == "open": opener(d["dir"]); return {}
        if act in ("icon", "bg"):
            src = tmp_path(b["path"]); name = act + src.suffix.lower()
            shutil.copy(src, meta_dir(iid) / name); src.unlink(missing_ok=True)
            return view(patch_inst(iid, **{act: name}))
        if act == "install":
            kind = b.get("kind", "mods"); pid = int(b["project"])
            start(f"Installing to {d['name']}", lambda j: cf_install(j, iid, pid, kind), iid); return {}
        if act == "remove": cf_remove(iid, int(b["project"])); return {}
    if P == ["art"]: return bundled_art() + art_list()
    if P == ["background"]: return set_bg(None if m == "DELETE" else tmp_path(b["path"]))
    if P == ["found"]:
        return adopt(b["id"]) if m == "POST" else found_versions()
    if P == ["gamefolder"]:
        (MC / "versions").mkdir(parents=True, exist_ok=True); opener(str(MC / "versions")); return {}
    if P == ["import"]:
        z = tmp_path(b["path"]); start("Importing modpack", lambda j: import_pack(j, z)); return {}
    if P == ["cfpack"]:
        pid = int(b["project"]); start("Installing modpack", lambda j: install_cf_pack(j, pid)); return {}
    if P == ["jobs"]:
        return {"jobs": [j.view() for j in JOBS.values()], "running": [i for i, p in RUNNING.items() if p.poll() is None], "skins": has_skins()}
    if P[0] == "jobs" and n == 3:
        j = JOBS.get(P[1])
        if j: job_action(j, P[2])
        return {}
    if P == ["accounts"]:
        ely_login(b["user"].strip(), b["pass"]); return acc_view()
    if P[0] == "accounts" and n == 2:
        a = accounts()
        if m == "DELETE":
            a["list"] = [x for x in a["list"] if x["id"] != P[1]]
            if a["active"] == P[1]: a["active"] = a["list"][0]["id"] if a["list"] else None
        else: a["active"] = P[1]
        save_accounts(a); return acc_view()
    if P == ["settings"]:
        if m == "POST":
            s = settings(); s["ram"] = max(512, int(b.get("ram", 2048))); s["cf_key"] = b.get("cf_key", "").strip(); s["mirror"] = bool(b.get("mirror", True)); set_mirror(s); jsave(CONF / "settings.json", s, True)
        return set_view()
    if P == ["versions"]:
        try:
            vs = version_manifest()["versions"]
            return [v["id"] for v in vs if q.get("snap") == "1" or v["type"] == "release"]
        except ApiError:
            vd = MC / "versions"
            return sorted([v for v in os.listdir(vd) if (vd / v / f"{v}.json").exists() and not jload(vd / v / f"{v}.json", {}).get("inheritsFrom")], key=vkey, reverse=True) if vd.exists() else []
    if P == ["catalog"]:
        try:
            try: imgs = {e["version"]: e["img"] for e in news() if e["img"] and e["version"]}
            except Exception: imgs = {}
            return [{"id": v["id"], "date": v["releaseTime"][:10], "img": imgs.get(v["id"], "")} for v in version_manifest()["versions"] if v["type"] == "release"][:70]
        except ApiError:
            return [{"id": v, "date": "", "img": ""} for v in api("GET", ["versions"], {}, {})]
    if P == ["news"]: return news()
    if P == ["news", "body"]: return {"html": news_body(q.get("path", ""))}
    if P == ["cf", "search"]:
        kind = q.get("kind", "mods"); cls = 4471 if kind == "modpacks" else KINDS[kind][0]
        p = {"gameId": 432, "classId": cls, "pageSize": 20, "index": int(q.get("index", 0)), "sortField": q.get("sort", 2), "sortOrder": "desc"}
        if q.get("q"): p["searchFilter"] = q["q"]
        if q.get("ver"): p["gameVersion"] = q["ver"]
        if q.get("loader") in LT and kind == "mods": p["modLoaderType"] = LT[q["loader"]]
        r = cf("/v1/mods/search", p)
        return {"total": r["pagination"]["totalCount"], "items": [{"id": x["id"], "name": x["name"], "summary": x["summary"], "downloads": x["downloadCount"],
                "logo": (x.get("logo") or {}).get("thumbnailUrl", ""), "author": (x.get("authors") or [{}])[0].get("name", ""), "url": x["links"].get("websiteUrl", "")} for x in r["data"]]}
    if P == ["open_url"]:
        if b["url"].startswith("https://"): opener(b["url"])
        return {}
    raise ApiError(404, "Unknown endpoint")


def set_mirror(s):
    global MIRROR
    MIRROR = bool(s.get("mirror", True))


def acc_view():
    a = accounts(); return {"active": a["active"], "list": [{"id": x["id"], "name": x["name"]} for x in a["list"]]}


def set_view():
    s = settings(); return {"mirror": s.get("mirror", True), "ram": s["ram"], "custom_key": bool(s["cf_key"]), "data": str(DATA)}


# ---------- HTTP server ----------
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(s, *a): pass
    def out(s, code, body, ctype="application/json", cache="no-store"):
        if not isinstance(body, bytes): body = json.dumps(body).encode()
        s.send_response(code); s.send_header("Content-Type", ctype); s.send_header("Content-Length", str(len(body)))
        s.send_header("Cache-Control", cache); s.end_headers(); s.wfile.write(body)
    def handle_any(s, m):
        u = urllib.parse.urlparse(s.path); q = dict(urllib.parse.parse_qsl(u.query))
        if s.headers.get("Host", "").split(":")[0] not in ("127.0.0.1", "localhost"): return s.out(403, {"error": "forbidden"})
        if (s.headers.get("X-Token") or q.get("t")) != TOKEN: return s.out(403, {"error": "forbidden"})
        try:
            if u.path == "/":
                return s.out(200, (APP / "ui" / "index.html").read_text().replace("__TOKEN__", TOKEN).encode(), "text/html; charset=utf-8")
            if u.path == "/icon.png": return s.out(200, (APP / "ui" / "icon.png").read_bytes(), "image/png")
            if u.path.startswith("/art/") or u.path == "/mybg":
                p = custom_bg() if u.path == "/mybg" else DATA / "art" / u.path[5:]
                if not p or (u.path != "/mybg" and not ART_RE.fullmatch(u.path[5:])) or not p.is_file(): return s.out(404, {})
                return s.out(200, p.read_bytes(), mimetypes.guess_type(p.name)[0] or "image/png", "max-age=86400")
            if u.path.startswith("/bundled/"):
                name = u.path[9:]
                if name not in [x["file"] for x in bundled_art()]: return s.out(404, {})
                return s.out(200, (APP / "ui" / "art" / name).read_bytes(), "image/jpeg", "max-age=86400")
            if u.path.startswith("/f/"):
                _, _, iid, what = u.path.split("/")
                d = get_inst(iid); fn = d.get(what)
                if not fn: return s.out(404, {})
                return s.out(200, (meta_dir(iid) / fn).read_bytes(), mimetypes.guess_type(fn)[0] or "image/png")
            ln = int(s.headers.get("Content-Length") or 0)
            if u.path == "/api/upload":
                TMP.mkdir(parents=True, exist_ok=True)
                dest = TMP / (secrets.token_hex(4) + "_" + re.sub(r"[^\w.-]", "_", q.get("name", "file")))
                with open(dest, "wb") as f:
                    left = ln
                    while left > 0:
                        c = s.rfile.read(min(1 << 20, left))
                        if not c: break
                        f.write(c); left -= len(c)
                return s.out(200, {"path": str(dest)})
            body = json.loads(s.rfile.read(ln) or b"{}") if ln else {}
            parts = [p for p in u.path.split("/") if p][1:]
            return s.out(200, api(m, parts, q, body))
        except ApiError as e: return s.out(400 if e.code in (0, 403, 404) or e.code >= 500 else 400, {"error": e.msg})
        except Exception as e:
            traceback.print_exc(); return s.out(500, {"error": f"{e.__class__.__name__}: {e}"})
    def do_GET(s): s.handle_any("GET")
    def do_POST(s): s.handle_any("POST")
    def do_DELETE(s): s.handle_any("DELETE")


def run_win(srv):
    # Windows: show the same HTML interface in an Edge/Chrome app window (Edge ships with Windows 10 and 11).
    url = f"http://127.0.0.1:{srv.server_port}/?t={TOKEN}"
    cands = []
    for b in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if b: cands += [Path(b) / "Microsoft/Edge/Application/msedge.exe", Path(b) / "Google/Chrome/Application/chrome.exe"]
    exe = next((c for c in cands if c.is_file()), None)
    if exe:
        t0 = time.time()
        pr = subprocess.Popen([str(exe), f"--app={url}", f"--user-data-dir={DATA / 'webview'}", "--window-size=1180,700",
                               "--no-first-run", "--no-default-browser-check", "--disable-extensions"],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pr.wait()
        if time.time() - t0 > 5: return      # window was closed by the user
    else:
        import webbrowser; webbrowser.open(url)
    threading.Event().wait()


def main():
    os.environ.setdefault("WEBKIT_DISABLE_DMABUF_RENDERER", "1")
    for p in (DATA, CONF, TMP): p.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(TMP, ignore_errors=True); TMP.mkdir(parents=True, exist_ok=True)
    if WIN: sys.stdout = sys.stderr = open(DATA / "launcher.log", "a", buffering=1, encoding="utf-8")
    set_mirror(settings())
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H); srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    if WIN: return run_win(srv)
    import gi
    gi.require_version("Gtk", "3.0")
    try: gi.require_version("WebKit2", "4.1")
    except ValueError: gi.require_version("WebKit2", "4.0")
    from gi.repository import Gtk, WebKit2, GLib
    GLib.set_prgname("simplelauncher"); GLib.set_application_name("SimpleLauncher")
    w = Gtk.Window(title="SimpleLauncher"); w.set_default_size(1180, 700)
    try: w.set_icon_from_file(str(APP / "ui" / "icon.png"))
    except Exception: pass
    wv = WebKit2.WebView()
    try:
        from gi.repository import Gdk
        bg = Gdk.RGBA(); bg.parse("#0f1214"); wv.set_background_color(bg)
    except Exception: pass
    st = wv.get_settings(); st.set_property("enable-developer-extras", False); st.set_property("enable-smooth-scrolling", True)
    wv.load_uri(f"http://127.0.0.1:{srv.server_port}/?t={TOKEN}")
    w.add(wv); w.connect("destroy", Gtk.main_quit); w.show_all(); Gtk.main()


if __name__ == "__main__":
    main()
