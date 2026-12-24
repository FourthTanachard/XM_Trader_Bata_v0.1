"""ทดสอบกฎเทรดน้อยตาม PLAN.md (จำลองย้อนหลังเท่านั้น ไม่มีการส่งคำสั่งซื้อขาย)
py lowfreq.py train   เลือกด้วยปี 2021-2024
py lowfreq.py dry     ซ้อมโค้ดข้อสอบด้วยปี 2024 (ไม่แตะข้อสอบจริง)
py lowfreq.py exam    สอบปี 2025-2026 ได้ครั้งเดียว"""
import csv, json, random, sys
from datetime import datetime, timezone
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
CSV = HERE.parent / "history" / "XAUUSD_H1.csv"
SPREAD_PCT, RISK = 0.51 / 3605, 0.005
ts = lambda y: int(datetime(y, 1, 1, tzinfo=timezone.utc).timestamp())
EXAM = ts(2025)
COSTS = [("x1", 1.0, 0.0), ("x1.5", 1.5, 0.0), ("x1.5+$0.1", 1.5, 0.1)]
GRID = {"A": [dict(N=n, K=k) for n, k in product((20, 40, 60), (2, 3, 4))],
        "B": [dict(L=l, T=t, H=h) for l, t, h in product((100, 200), (5, 10), (6, 18))],
        "C": [dict(Q=q, F=f, G=g) for q, f, g in product((0.35, 0.5), (0.5, 1), (1.5, 3))]}

def load(end):
    out = []
    with CSV.open(encoding="utf-8-sig", newline="") as f:
        next(f)
        for r in csv.reader(f):
            if int(r[0]) >= end:
                break               # ไม่อ่านราคาหลังวันตัดเลย
            out.append((int(r[0]), *map(float, r[1:5])))
    return out

