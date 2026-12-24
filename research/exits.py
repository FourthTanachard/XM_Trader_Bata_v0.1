"""เทียบวิธีปิดไม้ของ trader.py โดยคงวิธีเปิดไม้และการทบไว้ตามเดิม   รัน: venv\\Scripts\\python research\\exits.py

จำลอง: ทุกแท่ง M5 ที่ปิด -> ปิดไม้ตามกฎ -> เปิดเพิ่มให้ครบ 10 (มีสัญญาณ) หรือ 5 (ไม่มีสัญญาณ), SL 2.5 ATR M15,
แพ้ 1 ไม้ = ไม้ถัดไป 1 ไม้ใหญ่ 2 เท่า, หยุดเปิดเมื่อวันนั้นลด 10%
ต่างจากของจริง: เปิดทุกไม้ที่ราคาปิดแท่ง (จริงทยอยเปิดใน 5 นาที), ขนาดไม้คิดจากทุนคงที่ไม่ทบต้นและไม่ปัดเป็นจำนวนเต็ม,
ไม่มีเวลาข่าวและ swap

เกณฑ์ (เขียนก่อนรันผล): เลือกจากปี 2021-2024 เท่านั้น แบบที่ผลรวมที่สเปรด x1.5 สูงสุด
จะนำไปใช้เมื่อ 1) ผลต่างรายสัปดาห์เทียบกฎเดิมในปี 2021-2024 มีขอบล่าง 95% > 0 (ปรับตามจำนวนแบบด้วย Bonferroni)
              2) ปี 2025-2026 ดีกว่ากฎเดิมด้วย   (ช่วงนี้เคยใช้สอบกฎอื่นแล้ว จึงไม่ใช่ข้อมูลปิดตา)"""
import sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import NormalDist, mean, stdev
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import backtest as bt

EQ, RISK, SL_ATR, DAILY = 10000.0, 0.002, 2.5, 0.10
SPLIT = int(datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp())
OLD = dict(rev=-3, weak=0)      # ปิดเมื่อคะแนนฝั่งเรา <= rev หรือมีกำไรและคะแนน <= weak
RULES = {
    "เดิม": OLD,
    "กลับข้างอย่างเดียว": dict(rev=-3),
    "คะแนน<=-1": dict(rev=-1, weak=0),
    "คะแนน<=0": dict(rev=0),
    "คะแนน<=2": dict(rev=2),
    "เดิม+TP 0.5R": dict(OLD, tp=0.5),
    "เดิม+TP 1R": dict(OLD, tp=1),
    "เดิม+TP 1.5R": dict(OLD, tp=1.5),
    "เดิม+TP 2R": dict(OLD, tp=2),
    "เดิม+TP 3R": dict(OLD, tp=3),
    "เดิม+ตาม 0.6R": dict(OLD, trail=0.6),
    "เดิม+ตาม 1R": dict(OLD, trail=1),
    "กลับข้าง+ตาม 1R": dict(rev=-3, trail=1),
    "กลับข้าง+ตาม 1.6R": dict(rev=-3, trail=1.6),
    "เดิม+ทุนที่ 1R": dict(OLD, be=1),
    "กลับข้าง+ทุนที่ 1R": dict(rev=-3, be=1),
}

def signals(m):
    """(คะแนน, ฝั่งสัญญาณ, ฝั่งที่เอน, ATR) ของทุกแท่ง M5"""
    out, e = [], m.m5[0][4]
    for i, x in enumerate(m.m5):
        e += 2 / 51 * (x[4] - e)
        if i < 1200:
            out.append(None)
            continue
        score, res, sup, atr = m.look(i)
        bid, ask = x[4], x[4] * (1 + bt.SPREAD_PCT)
        side = 1 if score >= bt.MIN_SCORE else -1 if score <= -bt.MIN_SCORE else 0
        if (side > 0 and res and res - ask < 0.5 * atr) or (side < 0 and sup and bid - sup < 0.5 * atr):
            side = 0
        lean = score or m.s5[i] or (1 if x[4] >= e else -1)
        out.append((score, side, 1 if lean > 0 else -1, atr))
    return out

