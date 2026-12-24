"""จดสัญญาณกฎ H4 (แบบ A: N=60 K=4) ไปข้างหน้า ไม่ส่งคำสั่งซื้อขายใดๆ
กฎนี้สอบไม่ผ่านกับปี 2025-2026 จึงใช้จดเพื่อเก็บหลักฐานเท่านั้น ห้ามแก้ค่าระหว่างทาง
ใช้แท่ง H1 ที่ xm_reader.py บันทึกไว้ เปิด start.bat ให้ดึงแท่งใหม่ แล้วเปิด journal.bat อย่างน้อยสัปดาห์ละครั้ง"""
import csv, json, sys, time
from datetime import datetime
from pathlib import Path
import lowfreq as L
import tools as T

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "data" / "GOLD_H1.csv"
FAM, P, TARGET = "A", dict(N=60, K=4), 115      # ค่าที่ล็อกไว้ และจำนวนไม้ก่อนสรุปผล
HEAD = ["entry_time", "side", "entry", "first_sl", "status", "R", "R_worst_cost", "nights"]
when = lambda t: datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M")   # เวลาเครื่อง

def read(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return {int(r[0]): tuple(map(float, r[1:5])) for r in list(csv.reader(f))[1:]}

def write(path, head, rows):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows([head, *rows])
    tmp.replace(path)

def evaluate(bars, start):
    """คืนรายการไม้ตั้งแต่ start; ไม้ที่ยังไม่ปิดมี status OPEN, เพิ่งเกิดสัญญาณมี status NEW"""
    t, c = bars[-1][0] + 3600, bars[-1][4]
    # ต่อแท่งสมมติ 1 แท่ง: ปิดแท่ง H4 ล่าสุดเมื่อครบเวลา และแยกไม้ที่ยังเปิดอยู่ (R เปลี่ยนตามราคาสมมติ)
    ext = [L.Data(bars + [(t, x, x, x, x)]) for x in (c, c * 1.0001)]
    a, z = (L.run(D, FAM, P, start=start) for D in ext)
    worst = {x[0]: x[2] for x in L.run(ext[0], FAM, P, 1.5, 0.1, start)}
    sig, at, out = ext[0].signals(FAM, P), {b[0]: i for i, b in enumerate(ext[0].h1)}, []
    for x, y in zip(a, z):
        i, k = at[x[0]], x[1]
        o = ext[0].h1[i][1]
        entry = o * (1 + L.SPREAD_PCT) if k > 0 else o
        status = "NEW" if x[0] == t else "OPEN" if abs(x[2] - y[2]) > 1e-9 else "CLOSED"
        out.append(dict(time=x[0], k=k, entry=entry, sl=entry - k * sig[i][1], status=status,
                        r=x[2], worst=worst.get(x[0], x[2]), nights=x[4], raw=x))
    return out

def panel(bars, start):
    """แสดงค่าเครื่องมือล่าสุดกับน้ำหนักเชิงสถิติ และจดทุกแท่ง H4 พร้อมผล 24 แท่ง H1 ถัดไป (ไม่เปลี่ยนสัญญาณ)"""
    f = HERE / "tool_weights.json"
    if not f.exists():
        return
    info = json.loads(f.read_text())
    w = [info["tools"][k]["w"] for k in T.KEYS]
    t, c = bars[-1][0] + 3600, bars[-1][4]
    rows = T.table(bars + [(t, c, c, c, c)])        # แท่งสมมติเพื่อให้อ่านแท่งล่าสุดได้
    if not rows:
        print("แท่งยังไม่พอคำนวณเครื่องมือ"); return
    log = []
    for r in rows:
        if r[4] and r[1] >= start:
            y = T.outcome(bars, r)
            log.append([when(r[1]), *r[2], f"{T.score(w, r[2]):.4f}", "" if y is None else f"{y:.3f}"])
    write(HERE / "tool_log.csv", ["time", *T.KEYS, "score", "move_24h_atr"], log)
    sig, word = rows[-1][2], {1: "ขึ้น", -1: "ลง", 0: "-"}
    print(f"\n{'เครื่องมือ':<12}{'H1':>6}{'H4':>6}   น้ำหนัก H1 / H4")
    n = len(T.NAMES)
    for i, name in enumerate(T.NAMES):
        print(f"{name:<12}{word[sig[i]]:>6}{word[sig[i+n]]:>6}   {w[i]:.3f} / {w[i+n]:.3f}")
    print(f"คะแนนรวมตามหลักฐาน {T.score(w, sig):+.3f}" + ("" if info["passed"] else "   (ยังไม่ผ่านเกณฑ์ จึงไม่มีผลต่อสัญญาณ)"))

def main():
    if not SOURCE.exists():
        sys.exit("ไม่พบ data/GOLD_H1.csv ให้เปิด start.bat ก่อน")
    store, mark = HERE / "xm_h1.csv", HERE / "journal_start.txt"
    old = read(store) if store.exists() else {}
    new = {t: b for t, b in read(SOURCE).items() if t not in old}    # แท่งที่จดแล้วไม่แก้ย้อนหลัง
    if old and new and min(read(SOURCE)) > max(old) + 3600:
        print("คำเตือน: ไม่ได้เปิดนานเกินไป แท่งบางช่วงขาดหาย ถ้าขาดเกิน 80 ชม. กฎจะงดเข้า 60 แท่ง H4")
    rows = {**old, **new}
    bars = [(t, *rows[t]) for t in sorted(rows)]
    write(store, ["time", "open", "high", "low", "close"], bars)
    if not mark.exists():
        mark.write_text(str(int(time.time())))
    start = int(mark.read_text())
    trades = evaluate(bars, start)
    write(HERE / "journal.csv", HEAD, [[when(x["time"]), "BUY" if x["k"] > 0 else "SELL", f"{x['entry']:.2f}",
          f"{x['sl']:.2f}", x["status"], f"{x['r']:.3f}", f"{x['worst']:.3f}", x["nights"]] for x in trades])
    print(f"จดสัญญาณ H4 เริ่ม {when(start)}   แท่งล่าสุดปิด {when(bars[-1][0] + 3600)}   (ไม่ส่งคำสั่งซื้อขาย)")
    if time.time() - bars[-1][0] > 3 * 3600:
        print("หมายเหตุ: แท่งไม่ใหม่ ตลาดอาจปิดหรือยังไม่ได้เปิด start.bat")
    for x in trades[-5:]:
        print(f"  {when(x['time'])}  {'BUY ' if x['k'] > 0 else 'SELL'}  เข้า {x['entry']:,.2f}  SL แรก {x['sl']:,.2f}  {x['status']:<6} {x['r']:+.2f}R")
    done = [x["raw"] for x in trades if x["status"] == "CLOSED"]
    print(f"ปิดแล้ว {len(done)} จาก {TARGET} ไม้ที่ต้องมีก่อนสรุปผล" + ("" if trades else "   ยังไม่มีสัญญาณใหม่"))
    if len(done) >= TARGET:
        s = L.stats(done)
        print(f"เฉลี่ย {s['avg']:+.3f}R ±{s['err']:.3f}  PF {s['pf']:.2f}")
    panel(bars, start)

if __name__ == "__main__":
    main()
