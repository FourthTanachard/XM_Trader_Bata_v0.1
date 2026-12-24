"""วัดว่าเครื่องมือแต่ละอย่างช่วยทำนายได้จริงแค่ไหน ตาม PLAN_TOOLS.md (ไม่ส่งคำสั่งซื้อขาย)
py tools.py   วัดด้วยปี 2021-2024 แล้วบันทึกน้ำหนักลง tool_weights.json"""
import json, math, random, sys
from pathlib import Path
import lowfreq as L
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backtest import pivots            # ใช้สูตรเดียวกับโปรแกรมหลัก
from xm_reader import fractals

HERE = Path(__file__).resolve().parent
NAMES = ["ema50", "supertrend", "rsi14", "donchian", "fractal", "trendline", "sup_res", "fib"]
KEYS = [f"{tf} {n}" for tf in ("H1", "H4") for n in NAMES]
HOLD = 24

def readings(b):
    """ทิศของเครื่องมือทั้ง 8 ที่แต่ละแท่งปิด ใช้เฉพาะแท่งที่ปิดแล้ว b = [(t,o,h,l,c), ...]"""
    at = {x[0]: i for i, x in enumerate(b)}
    fh, fl = ([(at[t], p) for t, p in v] for v in fractals(b))
    ph, pl = pivots(b)
    e = b[0][4]
    a10 = a14 = b[0][2] - b[0][3]
    mid = (b[0][2] + b[0][3]) / 2
    up, dn, d, ru, rd = mid + 3 * a10, mid - 3 * a10, 1, 0.0, 0.0
    out, nh, nl = [None], 0, 0
    for i in range(1, len(b)):
        pc, (_, _, h, l, c) = b[i-1][4], b[i][:5]
        tr = max(h, pc) - min(l, pc)
        a10 += (tr - a10) / 10
        a14 += (tr - a14) / 14
        e += 2 / 51 * (c - e)
        mid = (h + l) / 2
        u, w = mid + 3 * a10, mid - 3 * a10
        u = u if (u < up or pc > up) else up
        w = w if (w > dn or pc < dn) else dn
        d = 1 if c > up else -1 if c < dn else d
        up, dn = u, w
        ru += (max(c - pc, 0) - ru) / 14
        rd += (max(pc - c, 0) - rd) / 14
        rsi = 100 * ru / (ru + rd) if ru + rd else 50
        while nh < len(fh) and fh[nh][0] <= i - 2: nh += 1     # Fractal ยืนยันหลัง 2 แท่ง
        while nl < len(fl) and fl[nl][0] <= i - 2: nl += 1
        if i < 60 or nh < 2 or nl < 2:
            out.append(None)
            continue
        line = lambda p, q: q[1] + (q[1] - p[1]) / (q[0] - p[0]) * (i - q[0])
        H, G = fh[nh-2:nh], fl[nl-2:nl]
        tl = int(G[1][1] > G[0][1] and c > line(*G)) - int(H[1][1] < H[0][1] and c < line(*H))
        rng = range(max(3, i - 196), i - 2)                     # pivot ยืนยันหลัง 3 แท่ง
        res = min((b[j][2] for j in rng if ph[j] and b[j][2] > c), default=1e9)
        sup = max((b[j][3] for j in rng if pl[j] and b[j][3] < c), default=-1e9)
        seg = b[i-59:i+1]
        t = max(range(60), key=lambda j: seg[j][2])
        o = min(range(60), key=lambda j: seg[j][3])
        span = seg[t][2] - seg[o][3]
        back = ((seg[t][2] - c) if o < t else (c - seg[o][3])) / span
        out.append((1 if c > e else -1, d, 1 if rsi < 30 else -1 if rsi > 70 else 0,
                    1 if c > max(x[2] for x in b[i-20:i]) else -1 if c < min(x[3] for x in b[i-20:i]) else 0,
                    1 if c > H[1][1] else -1 if c < G[1][1] else 0, tl,
                    int(c - sup <= 0.5 * a14) - int(res - c <= 0.5 * a14),
                    (1 if o < t else -1) if 0.382 <= back <= 0.618 else 0))
    return out

def table(h1):
    """ทุก H1 ที่ปิด: (ดัชนี, เวลาเข้า, สัญญาณ 16 ตัว, ATR H4, เป็นจุดปิด H4 ไหม)"""
    D = L.Data(h1)
    r1 = readings(h1)
    r4 = readings([(x[0] * 14400, *x[1:5]) for x in D.h4])
    rows, j = [], None
    for i in range(len(h1) - 1):
        if i in D.end4:
            j = D.end4[i]
        if j is not None and r1[i] and r4[j] and not D.block[i]:
            rows.append((i, h1[i+1][0], r1[i] + r4[j], D.atr[j], i in D.end4))
    return rows

def outcome(h1, row):
    i, t, _, atr, _ = row
    if i + HOLD >= len(h1) or h1[i+HOLD][0] - t > 6 * 86400:
        return None
    return (h1[i+HOLD][4] - h1[i+1][1]) / atr

