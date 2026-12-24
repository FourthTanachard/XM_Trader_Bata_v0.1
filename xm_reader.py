"""XM Reader: เปิด Brave -> เปิดกราฟ XM -> ดึงแท่งเทียน -> ตีเส้น -> สรุป BUY / SELL / รอ
ไฟล์นี้อ่านและวาดเส้นเท่านั้น ส่วน trade.bat (trader.py) ส่งคำสั่งในบัญชีทดลองตามรอบ log ของไฟล์นี้"""
import csv, ctypes, json, os, re, shutil, subprocess, sys, time
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

# ---------- ตั้งค่า ----------
URL = os.environ.get("XM_URL", "https://my.xm.com/th/symbol-info/GOLD")
SYMBOL = "GOLD"
PORT = int(os.environ.get("XM_PORT", "9222"))  # ช่องต่อกับ Brave ที่เปิดอยู่ (เฉพาะในเครื่องนี้)
RISK_PCT = 0.5          # เสี่ยงต่อไม้ (% ของ equity)
SL_ATR, RR = 1.5, 1.5   # SL = 1.5 ATR ของ M15, TP = 1.5 เท่าของ SL
MIN_SCORE = 3           # คะแนนขั้นต่ำ (เต็ม 5) ถึงจะบอก BUY/SELL
MAX_SPREAD_ATR = 0.15   # สเปรดเกิน 15% ของ ATR M15 ให้รอ
NEWS = ["2026-12-23 20:30"]  # เวลาข่าว ตามเวลาเครื่อง งดสัญญาณก่อน/หลัง 30 นาที
TIMEFRAMES = [("60", "H1", 2), ("15", "M15", 2), ("5", "M5", 1)]  # ลงท้ายที่ M5
ZOOM_BARS = 90          # จำนวนแท่ง 5 นาทีที่แสดงบนจอ (0 = ไม่ซูมให้)
BRAVE_WIDTH = 0.75      # Brave กว้าง 3/4 ของจอ ที่เหลือเป็นหน้าต่างของ start
HIDDEN = ["Zig Zag", "Donchian Channels"]  # อินดิเคเตอร์ที่ซ่อนบนกราฟ (ลบชื่อออกถ้าอยากให้แสดง)
HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
LOG = DATA / "signals.csv"
FIELDS = ["time", "bar", "side", "score", "entry", "sl", "tp", "spread", "result"]
IND_LOG = DATA / "indicators.csv"
SIGNAL = DATA / "signal.json"   # ผลรอบล่าสุด ให้ trade.bat อ่าน
IND_FIELDS = ["time", "m5_bar", "tf", "bar", "close", "ema50", "supertrend", "supertrend_dir", "rsi14", "atr14",
              "donchian_high", "donchian_low", "fractal_high", "fractal_high_bar", "fractal_low", "fractal_low_bar"]

# ---------- คำนวณ ----------
def ema(v, n):
    k, out = 2 / (n + 1), [v[0]]
    for x in v[1:]:
        out.append(out[-1] + k * (x - out[-1]))
    return out

def atr(b, n=14):
    out = [b[0][2] - b[0][3]]
    for p, c in zip(b, b[1:]):
        tr = max(c[2], p[4]) - min(c[3], p[4])
        out.append(out[-1] + (tr - out[-1]) / n)
    return out

def rsi(b, n=14):
    up = dn = 0.0
    for p, c in zip(b, b[1:]):
        d = c[4] - p[4]
        up += (max(d, 0) - up) / n
        dn += (max(-d, 0) - dn) / n
    return 100 * up / (up + dn) if up + dn else 50.0

def supertrend(b, n=10, m=3.0):
    a, d = atr(b, n), 1
    mid = (b[0][2] + b[0][3]) / 2
    up, dn = mid + m * a[0], mid - m * a[0]
    for i in range(1, len(b)):
        pc, c, mid = b[i-1][4], b[i][4], (b[i][2] + b[i][3]) / 2
        u, l = mid + m * a[i], mid - m * a[i]
        u = u if (u < up or pc > up) else up
        l = l if (l > dn or pc < dn) else dn
        d = 1 if c > up else -1 if c < dn else d
        up, dn = u, l
    return d, (dn if d > 0 else up)

