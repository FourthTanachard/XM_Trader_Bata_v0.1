"""บันทึกและสรุปหลังจบแต่ละชุด (ชุด = ตั้งแต่ไม่มีไม้ค้างจนปิดหมดอีกครั้ง) เก็บที่ data/reviews.jsonl
ใช้ดูย้อนหลังเท่านั้น ไม่แก้กฎซื้อขาย   ดูสถิติสะสม: venv\\Scripts\\python review.py"""
import csv, json, sys, time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ENOUGH = 30          # ต้องมีกี่ชุดจึงเริ่มใช้ตั้งข้อสันนิษฐานได้
AFTER = 1800         # ดูราคาต่ออีกกี่วินาทีหลังปิดชุด
NEAR = 0.8           # ซื้อสูงกว่าส่วนนี้ของช่วงราคา 1 ชั่วโมงก่อนหน้า = เข้าใกล้ยอด (ขาย = ใกล้ก้น)

def place(side, price, bars):
    """ราคาอยู่ตรงไหนของช่วง 1 ชั่วโมงล่าสุด 0-1 (1 = ปลายทางฝั่งเรา คือวิ่งมาไกลแล้ว)"""
    last = bars[-12:]
    if not last:
        return None
    lo, hi = min(b[3] for b in last), max(b[2] for b in last)
    x = (price - lo) / (hi - lo) if hi > lo else 0.5
    return round(x if side == "BUY" else 1 - x, 2)

def trade(ticket, t, pnl, reason, score, now=None):
    """ข้อมูล 1 ไม้ตอนปิด"""
    risk = abs(t["entry"] - t["sl"]) * t["oz"] if t["sl"] else 0
    k = 1 if t["side"] == "BUY" else -1
    return dict(ticket=ticket, side=t["side"], oz=t["oz"], mult=t["mult"], entry=t["entry"], exit=round(t["entry"] + k * pnl / t["oz"], 2),
                risk=round(risk, 2), pnl=round(pnl, 2), r=round(pnl / risk, 2) if risk else None, best=round(t.get("best", 0), 2),
                score=t.get("score"), place=t.get("place"), opened=t.get("opened"), closed=int(now or time.time()),
                score_out=score, reason=reason)

def opened_times(log):
    """เวลาเปิดจาก trades.csv สำหรับไม้ที่เปิดก่อนมีระบบนี้"""
    try:
        with log.open(encoding="utf-8-sig", newline="") as f:
            return {r["ticket"]: int(datetime.strptime(r["time"], "%Y-%m-%d %H:%M:%S").timestamp()) for r in csv.DictReader(f) if r["event"] == "OPEN"}
    except (OSError, ValueError, KeyError):
        return {}

def build(trades, basket, log):
    old = opened_times(log) if any(not t["opened"] for t in trades) else {}
    for t in trades:
        t["opened"] = t["opened"] or old.get(t["ticket"])
    pnl = sum(t["pnl"] for t in trades)
    return dict(type="set", id=trades[-1]["closed"], pnl=round(pnl, 2), peak=round(max(basket["peak"], pnl), 2) if basket else None,
                eq=round(basket["eq"], 2) if basket else None, trades=trades)

def group(trades, key):
    out = defaultdict(lambda: [0, 0, 0.0, 0.0])   # จำนวน, ชนะ, เงิน, R
    for t in trades:
        g = out[key(t)]
        g[0] += 1; g[1] += t["pnl"] > 0; g[2] += t["pnl"]; g[3] += t["r"] or 0
    return sorted(out.items(), key=lambda x: str(x[0]))

def notes(s):
    """จุดที่ควรดู จากข้อเท็จจริงของชุดนี้"""
    ts, out = s["trades"], []
    n = len(ts)
    if s["peak"] and s["peak"] > 0:
        if s["pnl"] < s["peak"] * 0.5:
            out.append(f"คืนกำไรมาก: เคยกำไรรวม {s['peak']:+,.2f}$ จบที่ {s['pnl']:+,.2f}$")
    back = [t for t in ts if t["pnl"] < 0 and (t["best"] or 0) >= 0.5]
    if back:
        out.append(f"เคยกำไรตั้งแต่ 0.5R แต่จบขาดทุน {len(back)} ไม้ ({sum(t['pnl'] for t in back):+,.2f}$)")
    seen = [t for t in ts if t["place"] is not None]
    far = [t for t in seen if t["place"] >= NEAR]
    if far:
        out.append(f"เข้าตอนราคาวิ่งมาไกลแล้ว {len(far)} จาก {len(seen)} ไม้ ผลรวม {sum(t['pnl'] for t in far):+,.2f}$ (ไม้อื่น {sum(t['pnl'] for t in seen if t['place'] < NEAR):+,.2f}$)")
    at = sorted(t["opened"] for t in ts if t["opened"])
    top = max((sum(a <= b < a + 1800 for b in at) for a in at), default=0)
    if n >= 5 and top > n / 2:
        out.append(f"เข้ากระจุก: {top} จาก {n} ไม้เปิดภายใน 30 นาที ผลจึงขึ้นกับจังหวะเดียว")
    return out

