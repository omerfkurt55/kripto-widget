"""
Mini kripto takip widget'i - izleme listesi + pozisyon kar/zarar ($)
- Ek kutuphane gerekmez (sadece Python + tkinter)
- Her zaman ustte, cercevesiz, surukle-birak ile tasinir (konum hatirlanir)
- Cift tik: kompakt mod (sadece fiyatlar)
- Sag tik: menu (yenile / coin ekle-cikar / degisim suresi / araliklar /
  saydamlik / ustte tut / konumu sabitle / degerleri gizle / kapat)

Fiyatlar: Binance herkese acik API'si (anahtar gerekmez), varsayilan 5 sn.
Degisim %: secilen pencereye gore (4 / 8 / 12 / 24 saat, kayan pencere).
Pozisyonlar: sadece okuma yetkili API anahtarlariyla (sag tik > "API anahtarlari"
ile girilir, .env'ye yazilir). Varsayilan KAPALI; "Yenile" ile elle
veya menuden 10 dk - 24 sa aralikla. Islem gecmisi bir kez cekilir ve
kripto_widget_data.json'a yazilir, sonraki senkronlar sadece yeni islemleri ister.

Dusuk kaynak tuketimi icin:
- Fiyatlar icin tek thread + tek kalici HTTPS baglantisi (keep-alive), type=MINI
- Pozisyon thread'i senkron kapaliyken hic uyanmaz
- Etiketler sadece deger degistiginde yeniden cizilir

API limitleri: tum istekler ortak RateLimit'ten gecer (dakikalik weight butcesi,
saniyede en fazla 10 istek, 429/418'de Retry-After kadar tam durus).
"""
import ctypes
import ctypes.wintypes
import hashlib
import hmac
import http.client
import json
import os
import threading
import time
import tkinter as tk
import urllib.parse
from tkinter import simpledialog

DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(DIR, "kripto_widget.json")
DATA_FILE = os.path.join(DIR, "kripto_widget_data.json")
ENV_FILE = os.path.join(DIR, ".env")
TR_KEY, TR_SECRET = "BINANCE_TR_API_KEY", "BINANCE_TR_SECRET_KEY"
GL_KEY, GL_SECRET = "BINANCE_GLOBAL_API_KEY", "BINANCE_GLOBAL_SECRET_KEY"
ENV_NAMES = (TR_KEY, TR_SECRET, GL_KEY, GL_SECRET)
OLD_ENV_NAMES = {"key": TR_KEY, "secret": TR_SECRET, "key_global": GL_KEY, "secret_global": GL_SECRET}

HOSTS = ["api.binance.com", "data-api.binance.vision"]
PRICE_INTERVALS = [5, 15, 60]  # sn
CHANGE_WINDOWS = ["4h", "8h", "12h", "24h"]  # degisim % penceresi (min 4 sa, max 24 sa)
SYNC_INTERVALS = [(0, "Kapali"), (600, "10 dk"), (1800, "30 dk"), (3600, "60 dk"),
                  (21600, "6 sa"), (43200, "12 sa"), (86400, "24 sa")]
SYNC_COOLDOWN = 120  # "Yenile" ile en sik 2 dk'da bir API'ye gidilir
TR_HISTORY_START = "2026-01-01"  # Binance TR islem gecmisi buradan itibaren taranir
STABLES = {"USDT", "USDC", "FDUSD", "BUSD", "TRY"}
MIN_POSITION_USD = 1.0  # bundan kucuk bakiyeler (toz) pozisyon olarak gosterilmez

BG = "#15171c"
FG = "#e6e6e6"
DIM = "#7d8590"
LINE = "#2a2e36"
GREEN = "#2ebd85"
RED = "#f6465d"

DEFAULTS = {
    "x": None, "y": 40, "interval": 5, "alpha": 0.92, "topmost": True, "compact": False,
    "sync": 0, "window": "24h", "locked": False, "hide": False, "hidden": False,
    "watchlist": ["BTCUSDT", "PAXGUSDT", "ETHUSDT", "USDTTRY"],
}

# ---------------------------------------------------------------- yardimcilar
def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(path, obj):
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f)
        os.replace(tmp, path)
    except OSError:
        pass


def load_env():
    env = {}
    try:
        with open(ENV_FILE, encoding="utf-8") as f:
            for line in f:
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.split("=", 1)
                    k = OLD_ENV_NAMES.get(k.strip(), k.strip())  # eski isimli dosyalar da calissin
                    env[k] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return env


def save_env(values):
    """Anahtarlari .env'ye yazar; dosyadaki baska degiskenler korunur."""
    keep = []
    try:
        with open(ENV_FILE, encoding="utf-8") as f:
            for line in f:
                k = line.split("=", 1)[0].strip()
                if "=" in line and not line.lstrip().startswith("#") and k not in ENV_NAMES \
                        and k not in OLD_ENV_NAMES:
                    keep.append(line.rstrip("\n"))
    except OSError:
        pass
    lines = ["# Kripto widget API anahtarlari (sadece OKUMA izni verin)",
             "# Binance TR (www.binance.tr)",
             f"{TR_KEY}={values.get(TR_KEY, '')}",
             f"{TR_SECRET}={values.get(TR_SECRET, '')}",
             "# Binance Global (www.binance.com)",
             f"{GL_KEY}={values.get(GL_KEY, '')}",
             f"{GL_SECRET}={values.get(GL_SECRET, '')}"] + keep
    tmp = ENV_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, ENV_FILE)


def has_keys(env):
    return bool((env.get(TR_KEY) and env.get(TR_SECRET)) or (env.get(GL_KEY) and env.get(GL_SECRET)))


def base_of(symbol):
    for q in ("USDT", "USDC", "FDUSD", "TRY", "BTC"):
        if symbol.endswith(q) and len(symbol) > len(q):
            return symbol[: -len(q)]
    return symbol


def label_of(symbol):
    return "USDT₺" if symbol == "USDTTRY" else base_of(symbol)


def currency_of(symbol):
    return "₺" if symbol.endswith("TRY") else "₿" if symbol.endswith("BTC") else "$"


def fmt_price(p, cur="$"):
    # 100 ve ustu: kurus/cent yok; 1-100: 2 hane; 1'in alti: 4 hane
    if p >= 100:
        return f"{cur}{p:,.0f}"
    if p >= 1:
        return f"{cur}{p:,.2f}"
    return f"{cur}{p:.4f}"


class LimitError(Exception):
    pass