def pivots(b, w=3):
    hi = [x[2] for i, x in enumerate(b) if w <= i < len(b) - w and x[2] == max(y[2] for y in b[i-w:i+w+1])]
    lo = [x[3] for i, x in enumerate(b) if w <= i < len(b) - w and x[3] == min(y[3] for y in b[i-w:i+w+1])]
    return hi, lo

def donchian(b, n=20):
    return max(x[2] for x in b[-n:]), min(x[3] for x in b[-n:])

def fractals(b, n=2):
    """Williams Fractal: คืน (จุดสูง, จุดต่ำ) เป็น [(เวลา, ราคา)] ต้องมีแท่งปิดตามหลัง n แท่งจึงยืนยัน"""
    def find(v):
        out = []
        for i in range(n, len(v) - n):
            if any(v[i+j] >= v[i] for j in range(1, n + 1)):
                continue
            for tie in range(5):   # ฝั่งซ้ายยอมให้เท่ากันติดกันได้ไม่เกิน 4 แท่ง
                if i - tie - n < 0 or (tie and v[i-tie] != v[i]):
                    break
                if all(v[i-tie-j] < v[i] for j in range(1, n + 1)):
                    out.append(i)
                    break
        return out
    return ([(b[i][0], b[i][2]) for i in find([x[2] for x in b])],
            [(b[i][0], b[i][3]) for i in find([-x[3] for x in b])])

def trendlines(b):
    """ลากจาก Fractal 2 จุดล่าสุด: จุดต่ำที่ยกขึ้น และ/หรือ จุดสูงที่ต่ำลง"""
    hi, lo = fractals(b)
    out = []
    if len(lo) > 1 and lo[-1][1] > lo[-2][1]:
        out.append(dict(pts=lo[-2:], text="เทรนด์ขึ้น", color="#089981"))
    if len(hi) > 1 and hi[-1][1] < hi[-2][1]:
        out.append(dict(pts=hi[-2:], text="เทรนด์ลง", color="#f23645"))
    return out

def indicators(tf):
    """ค่าอินดิเคเตอร์ของแต่ละ timeframe ไว้แสดงและบันทึก ไม่ใช้ให้คะแนน"""
    out = {}
    for _, name, _w in TIMEFRAMES:
        b = tf[name]
        d, line = supertrend(b)
        hi, lo = fractals(b)
        out[name] = dict(bar=b[-1][0], close=b[-1][4], ema50=ema([x[4] for x in b], 50)[-1], supertrend=line,
                         supertrend_dir=d, rsi14=rsi(b), atr14=atr(b)[-1], donchian=donchian(b),
                         fh=hi[-1] if hi else None, fl=lo[-1] if lo else None)
    return out

def analyse(tf):
    """tf = {'H1': แท่งที่ปิดแล้ว [time, o, h, l, c], ...}"""
    score, why = 0, []
    for _, name, w in TIMEFRAMES:
        b = tf[name]
        c, e = b[-1][4], ema([x[4] for x in b], 50)[-1]
        d, _line = supertrend(b)
        s = 1 if c > e and d > 0 else -1 if c < e and d < 0 else 0
        score += s * w
        why.append(f"{name:<3} {'ขึ้น' if s > 0 else 'ลง' if s < 0 else 'ไม่ชัด'}"
                   f"  EMA50 {e:,.2f}  SuperTrend {'ขึ้น' if d > 0 else 'ลง'}  RSI {rsi(b):.0f}")
    b, price = tf["M15"], tf["M5"][-1][4]
    hi, lo = pivots(b[-200:])
    res = min([x for x in hi if x > price], default=None)
    sup = max([x for x in lo if x < price], default=None)
    seg = b[-60:]
    top = max(range(len(seg)), key=lambda i: seg[i][2])
    bot = min(range(len(seg)), key=lambda i: seg[i][3])
    fib = [(seg[bot][0], seg[bot][3]), (seg[top][0], seg[top][2])]
    if bot > top:
        fib.reverse()
    return dict(score=score, why=why, res=res, sup=sup, atr=atr(b)[-1], fib=fib)