class Data:
    def __init__(s, h1):
        s.h1, s.h4, s.end4 = h1, [], {}       # end4[ดัชนี H1 สุดท้ายของ H4] = ดัชนี H4
        s.block, last = [False] * len(h1), 0
        for i, (t, o, h, l, c) in enumerate(h1):
            if i and t - h1[i-1][0] > 80 * 3600:
                last = t + 60 * 4 * 3600
            s.block[i] = t < last
            b = t // 14400
            if s.h4 and s.h4[-1][0] == b:
                x = s.h4[-1]
                x[2], x[3], x[4], x[5] = max(x[2], h), min(x[3], l), c, i
            else:
                s.h4.append([b, o, h, l, c, i])
        # H4 สุดท้ายอาจยังไม่ปิด จึงไม่ใช้
        s.end4 = {x[5]: j for j, x in enumerate(s.h4[:-1])}
        a = s.h4[0][2] - s.h4[0][3]
        s.atr = [a]
        for p, x in zip(s.h4, s.h4[1:]):
            a += (max(x[2], p[4]) - min(x[3], p[4]) - a) / 14
            s.atr.append(a)
        s.cache = {}

    def signals(s, fam, p):
        """{ดัชนี H1 ที่เข้า: (ทิศ, ระยะ SL)} คิดจากแท่งที่ปิดก่อนหน้าเท่านั้น"""
        key = fam + json.dumps(p)
        if key in s.cache:
            return s.cache[key]
        out, b = {}, s.h4
        if fam == "A":
            n = p["N"]
            for j in range(max(n, 60), len(b) - 1):
                k = 1 if b[j][4] > max(x[2] for x in b[j-n:j]) else -1 if b[j][4] < min(x[3] for x in b[j-n:j]) else 0
                if k:
                    out[b[j][5] + 1] = (k, p["K"] * s.atr[j])
        elif fam == "B":
            e, up, dn = b[0][4], 0.0, 0.0
            for j in range(1, len(b) - 1):
                c, d = b[j][4], b[j][4] - b[j-1][4]
                e += 2 / (p["L"] + 1) * (c - e)
                up += (max(d, 0) - up) / 2
                dn += (max(-d, 0) - dn) / 2
                r = 100 * up / (up + dn) if up + dn else 50
                k = 1 if c > e and r < p["T"] else -1 if c < e and r > 100 - p["T"] else 0
                if k and j >= 200:
                    out[b[j][5] + 1] = (k, 2.5 * s.atr[j])
        else:
            days = {}
            for i, x in enumerate(s.h1):
                days.setdefault(x[0] // 86400, []).append(i)
            hist = []
            for d, ix in sorted(days.items()):
                hr = lambda i: s.h1[i][0] % 86400 // 3600
                asia = [i for i in ix if hr(i) < 7]
                if len(asia) >= 6 and len(hist) >= 20:
                    hi, lo = max(s.h1[i][2] for i in asia), min(s.h1[i][3] for i in asia)
                    if 0 < hi - lo < p["Q"] * sum(hist[-20:]) / 20:
                        for i in ix:
                            c = s.h1[i][4]
                            if 7 <= hr(i) < 14 and not lo <= c <= hi:
                                if i + 1 < len(s.h1) and s.h1[i+1][0] == s.h1[i][0] + 3600:
                                    out[i+1] = (1 if c > hi else -1, p["F"] * (hi - lo))
                                break
                if len(ix) >= 12:       # ข้ามเศษวันอาทิตย์
                    hist.append(max(s.h1[i][2] for i in ix) - min(s.h1[i][3] for i in ix))
        s.cache[key] = out
        return out

def run(D, fam, p, mult=1.0, slip=0.0, start=0, coin=None):
    """คืนรายการ (เวลาเข้า, ทิศ, R, R ลอยตัวแย่สุด, คืนที่ถือ, กำไร $/ออนซ์)"""
    b, sig, out, free = D.h1, D.signals(fam, p), [], 0
    for e in sorted(sig):
        if e < free or b[e][0] < start or D.block[e] or b[e][0] - b[e-1][0] > 80 * 3600:
            continue
        k, dist = sig[e]
        if coin:
            k = coin.choice((1, -1))
        sp = b[e][1] * SPREAD_PCT * mult
        entry = b[e][1] + (sp if k > 0 else 0)
        sl, tp = entry - k * dist, entry + k * dist * p["G"] if fam == "C" else None
        best, px, mae, h4n, j = entry, None, 0.0, 0, e
        while px is None:
            t, o, h, l, c = b[j]
            q = 0 if k > 0 else sp          # SELL ปิดที่ ask
            o, h, l, c = o + q, h + q, l + q, c + q
            if j > e and (t - b[j-1][0] > 80 * 3600):
                px = b[j-1][4] + q - k * slip; j -= 1; break
            if j > e and ((fam == "C" and t % 86400 >= 20 * 3600) or (fam == "C" and t // 86400 != b[e][0] // 86400)
                          or (fam == "B" and h4n >= p["H"])):
                # ช่องว่างข้าม SL ก็ได้ราคาเปิดเช่นกัน
                px = o - k * slip; break
            if (o - sl) * k <= 0:
                px = o - k * slip; break
            worst = l if k > 0 else h
            if (worst - sl) * k <= 0:
                px = sl - k * slip; break
            if tp and ((h if k > 0 else l) - tp) * k >= 0:
                px = tp; break
            mae = min(mae, (worst - entry) * k / dist)
            best = max(best, h) if k > 0 else min(best, l)
            if j in D.end4:
                h4n += 1
                if fam == "A":
                    ns = best - k * p["K"] * D.atr[D.end4[j]]
                    sl = max(sl, ns) if k > 0 else min(sl, ns)
            if j + 1 >= len(b):
                px = c - k * slip; break
            j += 1
        pnl = (px - entry) * k - slip
        r = pnl / dist
        nights = (b[j][0] - 22 * 3600) // 86400 - (b[e][0] - 22 * 3600) // 86400
        out.append((b[e][0], k, r, min(mae, r), nights, pnl))
        free = j + 1 if fam != "B" else j     # ออกที่ราคาเปิดแท่ง j ได้ จึงเข้าใหม่แท่งนั้นได้
        free = max(free, e + 1)
    return out

def stats(t):
    n = len(t)
    if n < 2:
        return dict(n=n, win=0, pf=0, avg=0, err=9, t=0, ret=0, dd=0, nights=0)
    rs = [x[2] for x in t]
    avg = sum(rs) / n
    sd = (sum((r - avg) ** 2 for r in rs) / (n - 1)) ** 0.5
    loss = -sum(r for r in rs if r <= 0)
    eq = peak = 1.0
    dd = 0.0
    for x in t:
        dd = max(dd, 1 - eq * (1 + x[3] * RISK) / peak)
        eq *= 1 + x[2] * RISK
        peak = max(peak, eq)
        dd = max(dd, 1 - eq / peak)
    return dict(n=n, win=100 * sum(r > 0 for r in rs) / n, pf=sum(r for r in rs if r > 0) / loss if loss else 99,
                avg=avg, err=1.96 * sd / n ** 0.5, t=avg / (sd / n ** 0.5), ret=100 * (eq - 1), dd=100 * dd,
                nights=sum(x[4] for x in t) / n)

year = lambda x: datetime.fromtimestamp(x[0], timezone.utc).year

def show(name, s):
    print(f"{name:<34}{s['n']:>5}{s['win']:>7.1f}%{s['pf']:>6.2f}{s['avg']:>+8.3f} ±{s['err']:.3f}{s['t']:>+7.2f}{s['ret']:>+8.1f}%{s['dd']:>6.1f}%{s['nights']:>6.1f}")

def head():
    print(f"{'':<34}{'n':>5}{'win':>8}{'PF':>6}{'avgR':>8}  95%   {'t':>7}{'ret':>9}{'DD':>7}{'night':>6}")

def hold(D, start):
    b = [x for x in D.h1 if x[0] >= start]
    e = b[0][1] * (1 + SPREAD_PCT)
    peak, dd = e, 0.0
    for x in b:
        dd = max(dd, 1 - x[3] / peak)
        peak = max(peak, x[2])
    return 100 * (b[-1][4] / e - 1), 100 * dd

def coins(D, fam, p, start, n):
    return sorted(stats(run(D, fam, p, start=start, coin=random.Random(i)))["avg"] for i in range(n))

def train():
    D = Data(load(EXAM))
    assert D.h1[-1][0] < EXAM
    # ตรวจ look-ahead: ตัดข้อมูลครึ่งหลังทิ้ง สัญญาณครึ่งแรกต้องเหมือนเดิม
    cut = len(D.h1) // 2
    S = Data(D.h1[:cut])
    for f, ps in GRID.items():
        for p in ps:
            a, z = S.signals(f, p), D.signals(f, p)
            assert {i: v for i, v in z.items() if i < cut - 30} == {i: v for i, v in a.items() if i < cut - 30}, (f, p)
    print("look-ahead check: OK\n")
    head()
    rows = []
    for f, ps in GRID.items():
        for p in ps:
            t = run(D, f, p)
            s, w = stats(t), stats(run(D, f, p, 1.5, 0.1))
            ys = [sum(x[2] for x in t if year(x) == y) for y in range(2021, 2025)]
            rows.append(dict(fam=f, p=p, s=s, w=w["avg"], ys=ys))
            show(f + " " + " ".join(f"{k}={v}" for k, v in p.items()), s)
            print(f"{'':>10}worst-cost avgR {w['avg']:+.3f}   R by year {' '.join(f'{y:+.1f}' for y in ys)}")
    size = [r for r in rows if 100 <= r["s"]["n"] <= 600]
    fam_ok = {f: sum(r["s"]["avg"] > 0 for r in rows if r["fam"] == f) * 2 >= len(GRID[f]) for f in GRID}
    ok = [r for r in size if r["w"] > 0 and sum(y > 0 for y in r["ys"]) >= 3 and fam_ok[r["fam"]]]
    print(f"\nconfigs tested {len(rows)}, sized 100-600 trades {len(size)}, qualified {len(ok)}, family plateau {fam_ok}")
    x = max(ok or size, key=lambda r: r["s"]["t"])
    print("SELECTED", x["fam"], x["p"], "qualified" if ok else "NOT QUALIFIED")
    c = coins(D, x["fam"], x["p"], 0, 1000)
    print(f"coin avgR median {c[500]:+.3f} p95 {c[950]:+.3f}; selected beats {sum(v < x['s']['avg'] for v in c) / 10:.1f}% of coins")
    h = hold(D, 0)
    print(f"buy&hold 2021-2024 {h[0]:+.1f}% DD {h[1]:.1f}%")
    (HERE / "selected.json").write_text(json.dumps(dict(fam=x["fam"], p=x["p"], qualified=bool(ok))))

def exam(start, end):
    sel = json.loads((HERE / "selected.json").read_text())
    f, p = sel["fam"], sel["p"]
    D = Data(load(end))
    print("rule", f, p, "qualified in train:", sel["qualified"])
    head()
    res = {}
    for name, m, sl in COSTS:
        res[name] = run(D, f, p, m, sl, start)
        show("cost " + name, stats(res[name]))
    t = res["x1"]
    for y in sorted({year(x) for x in t}):
        show(f"  year {y}", stats([x for x in t if year(x) == y]))
    show("  BUY only", stats([x for x in t if x[1] > 0]))
    show("  SELL only", stats([x for x in t if x[1] < 0]))
    s, w = stats(t), stats(res["x1.5+$0.1"])
    c = coins(D, f, p, start, 1000)
    beat = sum(v < s["avg"] for v in c) / 10
    h = hold(D, start)
    print(f"coin 1000 runs: avgR median {c[500]:+.3f}, p5 {c[50]:+.3f}, p95 {c[950]:+.3f}; rule beats {beat:.1f}%")
    print(f"buy&hold {h[0]:+.1f}% DD {h[1]:.1f}% ratio {h[0]/h[1]:.2f}  | rule ratio {s['ret']/s['dd'] if s['dd'] else 0:.2f}")
    print(f"total $/oz {sum(x[5] for x in t):+.1f}, total nights {sum(x[4] for x in t)}")
    checks = [("1 CI lower > 0", s["avg"] - s["err"] > 0), ("2 worst cost avgR > 0", w["avg"] > 0),
              ("3 beats 95% of coins", s["avg"] > c[950]), ("4 ret/DD >= buy&hold", s["dd"] > 0 and s["ret"] / s["dd"] >= h[0] / h[1])]
    for n, v in checks:
        print("PASS" if v else "FAIL", n)
    print("RESULT:", "PASS" if all(v for _, v in checks) else "FAIL")

if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "train":
        if (HERE / "EXAM_USED.txt").exists():
            sys.exit("สอบไปแล้ว ห้ามเลือกใหม่")
        train()
    elif mode == "dry":
        exam(ts(2024), EXAM)
    elif mode == "exam":
        lock = HERE / "EXAM_USED.txt"
        if lock.exists():
            sys.exit("ข้อสอบถูกใช้ไปแล้ว ห้ามสอบซ้ำ")
        lock.write_text(datetime.now().isoformat() + " " + (HERE / "selected.json").read_text())
        exam(EXAM, ts(2030))
    else:
        print(__doc__)