class RateLimit:
    """Bir borsaya giden tum istekler buradan gecer (fiyat + senkron thread'leri ortak).
    - Dakikalik weight butcesi: Binance'in 6000 limitinin cok altinda kendi tavanimiz
    - Istekler arasi en az MIN_GAP sn (Global: saniyede en fazla 10 istek)
    - X-MBX-USED-WEIGHT-1M %80'i gecerse (ayni IP'deki baska programlar dahil) dakika sonuna kadar dur
    - 429/418 gelince Retry-After kadar HIC istek atilmaz; Binance israr edilirse bani buyutur"""

    def __init__(self, budget, min_gap, limit=6000):
        self.budget, self.min_gap, self.limit = budget, min_gap, limit
        self.lock = threading.Lock()
        self.win_start = self.last = self.blocked_until = 0.0
        self.used = 0

    def acquire(self, weight=1):
        while True:
            with self.lock:  # beklerken kilit tutulmaz, diger thread takilmaz
                now = time.time()
                if now < self.blocked_until:
                    raise LimitError(f"limit, {int(self.blocked_until - now) + 1} sn bekleme")
                if now - self.win_start >= 60:
                    self.win_start, self.used = now, 0
                if self.used + weight > self.budget:
                    wait = self.win_start + 60 - now
                elif now - self.last < self.min_gap:
                    wait = self.min_gap - (now - self.last)
                else:
                    self.used += weight
                    self.last = now
                    return
            if wait > 1 and threading.current_thread() is threading.main_thread():
                raise LimitError("istek butcesi dolu, biraz sonra dene")  # arayuzu dondurma
            time.sleep(wait)

    def note(self, status, resp):
        now = time.time()
        if status in (418, 429):
            try:
                retry = int(resp.getheader("Retry-After") or 0)
            except ValueError:
                retry = 0
            self.blocked_until = max(self.blocked_until, now + max(retry, 60 if status == 429 else 300))
            return
        used = resp.getheader("X-MBX-USED-WEIGHT-1M")
        if used and used.isdigit() and int(used) > self.limit * 0.8:
            self.blocked_until = max(self.blocked_until, now // 60 * 60 + 61)


GL_LIMIT = RateLimit(budget=1200, min_gap=0.1)  # api.binance.com + data-api (ayni IP limiti)
TR_LIMIT = RateLimit(budget=300, min_gap=0.4)   # Binance TR: CloudFront 429 hizli taramada geliyor


def limit_for(host):
    return TR_LIMIT if host.endswith("binance.tr") else GL_LIMIT


def http_get(host, path, headers=None, timeout=15, weight=1):
    lim = limit_for(host)
    lim.acquire(weight)
    c = http.client.HTTPSConnection(host, timeout=timeout)
    try:
        c.request("GET", path, headers=headers or {})
        r = c.getresponse()
        body = r.read()
        lim.note(r.status, r)
        return r.status, body
    finally:
        c.close()


# ---------------------------------------------------------------- fiyatlar
class PriceFetcher:
    """Kalici HTTPS baglantisi; hata olursa sonraki host'a gecer."""

    def __init__(self):
        self.host_i = 0
        self.conn = None

    def fetch(self, symbols, window):
        syms = urllib.parse.quote(json.dumps(symbols, separators=(",", ":")))
        if window == "24h":  # 24 saatlik ticker daha ucuz (1-20 sembol: weight 2)
            query = f"/api/v3/ticker/24hr?type=MINI&symbols={syms}"
            weight = 2 if len(symbols) <= 20 else 40
        else:  # kayan pencere: sembol basina 4, en fazla 200
            query = f"/api/v3/ticker?type=MINI&windowSize={window}&symbols={syms}"
            weight = min(4 * len(symbols), 200)
        last_err = None
        for _ in range(len(HOSTS)):
            try:
                GL_LIMIT.acquire(weight)
                if self.conn is None:
                    self.conn = http.client.HTTPSConnection(HOSTS[self.host_i], timeout=8)
                self.conn.request("GET", query, headers={"User-Agent": "mini-widget"})
                r = self.conn.getresponse()
                body = r.read()
                GL_LIMIT.note(r.status, r)
                if r.status != 200:
                    raise IOError(f"HTTP {r.status}")
                return {d["symbol"]: d for d in json.loads(body)}
            except LimitError:  # limitteyken yedek host'a gecip israr etme
                raise
            except Exception as e:  # baglantiyi kapat, sonraki host'u dene
                last_err = e
                if self.conn is not None:
                    self.conn.close()
                self.conn = None
                self.host_i = (self.host_i + 1) % len(HOSTS)
        raise last_err


def symbol_exists(symbol):
    try:
        st, _ = http_get(HOSTS[0], "/api/v3/exchangeInfo?symbol=" + symbol, timeout=8, weight=20)
        return st == 200
    except LimitError:
        raise
    except Exception:
        return False


# ---------------------------------------------------------------- pozisyonlar
class ApiError(Exception):
    pass


class Account:
    """Okuma anahtarlariyla islem gecmisi + bakiye. Tum istekler sirali ve yavas."""

    TR_HOST = "www.binance.tr"
    GL_HOST = "api.binance.com"

    def __init__(self, env):
        self.tr = (env[TR_KEY], env[TR_SECRET]) if env.get(TR_KEY) and env.get(TR_SECRET) else None
        self.gl = (env[GL_KEY], env[GL_SECRET]) if env.get(GL_KEY) and env.get(GL_SECRET) else None

    def _signed(self, host, path, creds, params):
        params = dict(params, timestamp=int(time.time() * 1000), recvWindow=10000)
        q = urllib.parse.urlencode(params)
        sig = hmac.new(creds[1].encode(), q.encode(), hashlib.sha256).hexdigest()
        st, body = http_get(host, f"{path}?{q}&signature={sig}", {"X-MBX-APIKEY": creds[0]},
                            weight=1 if host == self.TR_HOST else 20)  # account / myTrades: 20
        if st in (418, 429) or not body:
            raise ApiError(f"{host} limit (HTTP {st})")
        data = json.loads(body)
        if host == self.TR_HOST:
            if data.get("code") != 0:
                raise ApiError(f"TR {data.get('code')} {data.get('msg')}")
            data = data["data"]
        elif st != 200:
            raise ApiError(f"GL {st} {data.get('msg')}")
        return data

    # --- anahtar testi (her hesap icin tek istek)
    def check(self):
        out = []
        for name, creds, host, path, params in (
                ("Binance TR", self.tr, self.TR_HOST, "/open/v1/account/spot", {}),
                ("Binance Global", self.gl, self.GL_HOST, "/api/v3/account", {"omitZeroBalances": "true"})):
            if creds:
                try:
                    self._signed(host, path, creds, params)
                    out.append((name, True, "baglandi"))
                except Exception as e:
                    out.append((name, False, str(e)[:60]))
        return out

    # --- bakiye
    def balances(self):
        bal = {}
        if self.tr:
            for a in self._signed(self.TR_HOST, "/open/v1/account/spot", self.tr, {})["accountAssets"]:
                v = float(a["free"]) + float(a["locked"])
                if v:
                    bal[a["asset"]] = bal.get(a["asset"], 0) + v
        if self.gl:
            acc = self._signed(self.GL_HOST, "/api/v3/account", self.gl, {"omitZeroBalances": "true"})
            for b in acc["balances"]:
                v = float(b["free"]) + float(b["locked"])
                if v:
                    bal[b["asset"]] = bal.get(b["asset"], 0) + v
        return bal

    # --- hangi pariteler var (coin basina bir kez, sonra data dosyasinda saklanir)
    def discover_pairs(self, coin, tr_symbols):
        pairs = []
        if self.gl:
            for q in ("USDT", "USDC", "FDUSD", "TRY"):
                if symbol_exists(coin + q):
                    pairs.append(["GL", coin + q, q])
        if self.tr:
            for q in ("TRY", "USDT"):
                if f"{coin}_{q}" in tr_symbols:
                    pairs.append(["TR", f"{coin}_{q}", q])
        return pairs

    def tr_symbols(self):
        st, body = http_get(self.TR_HOST, "/open/v1/common/symbols")
        data = json.loads(body) if st == 200 and body else {}
        if "data" not in data:
            raise ApiError("TR sembol listesi alinamadi")
        return {s["symbol"] for s in data["data"]["list"]}

    # --- yeni islemler
    def new_trades_gl(self, symbol, from_id):
        out = []
        while True:
            lst = self._signed(self.GL_HOST, "/api/v3/myTrades", self.gl,
                               {"symbol": symbol, "fromId": from_id, "limit": 1000})
            out += lst
            if len(lst) < 1000:
                return out
            from_id = lst[-1]["id"] + 1

    def new_trades_tr(self, symbol, start_ms):
        # Binance TR tek sorguda en fazla 3 ay veriyor; 89 gunluk pencerelerle ilerle
        out, now, w = [], int(time.time() * 1000), 89 * 86400000
        s = start_ms
        while s < now:
            e = min(s + w, now)
            lst = self._signed(self.TR_HOST, "/open/v1/orders/trades", self.tr,
                               {"symbol": symbol, "startTime": s, "endTime": e, "limit": 1000})["list"]
            out += lst
            if len(lst) == 1000:  # pencere doluysa son islemden devam
                s = max(int(x["time"]) for x in lst) + 1
            else:
                s = e + 1
        return out


def usdttry_at(ts_ms, cache):
    """Islem saatindeki USDTTRY (saatlik kapanis). Ayni saat icin tekrar istek atmaz."""
    hour = ts_ms // 3600000 * 3600000
    key = str(hour)
    if key not in cache:
        st, body = http_get(HOSTS[0], f"/api/v3/klines?symbol=USDTTRY&interval=1h&startTime={hour}&limit=1",
                            weight=2)
        k = json.loads(body) if st == 200 else []
        if not k:
            raise ApiError("USDTTRY kuru alinamadi")
        cache[key] = float(k[0][4])
    return cache[key]


def usd_price(coin):
    for q in ("USDT", "USDC", "FDUSD"):
        st, body = http_get(HOSTS[0], f"/api/v3/ticker/price?symbol={coin}{q}", weight=2)
        if st == 200:
            return float(json.loads(body)["price"])
    return 0.0


def average_cost(trades):
    """Agirlikli ortalama maliyet ($). Satislar ortalamayi degistirmez, miktari dusurur."""
    qty = cost = 0.0
    for t in sorted(trades, key=lambda t: t["t"]):
        if t["buy"]:
            net = t["qty"] - (t["fee"] if t["fee_asset"] == t["coin"] else 0)
            c = t["quote_qty"] + (t["fee"] if t["fee_asset"] == t["quote"] else 0)
            qty += net
            cost += c * t["usd"]
        else:
            out = min(t["qty"] + (t["fee"] if t["fee_asset"] == t["coin"] else 0), qty)
            if qty > 0:
                cost -= cost / qty * out
            qty -= out
    return (cost / qty) if qty > 1e-12 else 0.0


def sync_positions(coins, data):
    """data (kripto_widget_data.json icerigi) yerinde guncellenir."""
    acc = Account(load_env())
    if not acc.tr and not acc.gl:
        raise ApiError("anahtar yok (sag tik)")
    for k in ("pairs", "trades", "cursor", "fx"):
        data.setdefault(k, {})
    tr_syms = None
    tr_start = int(time.mktime(time.strptime(TR_HISTORY_START, "%Y-%m-%d")) * 1000)

    for coin in coins:
        if coin not in data["pairs"]:
            if acc.tr and tr_syms is None:
                tr_syms = acc.tr_symbols()
            data["pairs"][coin] = acc.discover_pairs(coin, tr_syms or set())
        trades = data["trades"].setdefault(coin, [])
        for venue, sym, quote in data["pairs"][coin]:
            cur = data["cursor"].get(sym)
            if venue == "GL" and acc.gl:
                for x in acc.new_trades_gl(sym, 0 if cur is None else cur + 1):
                    trades.append({"t": x["time"], "buy": x["isBuyer"], "qty": float(x["qty"]),
                                   "quote_qty": float(x["quoteQty"]), "fee": float(x["commission"]),
                                   "fee_asset": x["commissionAsset"], "coin": coin, "quote": quote,
                                   "usd": None if quote == "TRY" else 1.0})
                    data["cursor"][sym] = max(data["cursor"].get(sym, -1), x["id"])
            elif venue == "TR" and acc.tr:
                for x in acc.new_trades_tr(sym, tr_start if cur is None else cur + 1):
                    t = int(x["time"])
                    trades.append({"t": t, "buy": bool(int(x["isBuyer"])), "qty": float(x["qty"]),
                                   "quote_qty": float(x["quoteQty"]), "fee": float(x["commission"]),
                                   "fee_asset": x["commissionAsset"], "coin": coin, "quote": quote,
                                   "usd": None if quote == "TRY" else 1.0})
                    data["cursor"][sym] = max(data["cursor"].get(sym, 0), t)
        # TRY ile yapilan islemleri islem saatindeki kurdan $'a cevir
        for tr in trades:
            if tr["usd"] is None:
                tr["usd"] = 1 / usdttry_at(tr["t"], data["fx"])

    bal = acc.balances()
    pos = {}
    for coin in coins:
        qty = bal.get(coin, 0.0)
        if qty > 0 and qty * usd_price(coin) >= MIN_POSITION_USD:  # toz bakiyeleri gosterme
            pos[coin] = {"qty": qty, "avg": average_cost(data["trades"].get(coin, []))}
    data["positions"] = pos
    data["synced_at"] = time.time()
    data["fx"] = dict(list(data["fx"].items())[-500:])  # kur onbellegi buyumesin


# ---------------------------------------------------------------- tray simgesi
class Tray:
    """Shell_NotifyIcon ile sistem tepsisi simgesi (ek kutuphane yok).
    Gizli pencere kendi thread'inde GetMessage ile bekler (bosta CPU harcamaz).
    Ana thread'de olmamasi sart: Tk'nin olay dongusu icinden tkinter cagirmak
    Python'u cokertiyordu (0xc0000409). on_left/on_right bu thread'den cagrilir;
    tkinter'a root.after ile gecilmeli."""

    WM_TRAY = 0x0400 + 20  # WM_USER + 20
    NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
    NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4

    def __init__(self, on_left, on_right, tip_text):
        w = ctypes.wintypes
        LRESULT = ctypes.c_ssize_t
        self.WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [("style", w.UINT), ("lpfnWndProc", self.WNDPROC), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", w.HINSTANCE), ("hIcon", w.HICON),
                        ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH), ("lpszMenuName", w.LPCWSTR),
                        ("lpszClassName", w.LPCWSTR)]

        class NOTIFYICONDATAW(ctypes.Structure):
            _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT), ("uFlags", w.UINT),
                        ("uCallbackMessage", w.UINT), ("hIcon", w.HICON), ("szTip", w.WCHAR * 128),
                        ("dwState", w.DWORD), ("dwStateMask", w.DWORD), ("szInfo", w.WCHAR * 256),
                        ("uVersion", w.UINT), ("szInfoTitle", w.WCHAR * 64), ("dwInfoFlags", w.DWORD),
                        ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", w.HICON)]

        u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
        u32.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        u32.DefWindowProcW.restype = LRESULT
        u32.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
        u32.CreateWindowExW.restype = w.HWND
        self.u32, self.shell = u32, ctypes.windll.shell32
        self.shell.Shell_NotifyIconW.argtypes = [w.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
        self.on_left, self.on_right, self.tip_text = on_left, on_right, tip_text
        self.taskbar_msg = u32.RegisterWindowMessageW("TaskbarCreated")  # explorer yeniden baslarsa

        self._proc = self.WNDPROC(self._wndproc)  # referans tutulmali, yoksa GC siler
        self._wc, self._nid_t, self.added = WNDCLASSW, NOTIFYICONDATAW, False
        self.hwnd = None
        ready = threading.Event()
        threading.Thread(target=self._run, args=(ready,), daemon=True).start()
        if not ready.wait(5) or not self.hwnd:
            raise OSError("tray penceresi olusturulamadi")

    def _run(self, ready):
        u32 = self.u32
        try:
            hinst = ctypes.windll.kernel32.GetModuleHandleW(None)
            wc = self._wc(lpfnWndProc=self._proc, hInstance=hinst, lpszClassName="KriptoWidgetTray")
            u32.RegisterClassW(ctypes.byref(wc))
            self.hwnd = u32.CreateWindowExW(0, "KriptoWidgetTray", "Kripto Widget", 0, 0, 0, 0, 0,
                                            None, None, hinst, None)
            self.nid = self._nid_t(cbSize=ctypes.sizeof(self._nid_t), hWnd=self.hwnd, uID=1,
                                   uFlags=self.NIF_MESSAGE | self.NIF_ICON | self.NIF_TIP,
                                   uCallbackMessage=self.WM_TRAY, hIcon=self._make_icon(), szTip="Kripto Widget")
            self.added = bool(self.shell.Shell_NotifyIconW(self.NIM_ADD, ctypes.byref(self.nid)))
        finally:
            ready.set()
        if not self.hwnd:
            return
        msg = ctypes.wintypes.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:  # mesaj gelene kadar uyur
            u32.TranslateMessage(ctypes.byref(msg))
            u32.DispatchMessageW(ctypes.byref(msg))

    @staticmethod
    def _make_icon(n=32):
        """Sari daire icinde koyu baklava (Binance renkleri), kenarlar yumusatilmis."""
        w = ctypes.wintypes
        g32, u32 = ctypes.windll.gdi32, ctypes.windll.user32

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG), ("biPlanes", w.WORD),
                        ("biBitCount", w.WORD), ("biCompression", w.DWORD), ("biSizeImage", w.DWORD),
                        ("biXPelsPerMeter", w.LONG), ("biYPelsPerMeter", w.LONG), ("biClrUsed", w.DWORD),
                        ("biClrImportant", w.DWORD)]

        class ICONINFO(ctypes.Structure):
            _fields_ = [("fIcon", w.BOOL), ("xHotspot", w.DWORD), ("yHotspot", w.DWORD),
                        ("hbmMask", w.HBITMAP), ("hbmColor", w.HBITMAP)]

        px = bytearray(n * n * 4)
        c = (n - 1) / 2
        for yy in range(n):
            for xx in range(n):
                dx, dy = xx - c, yy - c
                a = max(0.0, min(1.0, n / 2 - (dx * dx + dy * dy) ** 0.5))  # daire kenari
                inner = max(0.0, min(1.0, n * 0.27 - (abs(dx) + abs(dy))))  # baklava
                r, g, b = (0xF0, 0xB9, 0x0B) if inner == 0 else (
                    int(0xF0 + (0x15 - 0xF0) * inner), int(0xB9 + (0x17 - 0xB9) * inner),
                    int(0x0B + (0x1C - 0x0B) * inner))
                i = (yy * n + xx) * 4
                px[i:i + 4] = bytes((b, g, r, int(a * 255)))  # BGRA

        bih = BITMAPINFOHEADER(biSize=ctypes.sizeof(BITMAPINFOHEADER), biWidth=n, biHeight=-n,
                               biPlanes=1, biBitCount=32)
        bits = ctypes.c_void_p()
        g32.CreateDIBSection.restype = w.HBITMAP
        g32.CreateDIBSection.argtypes = [w.HDC, ctypes.c_void_p, w.UINT, ctypes.POINTER(ctypes.c_void_p),
                                         w.HANDLE, w.DWORD]
        color = g32.CreateDIBSection(None, ctypes.byref(bih), 0, ctypes.byref(bits), None, 0)
        ctypes.memmove(bits, bytes(px), len(px))
        g32.CreateBitmap.restype = w.HBITMAP
        g32.DeleteObject.argtypes = [w.HGDIOBJ]
        mask = g32.CreateBitmap(n, n, 1, 1, None)
        u32.CreateIconIndirect.restype = w.HICON
        icon = u32.CreateIconIndirect(ctypes.byref(ICONINFO(fIcon=True, hbmMask=mask, hbmColor=color)))
        g32.DeleteObject(mask)
        g32.DeleteObject(color)
        return icon

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == self.WM_TRAY:
            if lparam == 0x0200:  # WM_MOUSEMOVE: ipucu sadece fare ustteyken guncellenir
                self.set_tip(self.tip_text())
            elif lparam == 0x0202:  # WM_LBUTTONUP
                self.on_left()
            elif lparam == 0x0205:  # WM_RBUTTONUP
                pt = ctypes.wintypes.POINT()
                self.u32.GetCursorPos(ctypes.byref(pt))
                self.on_right(pt.x, pt.y)
            return 0
        if msg == self.taskbar_msg:  # gorev cubugu yeniden olustu: simgeyi tekrar ekle
            self.added = bool(self.shell.Shell_NotifyIconW(self.NIM_ADD, ctypes.byref(self.nid)))
            return 0
        return self.u32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def ensure(self):
        # acilista gorev cubugu henuz hazir degilse NIM_ADD basarisiz olur
        if not self.added:
            self.added = bool(self.shell.Shell_NotifyIconW(self.NIM_ADD, ctypes.byref(self.nid)))
        return self.added

    def set_tip(self, text):
        text = text[:127]
        if text != self.nid.szTip:
            self.nid.szTip = text
            if self.added:
                self.shell.Shell_NotifyIconW(self.NIM_MODIFY, ctypes.byref(self.nid))

    def remove(self):
        if self.added:
            self.shell.Shell_NotifyIconW(self.NIM_DELETE, ctypes.byref(self.nid))
            self.added = False