def decide(a, bid, ask, equity, now=None):
    now = now or datetime.now()
    side = "BUY" if a["score"] >= MIN_SCORE else "SELL" if a["score"] <= -MIN_SCORE else "รอ"
    wait = []
    if side == "รอ":
        wait.append("แนวโน้มแต่ละ timeframe ไม่ตรงกันพอ")
    if ask - bid > a["atr"] * MAX_SPREAD_ATR:
        wait.append("สเปรดกว้างเกินไป")
    if side == "BUY" and a["res"] and a["res"] - ask < 0.5 * a["atr"]:
        wait.append("ติดแนวต้านใกล้เกินไป")
    if side == "SELL" and a["sup"] and bid - a["sup"] < 0.5 * a["atr"]:
        wait.append("ติดแนวรับใกล้เกินไป")
    if any(abs((now - datetime.strptime(t, "%Y-%m-%d %H:%M")).total_seconds()) <= 1800 for t in NEWS):
        wait.append("ใกล้เวลาข่าว")
    if wait:
        return dict(side="รอ", wait=wait)
    k = 1 if side == "BUY" else -1
    entry, dist = (ask if k > 0 else bid), SL_ATR * a["atr"]
    return dict(side=side, wait=[], entry=entry, sl=entry - k * dist, tp=entry + k * dist * RR,
                oz=int(equity * RISK_PCT / 100 / dist) if equity else None)

# ---------- บันทึกและตรวจผลสัญญาณ ----------
def load_log():
    if not LOG.exists():
        return []
    with LOG.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))

def save_csv(path, rows, head):
    DATA.mkdir(exist_ok=True)
    try:
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(head)
            w.writerows(rows)
    except PermissionError:
        print(f"บันทึก {path.name} ไม่ได้ ให้ปิดไฟล์ใน Excel ก่อน")

