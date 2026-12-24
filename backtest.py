"""ทดสอบกฎ BUY/SELL ของ xm_reader.py กับราคาย้อนหลัง ใช้ Python เปล่าๆ ไม่ต้องติดตั้งอะไรเพิ่ม
ตัวอย่าง:  py backtest.py            py backtest.py --spread 1.5   (สเปรด 1.5 เท่า)"""
import argparse, csv, random
from bisect import bisect_right
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
RISK_PCT, SL_ATR, RR, MIN_SCORE, MAX_SPREAD_ATR = 0.5, 1.5, 1.5, 3, 0.15  # ต้องตรงกับ xm_reader.py
SPREAD_PCT = 0.51 / 3605     # สเปรด XM ที่เห็น 23 ธ.ค. 2026 คิดเป็นสัดส่วนของราคา

def load(tf):
    with (HERE / "history" / f"XAUUSD_{tf}.csv").open(encoding="utf-8-sig", newline="") as f:
        return [(int(r[0]), *map(float, r[1:5])) for r in list(csv.reader(f))[1:]]

def states(b):
    """สภาพเทรนด์ (EMA 50 + SuperTrend 10,3) และ ATR 14 ของทุกแท่ง ใช้ข้อมูลถึงแท่งนั้นเท่านั้น"""
    e, k = b[0][4], 2 / 51
    a10 = a14 = b[0][2] - b[0][3]
    mid = (b[0][2] + b[0][3]) / 2
    up, dn, d, st, at = mid + 3 * a10, mid - 3 * a10, 1, [0], [a14]
    for p, x in zip(b, b[1:]):
        pc, c = p[4], x[4]
        tr = max(x[2], pc) - min(x[3], pc)
        a10 += (tr - a10) / 10
        a14 += (tr - a14) / 14
        e += k * (c - e)
        mid = (x[2] + x[3]) / 2
        u, l = mid + 3 * a10, mid - 3 * a10
        u = u if (u < up or pc > up) else up
        l = l if (l > dn or pc < dn) else dn
        d = 1 if c > up else -1 if c < dn else d
        up, dn = u, l
        st.append(1 if c > e and d > 0 else -1 if c < e and d < 0 else 0)
        at.append(a14)
    return st, at

def pivots(b, w=3):
    hi = [w <= i < len(b) - w and b[i][2] == max(x[2] for x in b[i-w:i+w+1]) for i in range(len(b))]
    lo = [w <= i < len(b) - w and b[i][3] == min(x[3] for x in b[i-w:i+w+1]) for i in range(len(b))]
    return hi, lo

class Market:
    def __init__(s):
        s.m5, s.m15, s.h1 = load("M5"), load("M15"), load("H1")
        s.s5, _ = states(s.m5)
        s.s15, s.a15 = states(s.m15)
        s.s60, _ = states(s.h1)
        s.hi, s.lo = pivots(s.m15)
        s.t15, s.t60 = [x[0] + 900 for x in s.m15], [x[0] + 3600 for x in s.h1]  # เวลาปิดแท่ง

    def look(s, i):
        """สิ่งที่โปรแกรมเห็นตอนแท่ง M5 ที่ i ปิด: (คะแนน, แนวต้าน, แนวรับ, ATR M15)"""
        now, price = s.m5[i][0] + 300, s.m5[i][4]
        a, h = bisect_right(s.t15, now) - 1, bisect_right(s.t60, now) - 1
        score = 2 * s.s60[h] + 2 * s.s15[a] + s.s5[i]
        if abs(score) < MIN_SCORE:
            return score, None, None, s.a15[a]
        rng = range(max(0, a - 199) + 3, a - 2)
        res = min((s.m15[j][2] for j in rng if s.hi[j] and s.m15[j][2] > price), default=None)
        sup = max((s.m15[j][3] for j in rng if s.lo[j] and s.m15[j][3] < price), default=None)
        return score, res, sup, s.a15[a]