def measure(data):
    """data = [(เวลา, สัญญาณ, ผล)] -> [(m, se, n)] ต่อเครื่องมือ"""
    mean = sum(x[2] for x in data) / len(data)
    out = []
    for k in range(len(KEYS)):
        g = {}
        for t, s, r in data:
            # H4 เปลี่ยนค่าทุก 4 ชม. ใช้ทุกแท่ง H1 ได้ เพราะ se จัดกลุ่มเป็นก้อน 2 สัปดาห์
            if s[k]:
                q = g.setdefault(t // (14 * 86400), [0.0, 0])
                q[0] += s[k] * (r - mean); q[1] += 1
        n, G = sum(q[1] for q in g.values()), len(g)
        m = sum(q[0] for q in g.values()) / n
        se = math.sqrt(G / (G - 1) * sum((q[0] - m * q[1]) ** 2 for q in g.values())) / n
        out.append((m, se, n))
    return out

def weigh(ms):
    tau2 = max(0.0, sum(m * m for m, _, _ in ms) / len(ms) - sum(s * s for _, s, _ in ms) / len(ms))
    return [max(0.0, m) * tau2 / (tau2 + s * s) for m, s, _ in ms], tau2

def score(w, sig):
    on = sum(1 for s in sig if s)
    return sum(a * s for a, s in zip(w, sig)) / on if on else 0.0

def picks(h1, rows, w, lo, hi):
    """[(ทิศ, การเปลี่ยนราคา/ATR, สเปรด/ATR)] ไม่ซ้อนไม้"""
    out, free = [], 0
    for row in rows:
        i, t, sig, atr, close4 = row
        if not close4 or i < free or not lo <= t < hi:
            continue
        r, cost, s = outcome(h1, row), h1[i][4] * L.SPREAD_PCT / atr, score(w, sig)
        if r is None or abs(s) <= cost:
            continue
        out.append((1 if s > 0 else -1, r, cost))
        free = i + HOLD
    return out

def brief(t):
    v = [k * r - c for k, r, c in t]
    n = len(v)
    if n < 2:
        return n, 0.0, 0.0
    a = sum(v) / n
    return n, a, 1.96 * math.sqrt(sum((x - a) ** 2 for x in v) / (n - 1) / n)

def main():
    h1 = L.load(L.EXAM)
    assert h1[-1][0] < L.EXAM
    rows = table(h1)
    cut = len(h1) // 2      # ตรวจ look-ahead: ตัดอนาคตทิ้งแล้วค่าต้องเหมือนเดิม
    a = {x[0]: x[2:4] for x in table(h1[:cut])}
    b = {x[0]: x[2:4] for x in rows if x[0] < cut - 8}
    assert b and all(a[i] == v for i, v in b.items())
    print("look-ahead check: OK", len(b))
    data = lambda lo, hi: [(r[1], r[2], y) for r in rows if lo <= r[1] and r[1] + 6 * 86400 < hi
                           for y in [outcome(h1, r)] if y is not None]
    ms = measure(data(0, L.EXAM))
    w, tau2 = weigh(ms)
    pv = [math.erfc(abs(m / s) / math.sqrt(2)) for m, s, _ in ms]
    adj, run = [0] * len(pv), 0.0
    for rank, k in enumerate(sorted(range(len(pv)), key=pv.__getitem__)):
        run = max(run, min(1.0, pv[k] * (len(pv) - rank)))
        adj[k] = run
    print(f"tau2 {tau2:.6f}   mean se2 {sum(s*s for _, s, _ in ms)/len(ms):.6f}")
    print(f"{'tool':<15}{'n':>7}{'m':>9}{'±95%':>8}{'t':>7}{'p':>7}{'Holm':>7}{'weight':>9}")
    for k, (m, s, n) in enumerate(ms):
        print(f"{KEYS[k]:<15}{n:>7}{m:>+9.3f}{1.96*s:>8.3f}{m/s:>+7.2f}{pv[k]:>7.3f}{adj[k]:>7.2f}{w[k]:>9.4f}")
    wf, eq, eqw = [], [], [1.0] * len(KEYS)
    for y in (2023, 2024):
        wy, ty = weigh(measure(data(0, L.ts(y))))
        p, q = picks(h1, rows, wy, L.ts(y), L.ts(y + 1)), picks(h1, rows, eqw, L.ts(y), L.ts(y + 1))
        wf += p; eq += q
        print(f"{y}: tau2 {ty:.6f} nonzero weights {sum(x > 0 for x in wy)}  weighted n={brief(p)[0]} avg={brief(p)[1]:+.3f}±{brief(p)[2]:.3f}"
              f"  equal n={brief(q)[0]} avg={brief(q)[1]:+.3f}±{brief(q)[2]:.3f}")
    ok = False
    for name, t in (("weighted", wf), ("equal", eq)):
        n, avg, err = brief(t)
        if n < 2:
            print(name, "no trades"); continue
        c = []
        for i in range(1000):
            R = random.Random(i)
            c.append(brief([(R.choice((1, -1)), r, x) for _, r, x in t])[1])
        beat = sum(v < avg for v in c) / 10
        print(f"walk-forward {name:<9} n={n} avg={avg:+.3f} ±{err:.3f} ATR, BUY {sum(k > 0 for k, _, _ in t)}, beats {beat:.1f}% of coins")
        if name == "weighted":
            ok = avg - err > 0 and beat > 95
    print("RESULT:", "PASS" if ok else "FAIL")
    (HERE / "tool_weights.json").write_text(json.dumps(dict(passed=ok, tau2=tau2, tools={
        KEYS[k]: dict(m=ms[k][0], se=ms[k][1], n=ms[k][2], w=w[k]) for k in range(len(KEYS))}), indent=1))

if __name__ == "__main__":
    main()