def save_indicators(ind):
    """เพิ่ม 1 แถวต่อ timeframe ทุกแท่ง M5 ใหม่ (แท่งเดิมไม่บันทึกซ้ำ)"""
    DATA.mkdir(exist_ok=True)
    m5 = ind["M5"]["bar"]
    try:
        new = not IND_LOG.exists() or IND_LOG.stat().st_size == 0
        if not new:
            with IND_LOG.open(encoding="utf-8-sig", newline="") as f:
                if any(r["m5_bar"] == str(m5) for r in csv.DictReader(f)):
                    return
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        with IND_LOG.open("a", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(IND_FIELDS)
            for name, i in ind.items():
                fh, fl = i["fh"] or ("", ""), i["fl"] or ("", "")
                w.writerow([now, m5, name, i["bar"], i["close"]] + [round(i[k], 2) for k in
                           ("ema50", "supertrend", "supertrend_dir", "rsi14", "atr14")] +
                           [round(x, 2) if x != "" else x for x in (*i["donchian"], fh[1], fh[0], fl[1], fl[0])])
    except PermissionError:
        print("บันทึก indicators.csv ไม่ได้ ให้ปิดไฟล์ใน Excel ก่อน")

def grade(rows, m5):
    """ดูแท่งหลังสัญญาณว่าแตะ TP หรือ SL ก่อน แตะทั้งคู่ในแท่งเดียวนับเป็น SL"""
    for r in rows:
        if r["result"] != "OPEN":
            continue
        if m5[0][0] > int(r["bar"]) + 300:
            r["result"] = "UNKNOWN"   # ปิดโปรแกรมไปนาน ข้อมูลช่วงนั้นหาย
            continue
        k, sl, tp, sp = (1 if r["side"] == "BUY" else -1), float(r["sl"]), float(r["tp"]), float(r["spread"])
        for b in m5:
            if b[0] <= int(r["bar"]):
                continue
            h, l = (b[2], b[3]) if k > 0 else (b[2] + sp, b[3] + sp)  # SELL ปิดที่ราคา ask
            if (l <= sl) if k > 0 else (h >= sl):
                r["result"] = "SL"; break
            if (h >= tp) if k > 0 else (l <= tp):
                r["result"] = "TP"; break
    return rows

# ---------- หน้าเว็บ ----------
# หน้า XM มีกราฟซ่อนอยู่ได้หลายอัน เลือกเฉพาะอันที่เห็นบนจอ ถ้ามีหลายอันเอาอันใหญ่สุด
FIND = """const area=f=>{const r=f.getBoundingClientRect();return r.width*r.height};
const f=[...document.querySelectorAll('iframe')].filter(f=>{try{return area(f)>0&&f.contentWindow.tradingViewApi}catch(e){return false}}).sort((a,b)=>area(b)-area(a))[0];
const c=f&&f.contentWindow.tradingViewApi.activeChart();"""
JS_FRAME = "()=>{%s return f?(f.id||'chart'):null}" % FIND
JS_READY = "()=>{%s try{return !!c && c.symbol()}catch(e){return false}}" % FIND
JS_BARS = """async r=>{%s
 if(c.resolution()!==r) await Promise.race([new Promise(k=>c.setResolution(r,k)),new Promise(k=>setTimeout(k,8000))]);
 await new Promise(k=>setTimeout(k,1500));
 if(c.resolution()!==r) throw new Error('timeframe not changed');
 const wait=ms=>new Promise(k=>setTimeout(k,ms));
 const get=async()=>(await c.exportData({includeTime:true,includeSeries:true,includedStudies:[]})).data.map(x=>Array.from(x).slice(0,5));
 let d=await get(), view=null;
 // กราฟโหลดแท่งเท่าที่เห็นบนจอ ถ้าไม่พอให้เลื่อนย้อนหลังเพื่อโหลดเพิ่ม แล้วคืนมุมมองเดิม
 for(let i=1;i<=5&&d.length&&d.length<300;i++){
  if(!view) view=c.getVisibleRange();
  const to=d[d.length-1][0], from=to-300*(+r)*60*(1+i*0.5);
  await Promise.race([Promise.resolve(c.setVisibleRange({from,to})).catch(()=>{}),wait(8000)]);
  await wait(1500);
  d=await get();
 }
 if(view) await Promise.race([Promise.resolve(c.setVisibleRange(view)).catch(()=>{}),wait(5000)]);
 return d}""" % FIND
# อินดิเคเตอร์ที่แสดงบนกราฟ (ชื่อ input ตรวจจากกราฟ XM แล้ว) Zig Zag แสดงอย่างเดียว เพราะจุดล่าสุดเปลี่ยนย้อนหลังได้
STUDIES = [("Moving Average Exponential", {"length": 50}), ("SuperTrend", {"in_0": 10, "in_1": 3}),
           ("Donchian Channels", {"in_0": 20}), ("Williams Fractal", {"in_0": 2}), ("Zig Zag", {"in_0": 0.2, "in_1": 10})]
JS_DRAW = """async a=>{%s
 const W=f.contentWindow;   // จำเส้นแยกตามกราฟ
 for(const i of (W.__xmr||[])) try{c.removeEntity(i)}catch(e){}
 W.__xmr=[];
 for(const l of a.lines) W.__xmr.push(await c.createShape({time:a.t,price:l.p},{shape:'horizontal_line',disableSave:true,disableSelection:true,
   text:l.text,overrides:{linecolor:l.color,textcolor:l.color,showLabel:true,linewidth:2}}));
 if(a.fib) W.__xmr.push(await c.createMultipointShape(a.fib.map(p=>({time:p[0],price:p[1]})),{shape:'fib_retracement',disableSave:true,disableSelection:true}));
 for(const l of a.trends) W.__xmr.push(await c.createMultipointShape(l.pts.map(p=>({time:p[0],price:p[1]})),{shape:'trend_line',
   disableSave:true,disableSelection:true,text:l.text,overrides:{linecolor:l.color,textcolor:l.color,showLabel:true,linewidth:2,extendRight:true}}));
 const have=c.getAllStudies().map(s=>s.name), bad=[];
 for(const [name,inputs] of a.studies) if(!have.includes(name)) try{await c.createStudy(name,false,false,inputs)}catch(e){bad.push(name)}
 for(const s of c.getAllStudies()) if(a.hidden.includes(s.name)) c.getStudyById(s.id).setVisible(false);
 if(a.from) try{await Promise.race([Promise.resolve(c.setVisibleRange({from:a.from,to:a.t},{percentRightMargin:8})).catch(()=>{}),new Promise(k=>setTimeout(k,5000))])}catch(e){}
 return bad;
}""" % FIND

def place(u, hwnd, x, y, w, h):
    """วางหน้าต่างให้ขอบที่มองเห็นพอดีกับตำแหน่ง (Windows มีขอบล่องหนรอบหน้าต่าง)"""
    u.ShowWindow(hwnd, 9)   # คืนขนาดถ้าขยายหรือย่ออยู่
    time.sleep(0.4)
    u.SetWindowPos(hwnd, 0, x, y, w, h, 0x0010 | 0x0004)
    time.sleep(0.2)
    o, v = wintypes.RECT(), wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(o))
    if ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 9, ctypes.byref(v), ctypes.sizeof(v)) == 0:
        l, tp, r, b = v.left - o.left, v.top - o.top, o.right - v.right, o.bottom - v.bottom
        u.SetWindowPos(hwnd, 0, x - l, y - tp, w + l + r, h + tp + b, 0x0010 | 0x0004)

