"""ทดสอบการตัดไม้ก่อนถึง SL เมื่อโอกาสขาดทุนสูง   รัน: venv\\Scripts\\python research\\cuts.py   (เติม lock เพื่อทดสอบกฎรักษากำไร)

ตารางโอกาส: จากไม้ปี 2021-2024 ภายใต้กฎปิดเดิม ไม้ที่เคยอยู่ในสภาพ (กำไรเป็นกี่ R, คะแนนฝั่งเรา) จบด้วยกำไรกี่ %
R = กำไร/ขาดทุนปัจจุบัน หารเงินที่จะเสียถ้าโดน SL
ไม่มีข้อมูล M1 จึงเช็กทุกแท่ง M5 (ของจริงเช็กทุก 1 นาที จะตัดบ่อยกว่านี้เล็กน้อย)
พัก = หลังตัด งดเปิดฝั่งเดิมกี่นาที"""
import json, sys
from collections import defaultdict
from pathlib import Path
import exits as ex
import backtest as bt

def key(r, s):
    """ช่องของตาราง: R ทีละ 0.25 (-1 ถึง 1), คะแนนฝั่งเรา 4 กลุ่ม"""
    return max(-4, min(4, int(r * 4 // 1))), -1 if s < 0 else 0 if s == 0 else 1 if s < 3 else 3

def run(m, sig, cut=None, cool=0, mult=1.0, obs=None, lock=None):
    pos, trades, weeks = [], [], {}
    cash = peak = dd = 0.0
    doubles, day, start, block, ncut = 0, None, 0.0, {1: 0, -1: 0}, 0
    for i in range(1200, len(m.m5)):
        t, o, h, l, c = m.m5[i][:5]
        sp = c * bt.SPREAD_PCT * mult
        score, side, lean, atr = sig[i]
        keep = []
        for p in pos:
            k, entry, sl, dist, oz, seen, best = p
            out = None
            if k > 0 and l <= sl:
                out = min(o, sl)
            elif k < 0 and h + sp >= sl:
                out = max(o + sp, sl)
            else:
                now = c if k > 0 else c + sp
                r, s = (now - entry) * k / dist, score * k
                p[6] = best = max(best, r)
                if s <= -3 or (r > 0 and s <= 0):
                    out = now
                elif (cut and cut(r, s)) or (lock and s < 3 and best >= lock[0] and 0 < r <= best * (1 - lock[1])):
                    out = now
                    ncut += 1
                    block[k] = t + 300 + cool * 60
                elif obs is not None:
                    seen.add(key(r, s))
            if out is None:
                keep.append(p)
                continue
            pnl = (out - entry) * k * oz
            cash += pnl
            doubles += pnl < 0
            trades.append((t, pnl, pnl / (dist * oz)))
            weeks[t // 604800] = weeks.get(t // 604800, 0.0) + pnl
            if obs is not None and t < ex.SPLIT:
                for q in seen:
                    obs[q][0] += 1
                    obs[q][1] += pnl > 0
        pos = keep
        eq = cash + sum(((c if p[0] > 0 else c + sp) - p[1]) * p[0] * p[4] for p in pos)
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        d = (t + 300 + 7 * 3600) // 86400
        if d != day:
            day, start = d, eq
        if eq - start <= -ex.EQ * ex.DAILY or c * bt.SPREAD_PCT > atr * bt.MAX_SPREAD_ATR:
            continue
        k, target = (side, 10) if side else (lean, 5)
        if t + 300 < block[k] or (not side and any(p[0] != k for p in pos)):
            continue
        while len(pos) < target:
            big = 2 if doubles > 0 else 1
            doubles -= big > 1
            dist = ex.SL_ATR * atr
            entry = c + sp if k > 0 else c
            pos.append([k, entry, entry - k * dist, dist, ex.EQ * ex.RISK / dist * big, set(), 0.0])
    return trades, weeks, dd, ncut

def main():
    m = bt.Market()
    sig = ex.signals(m)
    obs = defaultdict(lambda: [0, 0])
    old = run(m, sig, obs=obs)
    table = {q: v[1] / v[0] for q, v in obs.items() if v[0] >= 200}
    print("โอกาสจบด้วยกำไร % (จำนวนไม้)   แถว = R ตอนนี้  คอลัมน์ = คะแนนฝั่งเรา <0, 0, 1-2, 3+")
    for a in range(-4, 5):
        print(f"{a/4:>+6.2f} " + "".join(f"{100*obs[a, s][1]/obs[a, s][0]:>7.0f} ({obs[a, s][0]:>5})" if obs[a, s][0] else " " * 15 for s in (-1, 0, 1, 3)))
    (Path(__file__).parent / "win_table.json").write_text(json.dumps({f"{a},{s}": round(p, 3) for (a, s), p in sorted(table.items())}), "utf-8")
    rules = {"เดิม": (None, 0)}
    for th in (10, 15, 20, 25, 30):
        for cool in (0, 60, 240):
            rules[f"ชนะ<{th}% พัก {cool}"] = (lambda r, s, th=th: table.get(key(r, s), 1) < th / 100, cool)
    for x in (0.3, 0.5, 0.7):
        for cool in (0, 60, 240):
            rules[f"R<=-{x} พัก {cool}"] = (lambda r, s, x=x: r <= -x, cool)
    if "lock" in sys.argv:   # รักษากำไร: เคยกำไร >= a R แล้วคืนไป g ส่วน และคะแนนฝั่งเรา < 3 -> ปิด (คะแนน 3+ ถือต่อ)
        c20 = lambda r, s: table.get(key(r, s), 1) < 0.2
        rules = {"เดิม": (None, 0)}
        for a in (0.25, 0.5, 1):
            for g in (0.3, 0.5):
                rules[f"คืน{g} จาก{a}R"] = (None, 0, (a, g))
                rules[f"คืน{g} จาก{a}R+ตัด20"] = (c20, 240, (a, g))
    z = ex.NormalDist().inv_cdf(1 - 0.025 / (len(rules) - 1))
    print(f"\n{'กฎตัด':<20}|" + f"{'ไม้':>7}{'ชนะ':>6}{'PF':>6}{'R':>8}{'ผลรวม%':>8}{'x1.5':>7}{'ต่าง/สัปดาห์':>14}   |" * 2 + "  ถอย%   ตัด")
    for name, (cut, cool, *lock) in rules.items():
        lock = lock[0] if lock else None
        a, b = run(m, sig, cut, cool, lock=lock), run(m, sig, cut, cool, 1.5, lock=lock)
        row = f"{name:<20}|"
        for lo, hi, zz in ((0, ex.SPLIT, z), (ex.SPLIT, 1 << 40, 1.96)):
            s, s2 = ex.part(a[0], lo, hi), ex.part(b[0], lo, hi)
            d, e = ex.diff(a[1], old[1], lo, hi, zz) if name != "เดิม" else (0, 0)
            row += f"{s['n']:>7}{s['win']:>6.1f}{s['pf']:>6.2f}{s['r']:>+8.3f}{s['net']:>+8.0f}{s2['net']:>+7.0f}{d:>+8.2f} ±{e:>4.2f}|"
        print(row + f"{100 * a[2] / ex.EQ:>6.0f}{a[3]:>7}", flush=True)

if __name__ == "__main__":
    main()