def run(m, sig, rule, mult=1.0):
    rev, weak, tp, trail, be = (rule.get(k) for k in ("rev", "weak", "tp", "trail", "be"))
    pos, trades, weeks = [], [], {}      # pos: [ฝั่ง, ราคาเข้า, SL, ระยะ, ออนซ์, กำไรสูงสุด R]
    cash = peak = dd = 0.0
    doubles, day, start = 0, None, 0.0
    for i in range(1200, len(m.m5)):
        t, o, h, l, c = m.m5[i][:5]
        sp = c * bt.SPREAD_PCT * mult
        score, side, lean, atr = sig[i]
        keep = []
        for p in pos:
            k, entry, sl, dist, oz, best = p
            out = None
            if k > 0 and l <= sl:
                out = min(o, sl)
            elif k < 0 and h + sp >= sl:
                out = max(o + sp, sl)
            else:
                now = c if k > 0 else c + sp
                r = (now - entry) * k / dist
                p[5] = best = max(best, r)
                if (score * k <= rev or (weak is not None and r > 0 and score * k <= weak) or (tp and r >= tp)
                        or (trail and r <= best - trail) or (be and best >= be and r <= 0)):
                    out = now
            if out is None:
                keep.append(p)
                continue
            pnl = (out - entry) * k * oz
            cash += pnl
            doubles += pnl < 0
            trades.append((t, pnl, pnl / (dist * oz)))
            w = t // 604800
            weeks[w] = weeks.get(w, 0.0) + pnl
        pos = keep
        eq = cash + sum(((c if p[0] > 0 else c + sp) - p[1]) * p[0] * p[4] for p in pos)
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        d = (t + 300 + 7 * 3600) // 86400
        if d != day:
            day, start = d, eq
        # ตัวกรองใช้สเปรด x1 เสมอ ไม่งั้นที่ x1.5 จะตัดช่วงตลาดเงียบออกและผลดูดีเกินจริง (แก้หลังรันครั้งแรก)
        if eq - start <= -EQ * DAILY or c * bt.SPREAD_PCT > atr * bt.MAX_SPREAD_ATR:
            continue
        k, target = (side, 10) if side else (lean, 5)
        if not side and any(p[0] != k for p in pos):
            continue
        while len(pos) < target:
            big = 2 if doubles > 0 else 1
            doubles -= big > 1
            dist = SL_ATR * atr
            entry = c + sp if k > 0 else c
            pos.append([k, entry, entry - k * dist, dist, EQ * RISK / dist * big, 0.0])
    return trades, weeks, dd

def part(trades, lo, hi):
    x = [a for a in trades if lo <= a[0] < hi]
    win, loss = sum(a[1] for a in x if a[1] > 0), -sum(a[1] for a in x if a[1] <= 0)
    return dict(n=len(x), win=100 * sum(a[1] > 0 for a in x) / len(x), pf=win / loss, r=mean(a[2] for a in x),
                net=100 * sum(a[1] for a in x) / EQ)

def diff(a, b, lo, hi, z):
    """ผลต่างต่อสัปดาห์ (% ของทุน) และช่วงเชื่อมั่น"""
    ks = [w for w in set(a) | set(b) if lo <= w * 604800 < hi]
    d = [100 * (a.get(w, 0) - b.get(w, 0)) / EQ for w in ks]
    return mean(d), z * stdev(d) / len(d) ** 0.5

def main():
    m = bt.Market()
    sig = signals(m)
    z = NormalDist().inv_cdf(1 - 0.025 / (len(RULES) - 1))
    end = 1 << 40
    res = {}
    print("ผลรวม = % ของทุนตั้งต้น ไม่ทบต้น   ถอย = ถอยสุดทั้งช่วง % ของทุน   ต่าง = เทียบกฎเดิม %/สัปดาห์")
    print(f"{'กฎปิด':<22}|{'ไม้':>7}{'ชนะ':>6}{'PF':>6}{'R':>8}{'ผลรวม':>8}{'x1.5':>8}{'ต่าง':>8} ±   |"
          f"{'ไม้':>7}{'ชนะ':>6}{'PF':>6}{'R':>8}{'ผลรวม':>8}{'x1.5':>8}{'ต่าง':>8} ±   |{'ถอย':>7}")
    for name, rule in RULES.items():
        a, b = run(m, sig, rule), run(m, sig, rule, 1.5)
        res[name] = a
        row, keep = f"{name:<22}|", []
        for lo, hi, zz in ((0, SPLIT, z), (SPLIT, end, 1.96)):
            s, s2 = part(a[0], lo, hi), part(b[0], lo, hi)
            d, e = diff(a[1], res["เดิม"][1], lo, hi, zz) if name != "เดิม" else (0, 0)
            keep.append((s2["net"], d, e))
            row += f"{s['n']:>7}{s['win']:>6.1f}{s['pf']:>6.2f}{s['r']:>+8.3f}{s['net']:>+8.0f}{s2['net']:>+8.0f}{d:>+8.2f}{e:>5.2f}|"
        res[name] = (*a, keep)
        print(row + f"{100 * a[2] / EQ:>7.0f}", flush=True)
    best = max(RULES, key=lambda n: res[n][3][0][0])
    tr, te = res[best][3]
    ok = tr[1] - tr[2] > 0 and te[1] > 0
    print(f"\nเลือกจากปี 2021-2024: {best}   ผ่านเกณฑ์: {'ใช่' if ok else 'ไม่'}")

if __name__ == "__main__":
    main()