def user32():
    u = ctypes.WinDLL("user32")
    u.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))   # ใช้พิกเซลจริงเมื่อตั้งสเกลจอไว้
    u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
    u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u.IsWindow.argtypes = [wintypes.HWND]
    u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.c_void_p]
    u.GetAncestor.argtypes, u.GetAncestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
    u.MonitorFromWindow.argtypes, u.MonitorFromWindow.restype = [wintypes.HWND, wintypes.DWORD], wintypes.HANDLE
    u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    return u

def console(u):
    """หน้าต่างดำของโปรแกรมนี้ (Windows Terminal: หน้าต่างจริงคือเจ้าของ)"""
    k = ctypes.windll.kernel32
    k.GetConsoleWindow.restype = wintypes.HWND
    con = k.GetConsoleWindow()
    return con and u.GetAncestor(con, 3)

def work_area(u, hwnd):
    """พื้นที่จอไม่รวมทาสก์บาร์ (ซ้าย, บน, ขวา, ล่าง)"""
    info = (wintypes.DWORD * 10)(40)
    if not u.GetMonitorInfoW(u.MonitorFromWindow(hwnd, 2), info):
        raise RuntimeError("อ่านขนาดหน้าจอไม่ได้")
    return tuple(ctypes.c_int(v).value for v in info[5:9])

def arrange(browser, page):
    """วาง Brave ทางซ้ายและหน้าต่างของ start ทางขวา บนจอที่ Brave อยู่"""
    u = user32()
    page.bring_to_front()
    s = browser.new_browser_cdp_session()
    pid = next(x["id"] for x in s.send("SystemInfo.getProcessInfo")["processInfo"] if x["type"] == "browser")
    s.detach()
    found = []
    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(h, _):
        q, name, title = wintypes.DWORD(), ctypes.create_unicode_buffer(64), ctypes.create_unicode_buffer(300)
        u.GetWindowThreadProcessId(wintypes.HWND(h), ctypes.byref(q))
        if q.value == pid and u.IsWindowVisible(wintypes.HWND(h)):
            u.GetClassNameW(wintypes.HWND(h), name, 64)
            u.GetWindowTextW(wintypes.HWND(h), title, 300)
            if name.value == "Chrome_WidgetWin_1" and title.value:
                found.append((h, title.value))
        return True
    u.EnumWindows(each, 0)
    if not found:
        raise RuntimeError("หาหน้าต่าง Brave ไม่พบ")
    want = page.title()
    brave = next((h for h, x in found if want and x.startswith(want)), found[0][0])

    x0, y0, x1, y1 = work_area(u, brave)
    cut = int((x1 - x0) * BRAVE_WIDTH)
    place(u, brave, x0, y0, cut, y1 - y0)
    con = console(u)
    if not con:
        raise RuntimeError("หาหน้าต่างของ start ไม่พบ")
    place(u, con, x0 + cut, y0, x1 - x0 - cut, y1 - y0)