def run(m, spread_mult=1.0, slip=0.0, coin=None, start=1200):
    out, i, n = [], start, len(m.m5)
    while i < n - 1:
        score, res, sup, atr = m.look(i)
        bid = m.m5[i][4]
        sp = bid * SPREAD_PCT * spread_mult
        ask, k = bid + sp, (1 if score > 0 else -1)
        if (abs(score) < MIN_SCORE or sp > atr * MAX_SPREAD_ATR
                or (k > 0 and res and res - ask < 0.5 * atr) or (k < 0 and sup and bid - sup < 0.5 * atr)):
            i += 1
            continue
        if coin:
            k = coin.choice((1, -1))
        entry, dist = (ask if k > 0 else bid), SL_ATR * atr
        sl, tp, fill = entry - k * dist, entry + k * dist * RR, entry + k * slip
        j, r = i + 1, None
        while j < n and r is None:
            o, h, l = (x + (0 if k > 0 else sp) for x in m.m5[j][1:4])   # SELL ปิดที่ ask
            if (o <= sl) if k > 0 else (o >= sl):   r = (o - fill) * k / dist - slip / dist   # เปิดกระโดดข้าม SL
            elif (l <= sl) if k > 0 else (h >= sl): r = (sl - fill) * k / dist - slip / dist
            elif (h >= tp) if k > 0 else (l <= tp): r = (tp - fill) * k / dist
            else: j += 1
        if r is None:
            break
        out.append((m.m5[i][0], k, r))
        i = j
    return out

def stats(t):
    win = [x[2] for x in t if x[2] > 0]
    loss = -sum(x[2] for x in t if x[2] <= 0)
    eq = peak = 1.0
    dd = 0.0
    for x in t:
        eq *= 1 + x[2] * RISK_PCT / 100
        peak = max(peak, eq)
        dd = max(dd, 1 - eq / peak)
    n = len(t)
    avg = sum(x[2] for x in t) / n
    sd = (sum((x[2] - avg) ** 2 for x in t) / n) ** 0.5
    return dict(n=n, win=100 * len(win) / n, pf=sum(win) / loss if loss else float("inf"), avg=avg,
                err=1.96 * sd / n ** 0.5, ret=100 * (eq - 1), dd=100 * dd)

def line(name, t):
    if not t:
        print(f"{name:<22} ไม่มีไม้"); return
    s = stats(t)
    print(f"{name:<22} {s['n']:>6} {s['win']:>7.1f}% {s['pf']:>6.2f} {s['avg']:>+8.3f} ±{s['err']:.3f} {s['ret']:>+8.1f}% {s['dd']:>7.1f}%")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spread", type=float, default=1.0, help="ตัวคูณสเปรด")
    ap.add_argument("--slip", type=float, default=0.0, help="slippage เป็นดอลลาร์ต่อครั้ง")
    a = ap.parse_args()
    print("กำลังโหลดข้อมูล...")
    m = Market()
    t = run(m, a.spread, a.slip)
    print(f"\nสเปรด x{a.spread:g}  slippage ${a.slip:g}  เสี่ยง {RISK_PCT}% ต่อไม้   (R = จำนวนเท่าของเงินที่เสี่ยง)")
    print(f"{'ช่วง':<22} {'ไม้':>6} {'ชนะ':>8} {'PF':>6} {'เฉลี่ย R ต่อไม้':>16} {'ผลรวม':>9} {'ถอยสุด':>8}")
    line("ทั้งหมด", t)
    yr = lambda x: datetime.fromtimestamp(x[0], timezone.utc).year
    for y in sorted({yr(x) for x in t}):
        line(f"  ปี {y}", [x for x in t if yr(x) == y])
    line("  เฉพาะ BUY", [x for x in t if x[1] > 0])
    line("  เฉพาะ SELL", [x for x in t if x[1] < 0])
    line("เทียบ: โยนเหรียญ", run(m, a.spread, a.slip, random.Random(1)))
    if t:
        s = stats(t)
        print("\nสรุป:", "มีแววได้เปรียบ ต้องทดสอบต่อบนบัญชีทดลอง" if s["avg"] - s["err"] > 0 else
              "ขาดทุนอย่างมีนัยสำคัญ อย่าใช้กฎนี้เทรด" if s["avg"] + s["err"] < 0 else "ยังไม่พบว่าได้เปรียบ")

if __name__ == "__main__":
    main()