# ---------------------------------------------------------------- arayuz
class Widget:
    def __init__(self):
        self.cfg = dict(DEFAULTS)
        self.cfg.update(load_json(SETTINGS_FILE, {}))
        if self.cfg["window"] not in CHANGE_WINDOWS:
            self.cfg["window"] = "24h"
        self.data = load_json(DATA_FILE, {})
        self.data.setdefault("positions", {})  # ilk senkrona kadar pozisyon yok
        self._has_keys = has_keys(load_env())
        self._dlg = None

        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", self.cfg["topmost"])
        self.root.attributes("-alpha", self.cfg["alpha"])
        self.root.configure(bg=BG)
        self._place()

        self.font = ("Consolas", 10)
        self.bold = ("Consolas", 10, "bold")
        self.small = ("Consolas", 8)

        self.top = tk.Frame(self.root, bg=BG)
        self.top.pack(fill="x", pady=(3, 0))
        self.pos = tk.Frame(self.root, bg=BG)
        self.status = tk.Label(self.root, text="", fg=DIM, bg=BG, font=("Consolas", 7))
        self.status.pack(side="bottom", pady=(0, 3))
        if not self.cfg["compact"]:
            self.pos.pack(fill="x", before=self.status)
        self._build_rows()
        self._build_pos()

        # sadece root'a bagla: root'un bindtag'i tum alt widget'larda var,
        # her birine ayrica baglamak olayi iki kez calistirir
        self.root.bind("<Button-1>", self._start_move)
        self.root.bind("<B1-Motion>", self._on_move)
        self.root.bind("<ButtonRelease-1>", self._end_move)
        self.root.bind("<Double-Button-1>", lambda e: self._toggle_compact())
        self.root.bind("<Button-3>", self._menu)
        self._build_menu()
        try:
            self.tray = Tray(lambda: self.root.after(0, self._toggle_visible),
                             lambda x, y: self.root.after(0, self._tray_menu, x, y), self._tip_text)
        except Exception:
            self.tray = None
        if self.cfg["hidden"]:
            self._wait_tray()

        self._last_ok = 0.0
        self._prices = None
        self._msg = ""
        self._wake = threading.Event()
        self._sync_wake = threading.Event()
        self._sync_busy = False
        self._sync_force = False
        self._fetcher = PriceFetcher()
        threading.Thread(target=self._price_loop, daemon=True).start()
        threading.Thread(target=self._sync_loop, daemon=True).start()
        self._watchdog()

    # --- satirlar
    def _row(self, parent, i, title):
        tk.Label(parent, text=title, fg=DIM, bg=BG, font=self.font, anchor="w", width=7).grid(
            row=i, column=0, padx=(8, 2), pady=1, sticky="w")
        val = tk.Label(parent, text="...", fg=FG, bg=BG, font=self.bold, anchor="e", width=11)
        chg = tk.Label(parent, text="", fg=DIM, bg=BG, font=self.font, anchor="e", width=7)
        val.grid(row=i, column=1, padx=2, pady=1, sticky="e")
        chg.grid(row=i, column=2, padx=(2, 8), pady=1, sticky="e")
        return val, chg

    def _build_rows(self):
        for w in self.top.winfo_children():
            w.destroy()
        # baslik satiri
        tk.Label(self.top, text="Coin", fg=DIM, bg=BG, font=self.small, anchor="w").grid(
            row=0, column=0, padx=(8, 2), sticky="w")
        tk.Label(self.top, text="Fiyat", fg=DIM, bg=BG, font=self.small, anchor="e").grid(
            row=0, column=1, padx=2, sticky="e")
        self.head_chg = tk.Label(self.top, text="", fg=DIM, bg=BG, font=self.small, anchor="e")
        self.head_chg.grid(row=0, column=2, padx=(2, 8), sticky="e")
        self._set_head()
        self.rows = {s: self._row(self.top, i + 1, label_of(s)) for i, s in enumerate(self.cfg["watchlist"])}

    def _set_head(self):
        self.head_chg.config(text=f"{self.cfg['window'][:-1]} saat %")

    def _build_pos(self):
        for w in self.pos.winfo_children():
            w.destroy()
        self.pos_rows = {}
        positions = self.data.get("positions", {})
        if not positions:
            return
        tk.Frame(self.pos, bg=LINE, height=1).grid(row=0, column=0, columnspan=3, sticky="ew", padx=8, pady=2)
        r = 1
        for coin in positions:
            info = tk.Label(self.pos, text="", fg=DIM, bg=BG, font=self.small)
            info.grid(row=r, column=0, columnspan=3, padx=8, sticky="w")
            self.pos_rows[coin] = (info, self._row(self.pos, r + 1, "K/Z $"))
            r += 2

    # --- menu
    def _build_menu(self):
        self.v_top = tk.BooleanVar(value=self.cfg["topmost"])
        self.v_interval = tk.IntVar(value=self.cfg["interval"])
        self.v_window = tk.StringVar(value=self.cfg["window"])
        self.v_sync = tk.IntVar(value=self.cfg["sync"])
        self.v_alpha = tk.DoubleVar(value=self.cfg["alpha"])
        self.v_compact = tk.BooleanVar(value=self.cfg["compact"])
        self.v_locked = tk.BooleanVar(value=self.cfg["locked"])
        self.v_hide = tk.BooleanVar(value=self.cfg["hide"])

        m = self.menu = tk.Menu(self.root, tearoff=0)
        m.add_command(label="Yenile (fiyat + pozisyon)", command=self.refresh_all)
        m.add_command(label="API anahtarlari...", command=self._api_dialog)
        m.add_separator()
        m.add_command(label="Coin ekle...", command=self._add_coin)
        self.rm_menu = tk.Menu(m, tearoff=0, postcommand=self._fill_remove_menu)
        m.add_cascade(label="Coin cikar", menu=self.rm_menu)
        m.add_separator()
        wv = tk.Menu(m, tearoff=0)
        for w in CHANGE_WINDOWS:
            wv.add_radiobutton(label=f"{w[:-1]} saat", value=w, variable=self.v_window, command=self._set_window)
        m.add_cascade(label="Degisim suresi", menu=wv)
        iv = tk.Menu(m, tearoff=0)
        for s in PRICE_INTERVALS:
            iv.add_radiobutton(label=f"{s} sn", value=s, variable=self.v_interval, command=self._set_interval)
        m.add_cascade(label="Fiyat yenileme", menu=iv)
        sv = tk.Menu(m, tearoff=0)
        for s, name in SYNC_INTERVALS:
            sv.add_radiobutton(label=name, value=s, variable=self.v_sync, command=self._set_sync)
        m.add_cascade(label="Pozisyon senkronu (API)", menu=sv)
        al = tk.Menu(m, tearoff=0)
        for a in (1.0, 0.92, 0.8, 0.6):
            al.add_radiobutton(label=f"%{int(a * 100)}", value=a, variable=self.v_alpha, command=self._set_alpha)
        m.add_cascade(label="Saydamlik", menu=al)
        m.add_checkbutton(label="Her zaman ustte", variable=self.v_top, command=self._set_topmost)
        m.add_checkbutton(label="Konumu sabitle", variable=self.v_locked, command=self._set_locked)
        m.add_checkbutton(label="Pozisyon degerlerini gizle (***)", variable=self.v_hide, command=self._set_hide)
        m.add_checkbutton(label="Kompakt mod (cift tik)", variable=self.v_compact,
                          command=lambda: self._toggle_compact(from_menu=True))
        m.add_separator()
        m.add_command(label="Gizle / goster (tray simgesine tikla)", command=self._toggle_visible)
        m.add_command(label="Kapat", command=self._quit)

    def _fill_remove_menu(self):
        self.rm_menu.delete(0, "end")
        for s in self.cfg["watchlist"]:
            self.rm_menu.add_command(label=label_of(s), command=lambda s=s: self._remove_coin(s))

    def _add_coin(self):
        txt = simpledialog.askstring("Coin ekle", "Coin (or. SOL) veya parite (or. SOLUSDT):", parent=self.root)
        if not txt:
            return
        sym = txt.strip().upper().replace("/", "").replace("_", "").replace("-", "")
        if not sym.endswith(("USDT", "USDC", "FDUSD", "TRY", "BTC")):
            sym += "USDT"
        if sym in self.cfg["watchlist"]:
            return
        try:
            found = symbol_exists(sym)
        except LimitError as e:
            self._flash(str(e))
            return
        if not found:
            self._flash(f"{sym} bulunamadi")
            return
        self.cfg["watchlist"].append(sym)
        self._save_cfg()
        self._build_rows()
        self.refresh_now()

    def _remove_coin(self, sym):
        if sym in self.cfg["watchlist"] and len(self.cfg["watchlist"]) > 1:
            self.cfg["watchlist"].remove(sym)
            self._save_cfg()
            self._build_rows()
            coin = base_of(sym)
            if coin in self.data.get("positions", {}) and coin not in self._coins():
                del self.data["positions"][coin]
                self._build_pos()
            self.refresh_now()

    def _coins(self):
        return [c for c in dict.fromkeys(base_of(s) for s in self.cfg["watchlist"]) if c not in STABLES]

    # --- API anahtarlari penceresi
    def _api_dialog(self):
        if self._dlg is not None and self._dlg.winfo_exists():
            self._dlg.lift()
            return
        env = load_env()
        d = self._dlg = tk.Toplevel(self.root, bg=BG, padx=14, pady=10)
        d.title("API anahtarlari")
        d.resizable(False, False)
        d.attributes("-topmost", True)
        txt = dict(bg=BG, fg=FG, font=("Segoe UI", 9))
        dim = dict(bg=BG, fg=DIM, font=("Segoe UI", 8))

        tk.Label(d, text="Pozisyon ve kar/zarar icin Binance API anahtari gerekir.\n"
                         "Anahtari olustururken SADECE OKUMA izni verin;\n"
                         "islem ve para cekme izni VERMEYIN.",
                 justify="left", **txt).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        tk.Label(d, text="Hangi borsayi kullaniyorsaniz onu doldurun (ikisi de olabilir).\n"
                         "Kutuya sag tiklamak panodakini yapistirir.",
                 justify="left", **dim).grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 8))

        entries = {}
        r = 2
        for title, fields in (("Binance TR  (binance.tr)", ((TR_KEY, "API Key"), (TR_SECRET, "Secret Key"))),
                              ("Binance Global  (binance.com)", ((GL_KEY, "API Key"), (GL_SECRET, "Secret Key")))):
            tk.Label(d, text=title, bg=BG, fg=GREEN, font=("Segoe UI", 9, "bold")).grid(
                row=r, column=0, columnspan=2, sticky="w", pady=(6, 2))
            r += 1
            for name, label in fields:
                tk.Label(d, text=label, **dim).grid(row=r, column=0, sticky="w", padx=(0, 8))
                e = tk.Entry(d, width=46, show="\u2022", bg="#0f1115", fg=FG, insertbackground=FG,
                             relief="flat", font=("Consolas", 9))
                e.insert(0, env.get(name, ""))
                e.grid(row=r, column=1, pady=2, ipady=2)
                e.bind("<Button-3>", self._paste_into)
                entries[name] = e
                r += 1

        show = tk.BooleanVar(value=False)
        tk.Checkbutton(d, text="Anahtarlari goster", variable=show, bg=BG, fg=DIM, selectcolor=BG,
                       activebackground=BG, activeforeground=FG, font=("Segoe UI", 8),
                       command=lambda: [e.config(show="" if show.get() else "\u2022")
                                        for e in entries.values()]).grid(
            row=r, column=0, columnspan=2, sticky="w", pady=(6, 0))
        r += 1
        result = tk.Label(d, text="", justify="left", **dim)
        result.grid(row=r, column=0, columnspan=2, sticky="w", pady=(6, 0))
        r += 1

        btns = tk.Frame(d, bg=BG)
        btns.grid(row=r, column=0, columnspan=2, sticky="e", pady=(10, 0))
        bstyle = dict(bg=LINE, fg=FG, activebackground="#3a3f4a", activeforeground=FG,
                      relief="flat", padx=12, pady=3, font=("Segoe UI", 9))
        save_btn = tk.Button(btns, text="Kaydet ve test et", **bstyle,
                             command=lambda: self._api_save(entries, result, save_btn))
        save_btn.pack(side="left", padx=(0, 6))
        tk.Button(btns, text="Kapat", command=d.destroy, **bstyle).pack(side="left")

        # widget'in soluna ac; sigmazsa sagina
        d.update_idletasks()
        x = self.root.winfo_x() - d.winfo_reqwidth() - 10
        if x < ctypes.windll.user32.GetSystemMetrics(76):  # sanal ekranin sol kenari
            x = self.root.winfo_x() + self.root.winfo_width() + 10
        d.geometry(f"+{x}+{self.root.winfo_y()}")
        d.focus_force()

    @staticmethod
    def _paste_into(e):
        try:
            clip = e.widget.clipboard_get().strip()
        except tk.TclError:
            return
        e.widget.delete(0, "end")
        e.widget.insert(0, clip)

    def _api_save(self, entries, result, btn):
        vals = {k: e.get().strip() for k, e in entries.items()}
        for k, sec in ((TR_KEY, TR_SECRET), (GL_KEY, GL_SECRET)):
            if bool(vals[k]) != bool(vals[sec]):
                result.config(text="API Key ve Secret Key birlikte girilmeli.", fg=RED)
                return
        try:
            save_env(vals)
        except OSError as e:
            result.config(text=f"Kaydedilemedi: {e}", fg=RED)
            return
        self._has_keys = has_keys(vals)
        self._render_status()
        if not self._has_keys:
            result.config(text="Anahtarlar silindi.", fg=DIM)
            return
        result.config(text="Kaydedildi, test ediliyor...", fg=DIM)
        btn.config(state="disabled")

        def work():
            res = Account(vals).check()
            try:
                self.root.after(0, done, res)
            except RuntimeError:  # pencere kapandi
                pass

        def done(res):
            if result.winfo_exists():
                result.config(text="\n".join(f"{n}: {'OK' if ok else 'HATA'} - {m}" for n, ok, m in res),
                              fg=GREEN if all(ok for _, ok, _ in res) else RED)
                btn.config(state="normal")
            if any(ok for _, ok, _ in res) and not self._sync_busy:
                self._sync_force = True  # yeni anahtarla pozisyonlari hemen cek
                self._sync_wake.set()

        threading.Thread(target=work, daemon=True).start()

    # --- pencere
    def _place(self, tries=0):
        # winfo_screenwidth sadece birincil ekrani verir; ikinci monitordeki
        # konum oraya kirpiliyordu. Kayitli noktanin bir monitorde olup
        # olmadigina bakilir; acilista ikinci monitor gec gelebildigi icin
        # bir sure tekrar denenir, bu arada kayitli konum ezilmez.
        x, y = self.cfg["x"], self.cfg["y"]
        if x is None:
            x, y = self.root.winfo_screenwidth() - 270, y or 40
        try:
            # MonitorFromPoint(..., MONITOR_DEFAULTTONULL): nokta hicbir ekranda degilse 0
            on_screen = ctypes.windll.user32.MonitorFromPoint(
                ctypes.wintypes.POINT(x + 20, y + 10), 0)
        except Exception:
            on_screen = True
        if on_screen:
            self.root.geometry(f"+{x}+{y}")
            return
        if tries < 20:  # ~60 sn boyunca monitorun gelmesini bekle
            if tries == 0:  # simdilik birincil ekranda goster
                sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
                self.root.geometry(f"+{min(max(0, x), sw - 270)}+{min(max(0, y), sh - 60)}")
            self.root.after(3000, self._place, tries + 1)

    def _start_move(self, e):
        self._x, self._y = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()

    def _on_move(self, e):
        if not self.cfg["locked"]:
            self.root.geometry(f"+{e.x_root - self._x}+{e.y_root - self._y}")

    def _end_move(self, e):
        if self.cfg["locked"]:
            return
        x, y = self.root.winfo_x(), self.root.winfo_y()
        if (x, y) != (self.cfg["x"], self.cfg["y"]):
            self.cfg["x"], self.cfg["y"] = x, y
            self._save_cfg()

    def _wait_tray(self, tries=0):
        # gizli baslarken simge yoksa widget'a ulasilamaz: simge eklenene kadar
        # gorunur kalir, ~1 dk icinde eklenemezse gizlenmez
        if self.tray and self.tray.ensure():
            self.root.withdraw()
        elif self.tray and tries < 12:
            self.root.after(5000, self._wait_tray, tries + 1)

    def _toggle_visible(self):
        if self.root.state() == "withdrawn":
            self.root.deiconify()
            self._place()
            self._keep_on_top()
            self.cfg["hidden"] = False
        elif self.tray and self.tray.ensure():
            self.root.withdraw()
            self.cfg["hidden"] = True
        else:
            return
        self._save_cfg()

    def _menu_owner(self):
        # Tk'nin menuleri acan gizli penceresi (widget gizliyken de vardir)
        if not getattr(self, "_owner", None):
            u32, found = ctypes.windll.user32, []
            cb = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)

            def check(h, _):
                buf = ctypes.create_unicode_buffer(32)
                u32.GetClassNameW(h, buf, 32)
                if buf.value == "MenuWindowClass":
                    found.append(h)
                return True

            u32.EnumThreadWindows(ctypes.windll.kernel32.GetCurrentThreadId(), cb(check), 0)
            self._owner = found[0] if found else None
        return self._owner

    def _tray_menu(self, x, y):
        # klasik tray kalibi: sahibi one al, yoksa menu Esc / disari tikla kapanmaz
        u32 = ctypes.windll.user32
        owner = self._menu_owner()
        if owner:
            u32.SetForegroundWindow(owner)
        self.menu.tk_popup(x, y)
        if owner:
            u32.PostMessageW(owner, 0, 0, 0)  # WM_NULL

    def _quit(self):
        if self.tray:
            self.tray.remove()
        self.root.destroy()

    def _menu(self, e):
        self.menu.tk_popup(e.x_root, e.y_root)

    def _save_cfg(self):
        save_json(SETTINGS_FILE, self.cfg)

    def _toggle_compact(self, from_menu=False):
        # menudeki checkbutton degiskeni zaten degistirdi; cift tikta biz degistiriyoruz
        if not from_menu:
            self.v_compact.set(not self.v_compact.get())
        self.cfg["compact"] = self.v_compact.get()
        if self.cfg["compact"]:
            self.pos.pack_forget()
        else:
            self.pos.pack(fill="x", before=self.status)
            if self._prices:  # son veriyle hemen doldur
                self._update(self._prices, None)
        self._save_cfg()

    def _set_window(self):
        self.cfg["window"] = self.v_window.get()
        self._save_cfg()
        self._set_head()
        self.refresh_now()

    def _set_interval(self):
        self.cfg["interval"] = self.v_interval.get()
        self._save_cfg()
        self.refresh_now()

    def _set_sync(self):
        self.cfg["sync"] = self.v_sync.get()
        self._save_cfg()
        self._sync_wake.set()  # bekleme suresini yeni araliga gore yeniden kur

    def _set_alpha(self):
        self.cfg["alpha"] = self.v_alpha.get()
        self.root.attributes("-alpha", self.cfg["alpha"])
        self._save_cfg()

    def _set_locked(self):
        self.cfg["locked"] = self.v_locked.get()
        self._save_cfg()

    def _set_hide(self):
        self.cfg["hide"] = self.v_hide.get()
        self._save_cfg()
        if self._prices:  # son veriyle hemen yeniden ciz
            self._update(self._prices, None)

    def _keep_on_top(self):
        # tam ekran uygulamalar (WhatsApp vb.) widget'i ortebiliyor; her fiyat
        # guncellemesinde odagi calmadan tekrar en uste al (ek timer yok)
        if not self.cfg["topmost"] or self.cfg["hidden"]:
            return
        try:
            hwnd = int(self.root.wm_frame(), 16)
            # HWND_TOPMOST=-1, SWP_NOSIZE|SWP_NOMOVE|SWP_NOACTIVATE|SWP_NOOWNERZORDER
            ctypes.windll.user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0200)
        except Exception:
            pass

    def _set_topmost(self):
        self.cfg["topmost"] = self.v_top.get()
        self.root.attributes("-topmost", self.cfg["topmost"])
        self._save_cfg()

    # --- fiyat dongusu
    def refresh_now(self):
        self._wake.set()

    def refresh_all(self):
        self.refresh_now()
        since = time.time() - self.data.get("synced_at", 0)
        if self._sync_busy:
            self._flash("pozisyon guncelleniyor...")
        elif since < SYNC_COOLDOWN:
            self._flash(f"pozisyon {int(SYNC_COOLDOWN - since)} sn sonra")
        else:
            self._sync_force = True
            self._sync_wake.set()

    def _price_loop(self):
        while True:
            try:
                data, err = self._fetcher.fetch(list(self.cfg["watchlist"]), self.cfg["window"]), None
            except Exception as e:
                data, err = None, e
            try:
                self.root.after(0, self._update, data, err)
            except RuntimeError:  # pencere kapandi
                return
            self._wake.wait(self.cfg["interval"])
            self._wake.clear()

    # --- pozisyon dongusu (kapaliyken sadece "Yenile" ile uyanir)
    def _sync_loop(self):
        while True:
            iv = self.cfg["sync"]
            if iv:
                self._sync_wake.wait(max(0.0, self.data.get("synced_at", 0) + iv - time.time()))
            else:
                self._sync_wake.wait()
            self._sync_wake.clear()
            due = self.cfg["sync"] and time.time() - self.data.get("synced_at", 0) >= self.cfg["sync"]
            if not (self._sync_force or due):
                continue  # sadece aralik degisti
            self._sync_force = False
            self._sync_busy = True
            try:
                self.root.after(0, self._flash, "pozisyon guncelleniyor...")
                data = json.loads(json.dumps(self.data))  # kopya uzerinde calis
                sync_positions(self._coins(), data)
                save_json(DATA_FILE, data)
                self.data = data
                self.root.after(0, self._positions_changed, None)
            except RuntimeError:  # pencere kapandi
                return
            except Exception as e:
                # hata/limit: bir sonraki denemeyi geciktir, API'yi zorlama
                self.data["synced_at"] = time.time()
                try:
                    self.root.after(0, self._positions_changed, e)
                except RuntimeError:
                    return
            finally:
                self._sync_busy = False

    def _positions_changed(self, err):
        if err is not None:
            self._flash("API: " + str(err)[:28])
            return
        self._build_pos()
        self._flash("")
        if self._prices:
            self._update(self._prices, None)

    # --- ekran
    def _flash(self, msg):
        self._msg = msg
        self._render_status()

    def _render_status(self, color=DIM):
        parts = []
        if self._last_ok:
            parts.append(time.strftime("%H:%M:%S", time.localtime(self._last_ok)))
        if self._msg:
            parts.append(self._msg)
        elif self.data.get("synced_at"):
            parts.append("poz " + time.strftime("%d.%m %H:%M", time.localtime(self.data["synced_at"])))
        elif not self._has_keys:
            parts.append("pozisyon: sag tik > API")
        self._set(self.status, "  ·  ".join(parts), color)

    def _watchdog(self):
        # veri 3 aralik boyunca gelmediyse uyar (dakikada bir kontrol yeter)
        if self._last_ok and time.time() - self._last_ok > 3 * self.cfg["interval"]:
            self._set(self.status, "eski veri - " + time.strftime("%H:%M:%S", time.localtime(self._last_ok)), RED)
        self.root.after(60000, self._watchdog)

    @staticmethod
    def _set(lbl, text, fg):
        # sadece degisiklik varsa yeniden ciz
        if lbl.cget("text") != text or lbl.cget("fg") != fg:
            lbl.config(text=text, fg=fg)

    def _pair(self, lbls, text, pct):
        color = GREEN if pct >= 0 else RED
        self._set(lbls[0], text, color)
        self._set(lbls[1], f"{pct:+.2f}%", color)

    @staticmethod
    def _usd_price(coin, prices):
        for q in ("USDT", "USDC", "FDUSD"):
            d = prices.get(coin + q)
            if d:
                return float(d["lastPrice"])
        return None

    def _update(self, data, err):
        if err is not None:
            self._set(self.status, str(err) if isinstance(err, LimitError) else "baglanti hatasi", RED)
            return
        self._last_ok = time.time()
        self._prices = data
        self._keep_on_top()
        for s, lbls in self.rows.items():
            d = data.get(s)
            if not d:
                continue
            p, o = float(d["lastPrice"]), float(d["openPrice"])
            self._pair(lbls, fmt_price(p, currency_of(s)), (p - o) / o * 100 if o else 0.0)

        if not self.cfg["compact"]:
            for coin, (info, lbls) in self.pos_rows.items():
                pos = self.data["positions"].get(coin)
                p = self._usd_price(coin, data)
                if not pos or p is None:
                    continue
                qty, avg = pos["qty"], pos["avg"]
                hide = self.cfg["hide"]  # miktar, toplam deger ve K/Z $ sansurlenir; % gorunur
                amount = "***" if hide else f"{qty:.4f}"
                value = "$***" if hide else f"${qty * p:,.0f}"
                self._set(info, f"{amount} {coin}  ort {fmt_price(avg)}  = {value}", DIM)
                if avg:
                    pnl = qty * (p - avg)
                    sign = "+" if pnl >= 0 else "-"
                    self._pair(lbls, f"{sign}$***" if hide else f"{sign}${abs(pnl):,.0f}", (p / avg - 1) * 100)
        self._render_status()

    def _tip_text(self):
        # her fiyat guncellemesinde Shell_NotifyIcon cagirmak CPU'yu ~5 kat artiriyordu
        lines = []
        for s in self.cfg["watchlist"]:
            d = (self._prices or {}).get(s)
            if d:
                p, o = float(d["lastPrice"]), float(d["openPrice"])
                lines.append(f"{label_of(s)} {fmt_price(p, currency_of(s))} {(p - o) / o * 100 if o else 0:+.1f}%")
        return "\n".join(lines) or "Kripto Widget"

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    Widget().run()