def num(s):
    return float(s.replace(",", ""))

def read_prices(page):
    t = page.evaluate("()=>document.body.innerText")
    m = re.search(r"(?:ขาย|Sell)\s*([\d,]+\.\d+)\s*(?:ซื้อ|Buy)\s*([\d,]+\.\d+)", t, re.I)
    e = re.search(r"(?:อิควิตี้|Equity)\s*:?\s*\$?\s*([\d,]+\.\d+)", t, re.I)
    if not m:
        raise RuntimeError("อ่านราคาซื้อขายจากหน้าเว็บไม่ได้")
    bid, ask = num(m[1]), num(m[2])
    if not 0 < ask - bid < bid * 0.01:
        raise RuntimeError("ราคาที่อ่านได้ผิดปกติ")
    return bid, ask, num(e[1]) if e else None

def find_brave():
    if os.environ.get("BRAVE_PATH"):
        return os.environ["BRAVE_PATH"]
    for v in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        p = Path(os.environ.get(v, "")) / "BraveSoftware/Brave-Browser/Application/brave.exe"
        if os.environ.get(v) and p.exists():
            return str(p)
    sys.exit("ไม่พบ Brave ในเครื่อง")

def cycle(page, now=0):
    tf, frame = {}, page.evaluate(JS_FRAME)
    for r, name, _ in TIMEFRAMES:
        bars = page.evaluate(JS_BARS, r)
        bars = [b for b in bars if all(isinstance(x, (int, float)) for x in b)][:-1]  # ตัดแท่งที่ยังไม่ปิด
        if len(bars) < 100 or bars[-1][0] - bars[-2][0] < int(r) * 60:
            raise RuntimeError(f"ข้อมูล {name} ไม่ครบ (ได้ {len(bars)} แท่ง ต้องมีอย่างน้อย 100)")
        tf[name] = bars
        save_csv(DATA / f"{SYMBOL}_{name}.csv", bars, ["time", "open", "high", "low", "close"])
    if page.evaluate(JS_FRAME) != frame:
        raise RuntimeError("หน้ากราฟถูกเปลี่ยนระหว่างอ่าน")
    a = analyse(tf)
    bid, ask, eq = read_prices(page)
    if abs(bid - tf["M5"][-1][4]) > 5 * a["atr"]:
        raise RuntimeError("ราคาบนแผงกับบนกราฟไม่ตรงกัน")
    d = decide(a, bid, ask, eq)

    lines = []
    if a["res"]: lines.append(dict(p=a["res"], text="แนวต้าน", color="#f23645"))
    if a["sup"]: lines.append(dict(p=a["sup"], text="แนวรับ", color="#089981"))
    if d["side"] != "รอ":
        lines += [dict(p=d["sl"], text="SL", color="#ff9800"), dict(p=d["tp"], text="TP", color="#2962ff")]
    trends = trendlines(tf["M5"])
    bad = page.evaluate(JS_DRAW, dict(t=tf["M5"][-1][0], lines=lines, fib=a["fib"], trends=trends, studies=STUDIES, hidden=HIDDEN,
                                       **{"from": tf["M5"][-ZOOM_BARS:][0][0] if ZOOM_BARS else None}))
    if bad:
        print("เพิ่มอินดิเคเตอร์ไม่ได้:", ", ".join(bad))
    ind = indicators(tf)
    save_indicators(ind)

    rows = grade(load_log(), tf["M5"])
    if d["side"] != "รอ" and not any(r["result"] == "OPEN" for r in rows):
        rows.append(dict(time=datetime.now().strftime("%Y-%m-%d %H:%M"), bar=tf["M5"][-1][0], side=d["side"],
                         score=a["score"], entry=f"{d['entry']:.2f}", sl=f"{d['sl']:.2f}", tp=f"{d['tp']:.2f}",
                         spread=f"{ask - bid:.2f}", result="OPEN"))
    save_csv(LOG, [[r[k] for k in FIELDS] for r in rows], FIELDS)
    show(a, d, bid, ask, eq, rows, ind, trends)
    i = ind["M5"]
    m5 = 1 if i["close"] > i["ema50"] and i["supertrend_dir"] > 0 else -1 if i["close"] < i["ema50"] and i["supertrend_dir"] < 0 else 0
    tmp = SIGNAL.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(slot=now, time=time.time(), side=d["side"], wait=d["wait"], score=a["score"], atr=a["atr"], m5=m5,
                                   lean=1 if i["close"] >= i["ema50"] else -1,
                                   bars=tf["M5"][-100:], window=console(user32()) or 0), ensure_ascii=False), "utf-8")
    tmp.replace(SIGNAL)
    return tf["M5"][-1][0]

