"""ดึงประวัติการเทรดจาก XM (อ่านอย่างเดียว) แล้วสรุปลง รายงานเทรด.xlsx
ชีตแรก = สรุปทั้งหมด, ชีตถัดไป = 1 วันต่อ 1 ชีต (วันใหม่สุดอยู่หน้า)"""
import csv, json, re, sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
FILE = HERE / "รายงานเทรด.xlsx"
STORE = DATA / "history.json"        # ทุกไม้ที่เคยดึงมา
TESTS = DATA / "test_tickets.json"   # ไม้ที่เปิดตอนทดสอบระบบ
URL = "https://my.xm.com/th/trades/history"
MAIN = "สรุป"
SOURCES = ("โปรแกรม", "กดเอง", "ทดสอบระบบ")

class ReportError(Exception):
    pass

def num(s):
    return float(re.sub(r"[^\d.\-]", "", s.replace("−", "-")))

# ---------- ดึงข้อมูล ----------
READ = """()=>[...document.querySelectorAll('app-order-history app-history-card')].map(e=>Object.fromEntries(
 [...e.querySelectorAll('app-blotter-info')].map(x=>{const s=[...x.querySelectorAll('span')].map(y=>y.textContent.trim());return [s[0],s[s.length-1]]})))"""

def fetch(browser, period):
    """เปิดแท็บเบื้องหลังชั่วคราว อ่านประวัติตามช่วงเวลา แล้วปิดแท็บ คืน (รายการ, ยอดเงิน)"""
    ctx, s = browser.contexts[0], browser.new_browser_cdp_session()
    with ctx.expect_page(timeout=15000) as w:
        s.send("Target.createTarget", {"url": URL, "background": True})
    g = w.value
    try:
        g.locator("app-order-history").first.wait_for(state="attached", timeout=40000)
        g.wait_for_timeout(3000)
        if "ทดลอง" not in g.locator("app-account-switcher-btn button").first.inner_text(timeout=10000):
            raise ReportError("ไม่ใช่บัญชีทดลอง ไม่ทำรายงาน")
        if period != "วันนี้":
            g.locator("app-swipe-navigation button").filter(has_text="วันนี้").first.click(timeout=5000)
            g.locator("ion-popover ion-item").filter(has_text=period).first.click(timeout=5000)
            g.wait_for_timeout(4000)
        rows, still = [], 0
        for _ in range(200):   # เลื่อนลงจนไม่มีไม้เพิ่ม
            now = g.evaluate(READ)
            still = still + 1 if len(now) == len(rows) else 0
            rows = now
            if still >= 2:
                break
            g.evaluate("()=>{const c=[...document.querySelectorAll('app-history-card')].pop();if(c)c.scrollIntoView()}")
            g.wait_for_timeout(1500)
        out = [parse(r) for r in rows]
        if out:   # ผลรวมต้องตรงกับที่ XM แสดง ไม่งั้นแปลว่าโหลดไม่ครบ
            shown = num(g.locator("app-order-history app-pnl xm-pnl-value").first.inner_text(timeout=5000))
            total = round(sum(t["pnl"] + t["swap"] for t in out), 2)
            if abs(total - shown) > 0.011 and abs(round(sum(t["pnl"] for t in out), 2) - shown) > 0.011:
                raise ReportError(f"ผลรวม {total} ไม่ตรงกับ XM {shown} ไม่บันทึกรอบนี้")
        t = g.locator("app-account-financial-info-bar").first.inner_text(timeout=5000)
        m = re.search(r"ยอดเงินคงเหลือ:\s*\$([\d,]+\.\d+)", t)
        return out, num(m[1]) if m else None
    finally:
        g.close()

def parse(r):
    when = lambda s: datetime.strptime(s, "%d/%m/%y, %H:%M:%S").isoformat()
    clean = lambda s: re.sub(r"[\u2066-\u2069]", "", s).strip()
    try:
        return dict(id=r["หมายเลขคำสั่ง"], ticket=r["คำสั่งเทรด"], symbol=clean(r["ตราสาร"]), side=r["ทิศทาง"], size=num(r["จำนวน"].split()[0]),
                    unit=clean(" ".join(r["จำนวน"].split()[1:])), open=num(r["ราคาเปิด"]), close=num(r["ราคาปิด"]), pnl=num(r["กำไร/ขาดทุน"]),
                    swap=num(r["ค่าสวอป"]), sl=r["Take Profit/Stop Loss"].split("/")[-1].strip(), reason=r["เหตุผลในการปิด"],
                    opened=when(r["เวลาที่เปิด"]), closed=when(r["เวลาที่ปิด"]))
    except (KeyError, ValueError, IndexError) as e:
        raise ReportError(f"อ่านประวัติไม่ได้: {e}")