def text(s):
    ts = s["trades"]
    at = [t["opened"] for t in ts if t["opened"]]
    pct = f" ({s['pnl'] / s['eq'] * 100:+.2f}% ของทุน)" if s["eq"] else ""
    out = ["=== สรุปชุดที่เพิ่งจบ ===",
           f"  {len(ts)} ไม้ ชนะ {sum(t['pnl'] > 0 for t in ts)}  ผลรวม {s['pnl']:+,.2f}${pct}" + (f"  นาน {(s['id'] - min(at)) / 3600:.1f} ชม." if at else "")]
    if s["peak"] and s["peak"] > 0:
        out.append(f"  กำไรรวมสูงสุด {s['peak']:+,.2f}$ เก็บได้ {max(0, s['pnl']) / s['peak'] * 100:.0f}%")
    out += [f"  {why}: {g[0]} ไม้ {g[2]:+,.2f}$" for why, g in group(ts, lambda t: t["reason"])]
    out += ["  ดู: " + x for x in notes(s)]
    return "\n".join(out)

def add(data, rec):
    with (data / "reviews.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")

def load(data):
    f = data / "reviews.jsonl"
    rows = [json.loads(x) for x in f.read_text("utf-8").splitlines() if x.strip()] if f.exists() else []
    return [r for r in rows if r["type"] == "set"], {r["id"]: r for r in rows if r["type"] == "after"}

def follow(p, bars):
    """ราคาหลังปิดชุด 30 นาที: คืน None ถ้ายังไม่ครบ   move/up/down = $ ต่อออนซ์ บวก = ไปทางฝั่งที่เพิ่งปิด"""
    end = p["id"] + AFTER
    if not bars or bars[-1][0] + 300 < end:
        return None
    rec = dict(type="after", id=p["id"], move=None)
    x = [b for b in bars if p["id"] <= b[0] + 300 and b[0] + 300 < end + 300]
    if bars[0][0] <= p["id"] and x:   # โปรแกรมหยุดไปนานจนแท่งราคาไม่ครบ = ไม่มีข้อมูล
        k = 1 if p["side"] == "BUY" else -1
        ends = [(b[2] - p["exit"]) * k for b in x[1:]] + [(b[3] - p["exit"]) * k for b in x[1:]] or [0]
        rec.update(move=round((x[-1][4] - p["exit"]) * k, 2), up=round(max(ends), 2), down=round(min(ends), 2), r=round((x[-1][4] - p["exit"]) * k / p["dist"], 2) if p["dist"] else None)
    return rec

def after_text(p, a):
    head = f"=== 30 นาทีหลังปิดชุด {datetime.fromtimestamp(p['id']):%H:%M} ({p['side']}) ===\n  "
    if a["move"] is None:
        return head + "ข้อมูลราคาไม่ครบ"
    r = a["r"] or 0
    say = "ราคาไปต่อทางเดิม ถือต่อจะได้มากกว่า" if r >= 0.5 else "ราคากลับทาง ปิดแล้วเลี่ยงการเสียเพิ่ม" if r <= -0.5 else "แทบไม่ต่างจากตอนปิด"
    return head + f"ราคาไปทางฝั่งเดิม {a['move']:+.2f}$ ({r:+.2f}R) ไกลสุด {a['up']:+.2f}$ แย่สุด {a['down']:+.2f}$ -> {say}"

def total(data):
    sets, after = load(data)
    if not sets:
        return "ยังไม่มีชุดที่จบ"
    ts = [t for s in sets for t in s["trades"]]
    out = [f"=== สะสม {len(sets)} ชุด {len(ts)} ไม้ ===",
           f"  ชุดที่กำไร {sum(s['pnl'] > 0 for s in sets)}  ผลรวม {sum(s['pnl'] for s in sets):+,.2f}$  เฉลี่ยต่อชุด {sum(s['pnl'] for s in sets) / len(sets):+,.2f}$"]
    for name, key in (("กฎที่ปิด", lambda t: t["reason"]),
                      ("คะแนนฝั่งเราตอนเปิด", lambda t: "ไม่ทราบ" if t["score"] is None else f"{t['score'] * (1 if t['side'] == 'BUY' else -1):+d}"),
                      ("ช่วงเวลาเปิด", lambda t: "ไม่ทราบ" if not t["opened"] else f"{datetime.fromtimestamp(t['opened']).hour // 4 * 4:02d}-{datetime.fromtimestamp(t['opened']).hour // 4 * 4 + 4:02d} น.")):
        out.append(f"  {name}")
        out += [f"    {k}: {g[0]} ไม้ ชนะ {100 * g[1] / g[0]:.0f}% {g[2]:+,.2f}$ เฉลี่ย {g[3] / g[0]:+.2f}R" for k, g in group(ts, key)]
    mv = [a["r"] for a in after.values() if a.get("r") is not None]
    if mv:
        out.append(f"  30 นาทีหลังปิด ราคาไปทางเดิมเฉลี่ย {sum(mv) / len(mv):+.2f}R ({len(mv)} ชุด)")
    if len(sets) < ENOUGH:
        out.append(f"  ยังน้อยเกินไปที่จะปรับกฎ (มี {len(sets)} จาก {ENOUGH} ชุด)")
    return "\n".join(out)

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(total(Path(__file__).resolve().parent / "data"))