def show(a, d, bid, ask, eq, rows, ind, trends):
    f = lambda x: f"{x:,.2f}" if x else "-"
    print("\n" + "=" * min(58, shutil.get_terminal_size().columns - 1))
    print(f"{SYMBOL}  {datetime.now():%H:%M:%S}  ขาย {f(bid)}  ซื้อ {f(ask)}  สเปรด {ask - bid:.2f}")
    print("\n".join(a["why"]))
    print(f"แนวต้าน {f(a['res'])}   แนวรับ {f(a['sup'])}   ATR M15 {a['atr']:.2f}")
    for name, i in ind.items():
        print(f"{name:<3} Donchian {f(i['donchian'][0])} / {f(i['donchian'][1])}\n"
              f"    Fractal สูง {f(i['fh'] and i['fh'][1])}  ต่ำ {f(i['fl'] and i['fl'][1])}")
    print("เทรนด์ไลน์ M5: " + (", ".join(f"{l['text']} {f(l['pts'][0][1])} -> {f(l['pts'][1][1])}" for l in trends) or "ไม่มี"))
    print(f">>> {d['side']}   (คะแนน {a['score']:+d} จาก 5)")
    if d["wait"]:
        print("    เหตุผล: " + ", ".join(d["wait"]))
    else:
        oz = "อ่าน equity ไม่ได้" if d["oz"] is None else f"{d['oz']} ออนซ์" if d["oz"] else "น้อยกว่า 1 ออนซ์ ควรข้าม"
        print(f"    เข้า {f(d['entry'])}  SL {f(d['sl'])}  TP {f(d['tp'])}  ขนาด {oz}")
    tp, sl = (sum(r["result"] == x for r in rows) for x in ("TP", "SL"))
    if tp + sl:
        print(f"สถิติสัญญาณที่ผ่านมา: ถึง TP {tp} / SL {sl} = {100 * tp / (tp + sl):.0f}%"
              f"  (ต้องเกินราว {100 / (1 + RR):.0f}% ถึงเท่าทุน)" + ("  ตัวอย่างยังน้อย" if tp + sl < 50 else ""))

def open_brave():
    """เปิดหน้าต่าง Brave ของโปรแกรม ให้ผู้ใช้ล็อกอินและเปิดกราฟเอง"""
    args = [find_brave(), f"--user-data-dir={HERE / 'brave_profile'}", f"--remote-debugging-port={PORT}",
            "--remote-debugging-address=127.0.0.1", "--no-first-run", "--no-default-browser-check"]
    if os.environ.get("XM_HEADLESS"):
        args.append("--headless=new")
    # แยกจากหน้าต่างดำ ปิดโปรแกรมแล้ว Brave ยังเปิดอยู่
    subprocess.Popen(args + [URL], creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def connect(p, Error):
    """รอต่อกับหน้าต่าง Brave ที่ผู้ใช้เปิดไว้ ไม่เปิดเอง"""
    told = False
    while True:
        try:
            return p.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}", timeout=5000)
        except Error:
            if not told:
                print("ยังไม่พบหน้าต่าง Brave ให้เปิดด้วย open_brave.bat (ถ้าเปิดอยู่แล้ว ให้ปิดแล้วเปิดใหม่ด้วยไฟล์นี้)")
                told = True
            time.sleep(2)