# ---------- รวมข้อมูล ----------
def load(path, default):
    return json.loads(path.read_text("utf-8")) if path.exists() else default

def merge(store, rows, balance):
    """คืนชุดวันที่มีข้อมูลเปลี่ยน"""
    changed = set()
    for t in rows:
        if store["trades"].get(t["id"]) != t:
            store["trades"][t["id"]] = t
            changed.add(t["closed"][:10])
    store["updated"], store["balance"] = datetime.now().isoformat(timespec="seconds"), balance
    tmp = STORE.with_suffix(".tmp")
    DATA.mkdir(exist_ok=True)
    tmp.write_text(json.dumps(store, ensure_ascii=False), "utf-8")
    tmp.replace(STORE)
    return changed

def origins():
    """{เลขไม้: (ที่มา, เหตุผลที่โปรแกรมปิด)}"""
    out = {k: ("ทดสอบระบบ", "") for k in load(TESTS, [])}
    log = DATA / "trades.csv"
    if log.exists():
        with log.open(encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                out[r["ticket"]] = ("โปรแกรม", r["reason"] if r["event"] == "CLOSE" else "")
    return out

def stats(ts):
    net = [round(t["pnl"] + t["swap"], 2) for t in ts]
    win, lose = [x for x in net if x > 0], [x for x in net if x < 0]
    return dict(n=len(ts), win=len(win), lose=len(lose), rate=len(win) / len(ts) if ts else None, gain=round(sum(win), 2),
                loss=round(sum(lose), 2), net=round(sum(net), 2), avg=sum(net) / len(ts) if ts else None,
                best=max(net, default=None), worst=min(net, default=None))

# ---------- เขียน Excel ----------
def build(store, changed):
    from openpyxl import Workbook, load_workbook
    from openpyxl.formatting.rule import CellIsRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter as col

    INK, MUTE, HEAD, SOFT, GREEN, RED = "1F2937", "6B7280", "1F3A5F", "F3F6FA", "0B7A4B", "C0262D"
    font = lambda **k: Font(name="Tahoma", **{"size": 10, "color": INK, **k})
    fill = lambda c: PatternFill("solid", fgColor=c)
    line = Border(bottom=Side(style="thin", color="E2E8F0"))
    MONEY, PRICE, PCT = '+$#,##0.00;[Color10]-$#,##0.00;$0.00'.replace("[Color10]", ""), "#,##0.00", "0.0%"

    def put(ws, r, c, v, fmt=None, f=None, align=None, bg=None):
        x = ws.cell(r, c, v)
        x.font, x.alignment = f or font(), Alignment(horizontal=align, vertical="center")
        if fmt:
            x.number_format = fmt
        if bg:
            x.fill = fill(bg)
        return x

    def tone(v):
        return GREEN if v and v > 0 else RED if v and v < 0 else INK

    def cards(ws, r, s, last):
        """แถวตัวเลขเด่น: ป้ายบน ค่าล่าง กล่องละ 2 คอลัมน์"""
        items = [("กำไรสุทธิ", s["net"], MONEY, tone(s["net"])), ("จำนวนไม้", s["n"], "0", INK), ("ชนะ / แพ้", f"{s['win']} / {s['lose']}", None, INK),
                 ("อัตราชนะ", s["rate"], PCT, INK), ("เฉลี่ยต่อไม้", s["avg"], MONEY, tone(s["avg"])), last]
        for i, (label, v, fmt, color) in enumerate(items):
            c = 1 + i * 2
            for rr in (r, r + 1):
                ws.merge_cells(start_row=rr, start_column=c, end_row=rr, end_column=c + 1)
                ws.cell(rr, c + 1).fill = fill(SOFT)
            put(ws, r, c, label, f=font(color=MUTE, size=9), align="center", bg=SOFT)
            put(ws, r + 1, c, "-" if v is None else v, fmt, font(size=14, bold=True, color=color), "center", SOFT)
        ws.row_dimensions[r].height, ws.row_dimensions[r + 1].height = 20, 30

    def header(ws, r, names):
        for c, n in enumerate(names, 1):
            put(ws, r, c, n, f=font(bold=True, color="FFFFFF"), bg=HEAD).alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.row_dimensions[r].height = 32

    def row(ws, r, cells, bold=False, bg=None):
        for c, (v, fmt, align) in enumerate(cells, 1):
            color = tone(v) if fmt == MONEY else INK
            put(ws, r, c, v, fmt, font(bold=bold, color=color), align, bg).border = line
        ws.row_dimensions[r].height = 20

    def page(ws, widths, title, sub):
        ws.sheet_view.showGridLines = False
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[col(i)].width = w
        put(ws, 1, 1, title, f=font(size=16, bold=True, color=HEAD))
        put(ws, 2, 1, sub, f=font(size=9, color=MUTE))
        ws.row_dimensions[1].height = 28
        ws.page_setup.orientation, ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = "landscape", 1, 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True

    src = origins()
    days = {}
    for t in store["trades"].values():
        days.setdefault(t["closed"][:10], []).append(t)
    origin = lambda t: src.get(t["ticket"], ("กดเอง", ""))

    if FILE.exists():
        wb = load_workbook(FILE)
    else:
        wb = Workbook()
        wb.remove(wb.active)
    updated = datetime.fromisoformat(store["updated"]).strftime("%d/%m/%Y %H:%M")

    # ชีตรายวัน: สร้างใหม่เฉพาะวันที่ข้อมูลเปลี่ยน วันอื่นไม่แตะ
    for d in sorted(days):
        if d in wb.sheetnames:
            if d not in changed:
                continue
            wb.remove(wb[d])
        ts = sorted(days[d], key=lambda t: (t["closed"], t["id"]))
        s = stats(ts)
        ws = wb.create_sheet(d)
        page(ws, [6, 10, 10, 11, 8, 10, 12, 12, 15, 12, 14, 14, 9, 13, 26, 13], "ผลการเทรดวันที่ " + datetime.fromisoformat(d).strftime("%d/%m/%Y"),
             f"บัญชีทดลอง XM · อัปเดต {updated} · มูลค่าต่อไม้ = จำนวนออนซ์ x ราคาเปิด")
        value = [t["size"] * t["open"] if t["unit"].startswith("Troy") else None for t in ts]
        known = [v for v in value if v is not None]
        cards(ws, 4, s, ("มูลค่าเฉลี่ยต่อไม้", sum(known) / len(known) if known else None, "$#,##0", INK))
        header(ws, 7, ["ไม้ที่", "เวลาเปิด", "เวลาปิด", "ถือนาน", "ฝั่ง", "จำนวน\n(ออนซ์)", "ราคาเปิด", "ราคาปิด", "มูลค่าต่อไม้", "Stop Loss",
                       "กำไร/ขาดทุน", "กำไรสะสม", "ผล", "ที่มา", "เหตุผลที่ปิด", "เลขไม้"])
        acc = 0
        for i, t in enumerate(ts):
            net = round(t["pnl"] + t["swap"], 2)
            acc = round(acc + net, 2)
            o, c = datetime.fromisoformat(t["opened"]), datetime.fromisoformat(t["closed"])
            who, why = origin(t)
            row(ws, 8 + i, [(i + 1, "0", "center"), (o, "hh:mm:ss" if o.date() == c.date() else "dd/mm hh:mm", "center"), (c, "hh:mm:ss", "center"),
                            (c - o, "[h]:mm:ss", "center"), (t["side"], None, "center"), (t["size"], "#,##0.##" if t["size"] % 1 else "#,##0", "center"),
                            (t["open"], PRICE, None), (t["close"], PRICE, None), (value[i], "$#,##0.00", None),
                            (None if t["sl"] == "-" else num(t["sl"]), PRICE, None), (net, MONEY, None), (acc, MONEY, None),
                            ("ชนะ" if net > 0 else "แพ้" if net < 0 else "เสมอ", None, "center"), (who, None, "center"), (why or t["reason"], None, None),
                            (t["ticket"], None, "center")], bg="FFFFFF" if i % 2 else "FAFBFD")
        end = 8 + len(ts)
        row(ws, end, [("รวม", None, "center")] + [(None, None, None)] * 4 + [(sum(t["size"] for t in ts), "#,##0.##" if sum(t["size"] for t in ts) % 1 else "#,##0", "center"),
            (None, None, None), (None, None, None), (sum(known), "$#,##0.00", None), (None, None, None), (s["net"], MONEY, None)] + [(None, None, None)] * 5, True, SOFT)
        area = f"M8:M{end - 1}"
        ws.conditional_formatting.add(area, CellIsRule(operator="equal", formula=['"ชนะ"'], font=Font(color=GREEN), fill=PatternFill(bgColor="E3F4EB")))
        ws.conditional_formatting.add(area, CellIsRule(operator="equal", formula=['"แพ้"'], font=Font(color=RED), fill=PatternFill(bgColor="FBE6E7")))
        ws.auto_filter.ref = f"A7:P{end - 1}"
        ws.freeze_panes = "A8"
        ws.print_title_rows = "7:7"

    # ชีตสรุป: สร้างใหม่ทุกครั้ง
    if MAIN in wb.sheetnames:
        wb.remove(wb[MAIN])
    ws = wb.create_sheet(MAIN, 0)
    every = list(store["trades"].values())
    s = stats(every)
    bal = store.get("balance")
    page(ws, [14, 11, 11, 11, 11, 14, 14, 14, 14, 13, 13, 13], "สรุปผลการเทรดทั้งหมด", f"บัญชีทดลอง XM · อัปเดต {updated} · คลิกวันที่เพื่อดูรายไม้")
    cards(ws, 4, s, ("ยอดเงินในบัญชี", bal, "$#,##0.00", INK))
    put(ws, 7, 1, "แยกตามที่มา", f=font(size=12, bold=True, color=HEAD))
    cols = ["จำนวนไม้", "ชนะ", "แพ้", "อัตราชนะ", "กำไรรวม", "ขาดทุนรวม", "กำไรสุทธิ", "เฉลี่ยต่อไม้", "ไม้ดีสุด", "ไม้แย่สุด"]
    body = lambda x: [(x["n"], "0", "center"), (x["win"], "0", "center"), (x["lose"], "0", "center"), (x["rate"], PCT, "center"), (x["gain"], MONEY, None),
                      (x["loss"], MONEY, None), (x["net"], MONEY, None), (x["avg"], MONEY, None), (x["best"], MONEY, None), (x["worst"], MONEY, None)]
    header(ws, 8, ["ที่มา"] + cols)
    r = 9
    for who in SOURCES:
        row(ws, r, [(who, None, "center")] + body(stats([t for t in every if origin(t)[0] == who])))
        r += 1
    put(ws, r + 1, 1, "แยกตามวัน", f=font(size=12, bold=True, color=HEAD))
    r += 2
    header(ws, r, ["วันที่"] + cols + ["กำไรสะสม"])
    acc, lines = 0, []
    for d in sorted(days):
        x = stats(days[d])
        acc = round(acc + x["net"], 2)
        lines.append((d, x, acc))
    for d, x, total in reversed(lines):   # วันใหม่สุดอยู่บน
        r += 1
        row(ws, r, [(datetime.fromisoformat(d), "dd/mm/yyyy", "center")] + body(x) + [(total, MONEY, None)])
        ws.cell(r, 1).hyperlink = f"#'{d}'!A1"
        ws.cell(r, 1).font = font(color="1D4ED8", underline="single")
    row(ws, r + 1, [("รวม", None, "center")] + body(s) + [(acc, MONEY, None)], True, SOFT)

    dated = sorted((n for n in wb.sheetnames if re.fullmatch(r"\d{4}-\d\d-\d\d", n)), reverse=True)
    other = [n for n in wb.sheetnames if n != MAIN and n not in dated]   # ชีตที่ผู้ใช้เพิ่มเอง เก็บไว้ท้ายสุด
    wb._sheets = [wb[n] for n in [MAIN] + dated + other]
    wb.active = 0
    for x in wb.worksheets:
        x.sheet_view.tabSelected = x.title == MAIN
    tmp = FILE.with_name("~report.tmp.xlsx")
    wb.save(tmp)
    try:
        tmp.replace(FILE)
    except PermissionError:
        tmp.unlink(missing_ok=True)
        raise ReportError("บันทึกรายงานไม่ได้ ให้ปิดไฟล์ รายงานเทรด.xlsx ก่อน")

def update(browser):
    """ดึงประวัติและเขียนรายงาน คืนข้อความสรุปวันนี้"""
    store = load(STORE, {"trades": {}, "updated": "", "balance": None, "dirty": []})
    now = datetime.now()
    gap = (now.date() - datetime.fromisoformat(store["updated"]).date()).days if store["updated"] else 0
    period = "วันนี้" if gap == 0 else "7 วันที่ผ่านมา" if gap <= 6 else "30 วันที่ผ่านมา"   # เก็บวันที่ไม่ได้เปิดโปรแกรมด้วย
    rows, balance = fetch(browser, period)
    store["dirty"] = sorted(set(store.get("dirty", [])) | {t["closed"][:10] for t in rows if store["trades"].get(t["id"]) != t} | {now.strftime("%Y-%m-%d")})
    merge(store, rows, balance)   # เก็บข้อมูลก่อน ถ้าไฟล์ Excel เปิดค้างอยู่ รอบหน้าจะเขียนให้ครบ
    build(store, set(store["dirty"]))
    store["dirty"] = []
    merge(store, [], balance)
    s = stats([t for t in store["trades"].values() if t["closed"][:10] == now.strftime("%Y-%m-%d")])
    return f"รายงาน: วันนี้ {s['n']} ไม้ ชนะ {s['win']} แพ้ {s['lose']} สุทธิ {s['net']:+,.2f}$"

def main():
    import xm_reader as xm
    from playwright.sync_api import sync_playwright, Error
    with sync_playwright() as p:
        try:
            print(update(xm.connect(p, Error)))
            print("บันทึกที่", FILE)
        except (ReportError, Error) as e:
            sys.exit("ทำรายงานไม่สำเร็จ: " + str(e).splitlines()[0])

if __name__ == "__main__":
    main()