def xm_pages(ctx):
    return [g for g in ctx.pages if "xm" in (urlparse(g.url).hostname or "")]

def find_chart(ctx, Error):
    """หาแท็บ XM ที่เปิดกราฟ SYMBOL อยู่"""
    for g in xm_pages(ctx):
        try:
            if SYMBOL in str(g.evaluate(JS_READY)).upper():
                return g
        except Error:   # แท็บกำลังโหลดหรือเพิ่งถูกปิด
            pass

def slot():
    """รอบ 5 นาทีตามนาฬิกา (เผื่อ 8 วินาทีให้แท่งใหม่ขึ้นบนกราฟ)"""
    return int((time.time() - 8) // 300)

def main():
    from playwright.sync_api import sync_playwright, Error
    print("กำลังต่อกับ Brave... หน้าต่างนี้อ่านและวาดเส้นเท่านั้น ไม่กดซื้อขาย (กด Ctrl+C เพื่อหยุด)")
    with sync_playwright() as p:
        browser = connect(p, Error)
        ctx = browser.contexts[0]
        print("จับหน้าต่าง Brave ได้แล้ว")
        told, done, pause, once = None, None, 0, "--once" in sys.argv
        shown = None   # กราฟที่วาดเส้นไว้ล่าสุด
        try:
            arrange(browser, (xm_pages(ctx) or ctx.pages)[0])
            print("จัดหน้าต่างแล้ว: Brave ซ้าย 3/4, start ขวา 1/4")
        except (Error, RuntimeError, OSError, IndexError, StopIteration) as e:   # จัดไม่ได้ก็ยังอ่านกราฟต่อได้
            print("จัดหน้าต่างไม่สำเร็จ:", (str(e).splitlines() or [""])[0])
        while True:
            if not browser.is_connected() or not ctx.pages:
                print("หน้าต่าง Brave ถูกปิด จบการทำงาน"); return
            try:
                ctx.pages[0].wait_for_timeout(pause)
                pause = 2000
                page = find_chart(ctx, Error)
                frame = page and page.evaluate(JS_FRAME)
                if frame and frame != shown:   # เปลี่ยนไปดูกราฟอีกอัน ให้วาดใหม่ทันที
                    shown, done = frame, None
                now = slot()
                if not page:
                    if told != now:   # เตือนทุก 5 นาทีจนกว่ากราฟจะขึ้น
                        print(f"{datetime.now():%H:%M:%S} รอกราฟ {SYMBOL}: ให้ล็อกอินและเปิดกราฟ {SYMBOL} ในหน้าต่าง Brave")
                        told = now
                elif done != now:   # ขึ้นรอบ 5 นาทีใหม่
                    last = cycle(page, now)
                    done = now
                    if last < now * 300 - 300:
                        print("หมายเหตุ: ยังไม่มีแท่ง 5 นาทีใหม่ ตลาดอาจปิดหรือกราฟค้าง")
                    print(f"อัปเดตครั้งถัดไป {datetime.fromtimestamp((slot() + 1) * 300):%H:%M}")
                    if once:
                        return
            except (Error, RuntimeError) as e:
                if "has been closed" in str(e):   # แท็บถูกปิด วนไปเช็กว่ายังมีแท็บอื่นไหม
                    pause = 0
                    continue
                print("รอบนี้ข้าม:", str(e).splitlines()[0])
                pause = 10000

if __name__ == "__main__":
    try:
        open_brave() if "--open" in sys.argv else main()
    except KeyboardInterrupt:
        print("\nหยุดแล้ว")
