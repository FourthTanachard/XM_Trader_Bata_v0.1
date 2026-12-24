"""รันคู่กับ start.bat: ทุกครั้งที่ start log รอบใหม่ จะประเมินไม้เดิมและเปิดไม้ใหม่ตามสัญญาณนั้น
ส่งคำสั่งซื้อขาย GOLD บนหน้าเว็บ XM ใช้กับบัญชีทดลองเท่านั้น
ก่อนส่งทุกไม้: ต้องเป็นบัญชีทดลอง, ฝั่ง/จำนวน/Stop Loss ในฟอร์มต้องตรงกับที่สั่ง
ถ้าไม่แน่ใจว่าคำสั่งไปถึงไหม จะหยุดรอบนั้น ไม่กดซ้ำ"""
import csv, json, re, socket, sys, time
from contextlib import closing
from datetime import datetime
from pathlib import Path
import review

# ---------- ตั้งค่า ----------
SIGNAL_TRADES = 5       # มีสัญญาณ BUY/SELL จาก start: เปิดเพิ่มได้กี่ไม้ต่อรอบ 5 นาที (ถือรวมไม่เกิน MAX_TRADES)
WEAK_TRADES = 2         # ไม่มีสัญญาณ: เปิดเพิ่มได้กี่ไม้ต่อรอบ (เลือกฝั่งที่แนวโน้มเอนไป)
NEVER = ("ใกล้เวลาข่าว", "สเปรดกว้างเกินไป")   # เหตุผลที่ไม่เปิดไม้เลย แม้แบบไม่มีสัญญาณ
ENTRY_GAP = 30          # เปิดไม้แล้วเว้นกี่นาทีจึงเปิดรอบถัดไปได้ (0 = เปิดได้ทุกรอบ)
FAR = 0.8               # ไม่เปิดถ้าราคาอยู่เกินส่วนนี้ของช่วงราคา 1 ชม. ทางฝั่งที่จะเปิด (BUY ใกล้ยอด, SELL ใกล้ก้น; 0 = ปิดกฎนี้)
MAX_TRIES = 3           # เปิดไม่สำเร็จกี่ครั้งต่อรอบแล้วหยุดรอรอบหน้า
ROUND_RISK_PCT = 1.0    # ความเสี่ยงของไม้ที่เปิดครบ SIGNAL_TRADES ไม้ใน 1 รอบ (% ของ equity) ก่อนทบ (ขนาดต่อไม้ = ค่านี้หาร SIGNAL_TRADES)
MAX_TRADES = 50         # ถือพร้อมกันได้สูงสุดกี่ไม้ (นับไม้ GOLD ทั้งหมดในบัญชี รวมที่กดเอง)
MAX_RISK_PCT = 6.0      # เพดานรวม: ถ้าโดน SL ทุกไม้ที่ถือ ขาดทุนจากราคาเปิดได้ไม่เกินกี่ % ของ equity ถึงแล้วหยุดซื้อเพิ่ม
MAX_MULT = 1            # ไม้แพ้แล้วไม้ถัดไปใหญ่ขึ้นได้ไม่เกินกี่เท่าของไม้แรก (1 = ไม่ทบ)
DAILY_LOSS_PCT = 10.0   # equity ลดจากต้นวันถึงเท่านี้ หยุดเปิดไม้ใหม่จนถึงวันถัดไป
SL_ATR = 2.5            # ระยะ Stop Loss (เท่าของ ATR M15)

REVERSE = 3             # คะแนนฝั่งตรงข้ามเท่านี้ถือว่าแนวโน้มกลับข้างชัด ให้ปิดไม้

# เช็กไม้ที่ถืออยู่ระหว่างรอบ   R = กำไร/ขาดทุนตอนนี้ หารเงินที่จะเสียถ้าโดน SL (-1R = ถึง SL)
WATCH_SEC = 45          # เช็กทุกกี่วินาที
CUT_WIN_PCT = 20        # โอกาสจบด้วยกำไรต่ำกว่านี้ (%) ให้ตัดทิ้ง ไม่รอ SL
LOCK_FROM = 1.0         # เคยกำไรถึงกี่ R จึงเริ่มรักษากำไร
LOCK_GIVE = 0.5         # คืนกำไรจากจุดสูงสุดไปกี่ส่วนแล้วปิด (0.5 = ครึ่งหนึ่ง)
TRAIL_R = 1.5           # เลื่อนจุดตัดตามกำไรสูงสุด: ร่วงจากจุดสูงสุดกี่ R แล้วปิด (เลื่อนทางกำไรเท่านั้น, 0 = ปิดกฎนี้)
TP_STEPS = (2.0, 3.0, 0)   # ทยอยเก็บกำไร: แต่ละไม้ได้เป้าวนตามลำดับนี้ (หน่วย R, 0 = ไม่มีเป้า ปล่อยวิ่ง) ใส่ (0,) = ปิดกฎนี้
# ปิดทุกไม้ ดูจากกำไร/ขาดทุนรวมของชุด (ชุด = ตั้งแต่ไม่มีไม้ค้าง จนปิดหมดอีกครั้ง รวมไม้ที่ปิดไปแล้วในชุด)   % ของ equity ตอนเริ่มชุด
ALL_FROM = 4.0          # กำไรรวมเคยถึงกี่ % จึงเริ่มกันกำไรหาย (0 = ปิดกฎนี้)
ALL_GIVE = 0.25         # กำไรรวมหายจากยอดไปกี่ส่วนแล้วปิดทุกไม้ (0.25 = เหลือ 75% ของยอด)
ALL_LOSS = 3.0          # ขาดทุนรวมถึงกี่ % แล้วปิดทุกไม้ (0 = ปิดกฎนี้)
HOLD_SCORE = 3          # คะแนนฝั่งเราตั้งแต่เท่านี้ = แนวโน้มยังหนุน ไม่ปิดเก็บกำไร
COOL_MIN = 30           # หลังตัดขาดทุน/รักษากำไร/ร่วงจากกำไรสูงสุด/เก็บกำไรตามเป้า งดเปิดฝั่งเดิมกี่นาที (0 = เปิดใหม่ได้รอบถัดไป)
FADE = "เก็บกำไร แนวโน้มหมดแรง"   # ปิดด้วยเหตุผลนี้ไม่ต้องพัก
# โอกาสจบด้วยกำไร (%) จากราคาปี 2021-2024 (research/cuts.py)
# แถว = R ทีละ 0.25 จากต่ำกว่า -0.75 ถึง 1 ขึ้นไป   ช่อง = คะแนนฝั่งเรา ติดลบ, 0, 1-2, 3+
WIN = [(8, 8, 6, 6), (15, 18, 16, 16), (27, 26, 25, 26), (51, 44, 39, 35),
       (51, 51, 51, 44), (65, 65, 65, 56), (82, 82, 82, 66), (90, 90, 90, 74), (96, 96, 96, 82)]

URL = "https://my.xm.com/th/trades/positions"
DATA = Path(__file__).resolve().parent / "data"
HEAD = ["time", "event", "ticket", "side", "oz", "price", "sl", "pnl", "mult", "reason", "equity"]

class Stop(Exception):
    """หยุดส่งคำสั่งในรอบนี้"""

def num(s):
    return float(re.sub(r"[^\d.\-]", "", s.replace("−", "-")))

def win_pct(r, s):
    """โอกาส (%) ที่ไม้จะจบด้วยกำไร จากกำไรตอนนี้ r (หน่วย R) และคะแนนฝั่งเรา s"""
    return WIN[max(-4, min(4, int(r * 4 // 1))) + 4][0 if s < 0 else 1 if s == 0 else 2 if s < 3 else 3]

def judge(r, best, s, tp=0):
    """เหตุผลที่ควรปิดไม้ตอนนี้ หรือ "" ถ้าควรถือต่อ"""
    if win_pct(r, s) < CUT_WIN_PCT:
        return "ตัดขาดทุน โอกาสชนะต่ำ"
    if tp and r >= tp:
        return f"เก็บกำไรตามเป้า {tp:g}R"
    if TRAIL_R and best > 0 and r <= best - TRAIL_R:
        return "ร่วงจากกำไรสูงสุด"
    if r > 0 and s <= 0:
        return FADE
    if r > 0 and s < HOLD_SCORE and best >= LOCK_FROM and r <= best * (1 - LOCK_GIVE):
        return "รักษากำไร กำไรลดลงและแนวโน้มอ่อน"
    return ""

def judge_all(gain, peak, eq):
    """เหตุผลที่ควรปิดทุกไม้ จากกำไรรวมของชุดตอนนี้และสูงสุด ($) หรือ "" """
    if ALL_LOSS and gain <= -eq * ALL_LOSS / 100:
        return "ปิดทุกไม้ ขาดทุนรวมถึงเพดาน"
    if ALL_FROM and peak >= eq * ALL_FROM / 100 and gain <= peak * (1 - ALL_GIVE):
        return "ปิดทุกไม้ กันกำไรรวมหาย"
    return ""

class Broker:
    """อ่านและกดหน้าเว็บ XM"""
    def __init__(self, page):
        self.p = page
        self.form = page.locator("app-order-form:visible").first

    def check(self):
        badge = self.p.locator("app-account-switcher-btn button:visible").first.inner_text(timeout=5000)
        if "ทดลอง" not in badge:
            raise Stop("ไม่ใช่บัญชีทดลอง ไม่ส่งคำสั่ง")
        if "GOLD" not in self.p.locator("xm-symbol-details-header:visible").first.inner_text(timeout=5000):
            raise Stop("แผงส่งคำสั่งไม่ใช่ GOLD")

    def money(self):
        """คืน (ยอดเงิน, equity, มีมาร์จิ้นที่ใช้อยู่ไหม)"""
        t = self.p.locator("app-account-financial-info-bar:visible").first.inner_text(timeout=5000)
        c = re.search(r"ยอดเงินคงเหลือ:\s*\$([\d,]+\.\d+)", t)
        e = re.search(r"อิควิตี้:\s*\$([\d,]+\.\d+)", t)
        m = re.search(r"(?<!ฟรี)(?<!ระดับ)มาร์จิ้น:\s*(-|\$[\d,.]+)", t)
        if not c or not e or not m:
            raise Stop("อ่านเงินในบัญชีไม่ได้")
        return num(c[1]), num(e[1]), m[1] != "-"

    def account(self):
        """คืน (equity, มีไม้เปิดอยู่ไหม)"""
        bal, eq, used = self.money()
        return eq, used or bal != eq

    def positions(self):
        """คืน {เลขไม้: {pnl, info}} และตรวจว่ารายการโหลดครบ: ผลรวมกำไร/ขาดทุนต้องตรงกับ equity - ยอดเงิน"""
        last = None
        for _ in range(30):
            rows = self.p.evaluate("""()=>[...document.querySelectorAll('app-open-positions app-position-card')]
 .filter(e=>!e.closest('.ion-page-hidden')).map(e=>({id:(e.querySelector('ion-accordion')||{}).id||'',text:e.innerText,
  pnl:(e.querySelector('xm-pnl-value')||{}).innerText||'',
  info:Object.fromEntries([...e.querySelectorAll('app-blotter-info')].map(i=>{const s=[...i.querySelectorAll('span')].map(x=>x.textContent.trim());return [s[0],s[s.length-1]]}))}))""")
            ids = [r["id"] for r in rows]
            bal, eq, used = self.money()
            total = sum(num(r["pnl"]) for r in rows if r["pnl"].strip())
            # ถือสองฝั่งเท่ากันมาร์จิ้นเป็น 0 ได้ จึงใช้มาร์จิ้นเช็กเฉพาะตอนที่ไม่เห็นไม้เลย
            good = abs(total - (eq - bal)) <= 0.5 + 0.2 * len(rows) if rows else not used and bal == eq
            if good and ids == last:
                break
            last = ids if good else None
            self.p.wait_for_timeout(250)
        else:
            raise Stop("รายการไม้ยังโหลดไม่ครบ")
        out = {}
        for r in rows:
            m = re.fullmatch(r"ion-accordion-0(\d+)", r["id"])
            if not m or not r["pnl"].strip():
                raise Stop("อ่านรายการไม้ไม่ได้")
            if "GOLD" in r["text"]:
                out[m[1]] = dict(pnl=num(r["pnl"]), info=r["info"])
        return out

    def quote(self):
        b = self.form.locator("app-order-buttons button")
        return tuple(num(b.nth(i).inner_text(timeout=5000).split()[-1]) for i in (0, 1))   # ขาย, ซื้อ

    def toggle(self, box, on):
        if box.locator("input[type=checkbox]").first.is_checked() != on:
            box.locator("xm-ion-toggle").first.click(timeout=5000)
            self.p.wait_for_timeout(500)
        if box.locator("input[type=checkbox]").first.is_checked() != on:
            raise Stop("ตั้งสวิตช์ในแผงส่งคำสั่งไม่ได้")

    def one_click(self, on):
        """เปิด/ปิดโหมดคลิกเดียว (XM ถามยืนยันตอนเปิด และหน้าต่างอาจขึ้นช้า)"""
        box = self.form.locator("app-one-click-order")
        ask = self.p.locator("ion-popover.one-click-order")
        end, clicked, steady = time.time() + 12, 0, 0
        while time.time() < end:
            if ask.count() and ask.first.is_visible():
                b = ask.first.locator("button, ion-button").filter(has_text="เปิดใช้งาน" if on else "ยกเลิก").first
                if b.count() and b.is_visible():
                    b.click(timeout=3000)
                    ask.first.wait_for(state="hidden", timeout=5000)
                steady = 0
            elif box.locator("input[type=checkbox]").first.is_checked() == on:
                steady += 1
                if steady >= (5 if clicked else 2):   # นิ่งพอ ไม่มีหน้าต่างขึ้นตามหลัง
                    return
            elif time.time() - clicked > 2.5:
                box.locator("xm-ion-toggle").first.click(timeout=3000)
                clicked, steady = time.time(), 0
            self.p.wait_for_timeout(200)
        raise Stop("ตั้งโหมดคลิกเดียวไม่ได้")

    def one_click_off(self):
        """ปิดโหมดหลังส่ง ถ้าปิดไม่ได้ให้เตือน แต่ยังตรวจไม้ที่ส่งไปต่อ"""
        try:
            self.one_click(False)
        except Exception:
            print("  คำเตือน: ปิดโหมดคลิกเดียวไม่ได้ ระวังการกดเองบนหน้าเว็บ")

    def fill(self, box, text, want):
        box.click(timeout=5000)
        box.fill(text)
        box.press("Tab")
        self.p.wait_for_timeout(300)
        got = re.match(r"[\d,]+(?:\.\d+)?", box.input_value())
        if not got or abs(num(got[0]) - want) > 0.005:
            raise Stop(f"กรอกค่าไม่ตรง (ต้องการ {want} ได้ {box.input_value()})")

    def verify(self, side, oz, sl):
        """อ่านฟอร์มซ้ำก่อนกดส่ง: ฝั่งดูจากราคาบนปุ่มส่ง (ซื้อ = ask, ขาย = bid)"""
        r = self.p.evaluate("""()=>{const f=[...document.querySelectorAll('app-order-form')].find(e=>e.getBoundingClientRect().height>0);
 const v=q=>{const e=f.querySelector(q);return e?e.value:''}, x=q=>f.querySelector(q).innerText, c=q=>f.querySelector(q+' input[type=checkbox]').checked;
 const b=[...f.querySelectorAll('app-order-buttons button')].map(e=>e.innerText);
 return {bid:b[0],ask:b[1],submit:x('button[type=submit]'),oz:v('app-order-volume input'),sl:v("app-order-tpsl input[placeholder*='Stop Loss']"),
  tpsl:c('app-order-tpsl'),pending:c('app-pending-order')}}""")
        price = lambda s: num(s.split()[-1])
        ok = (price(r["submit"]) == price(r["ask" if side == "BUY" else "bid"]) != price(r["bid" if side == "BUY" else "ask"])
              and re.fullmatch(rf"{oz}\s+Troy Ounce\(s\)", r["oz"].replace(",", "").strip())
              and r["tpsl"] and not r["pending"] and r["sl"] and abs(num(r["sl"]) - sl) < 0.005)
        if not ok:
            raise Stop("ฟอร์มไม่ตรงกับคำสั่ง ไม่กดส่ง")

    def open(self, side, oz, sl_dist):
        """เปิด 1 ไม้พร้อม SL คืน (เลขไม้, SL)"""
        self.check()
        f = self.form
        before = set(self.positions())
        # ป๊อปอัปยืนยันของ XM ไม่แสดงใน Brave นี้ จึงใช้โหมดคลิกเดียว ต้องเปิดก่อนกรอก เพราะ XM ล้างฟอร์มเมื่อเปิด
        try:
            self.one_click(True)
            self.toggle(f.locator("app-pending-order"), False)
            f.locator("app-order-tabs button").filter(has_text="ปริมาณ").click(timeout=5000)
            f.locator("app-order-buttons button").nth(1 if side == "BUY" else 0).click(timeout=5000)
            self.fill(f.locator("app-order-volume input").first, str(oz), oz)
            self.toggle(f.locator("app-order-tpsl"), True)
            f.locator("app-order-tpsl button").filter(has_text="ราคา").first.click(timeout=5000)
            bid, ask = self.quote()
            sl = round(ask - sl_dist if side == "BUY" else bid + sl_dist, 2)
            self.fill(f.locator("app-order-tpsl input[placeholder*='Stop Loss']"), f"{sl:.2f}", sl)
            self.check()
            self.verify(side, oz, sl)
            f.locator("button[type=submit]").click(timeout=5000)   # ส่งจริง กดครั้งเดียว
            self.p.wait_for_timeout(300)
        finally:
            self.one_click_off()
        for _ in range(40):
            self.p.wait_for_timeout(250)
            now = self.positions()
            new = set(now) - before
            if new:
                ticket = new.pop()
                break
        else:
            raise Stop("ส่งคำสั่งแล้วแต่ไม่เห็นไม้ใหม่ จะตรวจอีกครั้งรอบหน้า")
        return ticket, sl

    def details(self, ticket):
        """กางการ์ดเพื่ออ่านราคาเปิดและ SL จริง"""
        for _ in range(4):
            info = self.positions().get(ticket, {}).get("info", {})
            if "ราคาเปิด" in info and "Take Profit/Stop Loss" in info:
                sl = info["Take Profit/Stop Loss"].split("/")[-1].strip()
                return num(info["ราคาเปิด"]), None if sl == "-" else num(sl)
            self.card(ticket).locator("ion-accordion").first.click(position={"x": 60, "y": 20}, timeout=5000)
            self.p.wait_for_timeout(800)
        raise Stop("อ่านรายละเอียดไม้ไม่ได้")

    def card(self, ticket):
        """การ์ดของไม้นี้ XM รวมหลายไม้เป็นกลุ่มที่พับไว้ จึงกางกลุ่มให้เห็นก่อน"""
        c = self.p.locator("app-position-card").filter(
            has=self.p.locator(f"ion-accordion[id='ion-accordion-0{ticket}']")).first
        for _ in range(3):
            if c.is_visible():
                return c
            group = self.p.locator("app-position-group-card").filter(has=c)
            if group.count():
                group.first.click(position={"x": 60, "y": 30}, timeout=5000)
            self.p.wait_for_timeout(900)
        raise Stop("กางรายการไม้ไม่ได้")

    def close(self, ticket):
        """ปิด 1 ไม้ คืนกำไร/ขาดทุนจริงจากยอดเงินที่เปลี่ยน"""
        self.check()
        try:
            self.one_click(True)
            card = self.card(ticket)
            pnl, before = self.positions()[ticket]["pnl"], self.money()[0]
            card.locator("button:has(ion-icon)").first.click(timeout=5000)   # ปุ่ม X ของไม้นี้
            for _ in range(48):
                self.p.wait_for_timeout(250)
                if ticket not in self.positions():
                    for _ in range(8):
                        after = self.money()[0]
                        if after != before:
                            return round(after - before, 2)
                        self.p.wait_for_timeout(250)
                    return pnl
        finally:
            self.one_click_off()
        raise Stop(f"ปิดไม้ {ticket} ไม่สำเร็จ")

    def close_many(self, tickets):
        """ปิดหลายไม้ต่อเนื่อง เปิดโหมดคลิกเดียวครั้งเดียว ส่งคืนทีละ (เลขไม้, กำไร/ขาดทุนจริง) เมื่อยืนยันแล้วว่าไม้นั้นปิด
        ไม้ที่หายไปก่อน (เช่นโดน SL) จะข้าม ให้ sync รอบหน้าบันทึก"""
        try:
            self.check()
            self.one_click(True)
            for ticket in tickets:
                self.check()
                row = self.p.locator(f"app-open-positions ion-accordion[id='ion-accordion-0{ticket}']")
                if not row.count():
                    continue
                card = self.card(ticket)
                pnl, before = num(card.locator("xm-pnl-value").first.inner_text(timeout=5000)), self.money()[0]
                card.locator("button:has(ion-icon)").first.click(timeout=5000)   # ปุ่ม X ของไม้นี้ กดครั้งเดียว
                end = time.time() + 12
                while time.time() < end:
                    self.p.wait_for_timeout(80)
                    if row.count():
                        continue
                    after = self.money()[0]
                    if after != before:   # การ์ดหายและยอดเงินเปลี่ยน = ปิดแล้ว
                        yield ticket, round(after - before, 2)
                        break
                    if time.time() > end - 10 and ticket not in self.positions():   # กำไรเป็น 0 พอดี
                        after = self.money()[0]
                        yield ticket, round(after - before, 2) if after != before else pnl
                        break
                else:
                    raise Stop(f"ปิดไม้ {ticket} ไม่สำเร็จ")
        finally:
            self.one_click_off()

class Trader:
    def __init__(self, data=DATA):
        self.data, self.file, self.log = data, data / "trade_state.json", data / "trades.csv"
        self.s = json.loads(self.file.read_text("utf-8")) if self.file.exists() else {}
        self.plan = None   # ไม้ที่ยังต้องทยอยเปิดในรอบนี้
        self.score, self.next_watch = None, 0   # คะแนนรอบล่าสุด, เวลาเช็กไม้ครั้งถัดไป
        for k, v in dict(day="", start=0.0, round=0, doubles=0, open={}, pending=None, halted="", pause={}, tp_n=0, basket=None, done=[], after=[], entered=0).items():
            self.s.setdefault(k, v)
        if MAX_MULT <= 1:
            self.s["doubles"] = 0   # เลิกทบ ล้างไม้แพ้ที่ค้างไว้

    def save(self):
        self.data.mkdir(exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.s, ensure_ascii=False), "utf-8")
        tmp.replace(self.file)

    def record(self, event, ticket, t, eq, pnl="", reason=""):
        try:
            new = not self.log.exists()
            with self.log.open("a", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(HEAD)
                w.writerow([datetime.now().strftime("%Y-%m-%d %H:%M:%S"), event, ticket, t["side"], t["oz"],
                            t["entry"], t["sl"], pnl, t["mult"], reason, eq])
        except PermissionError:
            print("บันทึก trades.csv ไม่ได้ ให้ปิดไฟล์ใน Excel ก่อน")

    def closed(self, ticket, pnl, eq, reason):
        t = self.s["open"].pop(ticket)
        if self.s["basket"]:
            self.s["basket"]["real"] += pnl
        end = None
        try:   # บันทึกไว้สรุป ผิดพลาดก็ไม่กระทบการปิดไม้
            self.s["done"].append(review.trade(ticket, t, pnl, reason, self.score))
            if not self.s["open"]:
                end = review.build(self.s["done"], self.s["basket"], self.log)
        except Exception as e:
            print("  บันทึกสรุปไม่ได้:", e)
        if not self.s["open"]:
            self.s["basket"], self.s["done"] = None, []   # ปิดหมดแล้ว ไม้ถัดไปเริ่มชุดใหม่
        if pnl < 0 and MAX_MULT > 1:
            self.s["doubles"] += 1   # แพ้ 1 ไม้ = ไม้ถัดไป 1 ไม้ใหญ่ขึ้น
        self.record("CLOSE", ticket, t, eq, round(pnl, 2), reason)
        self.save()
        print(f"  ปิด {t['side']} {t['oz']} ออนซ์ {pnl:+.2f}$ ({reason})")
        if end:
            self.finish(end)

    def finish(self, end):
        """จบชุด: เก็บลง reviews.jsonl และพิมพ์สรุป ไม่แก้กฎซื้อขาย"""
        try:
            review.add(self.data, end)
            t = end["trades"][-1]
            self.s["after"].append(dict(id=end["id"], side=t["side"], exit=t["exit"], dist=t["risk"] / t["oz"]))
            self.save()
            print(review.text(end))
            print(review.total(self.data))
        except Exception as e:
            print("  บันทึกสรุปไม่ได้:", e)

    def follow(self, bars):
        """ครบ 30 นาทีหลังจบชุด: บันทึกว่าราคาไปทางไหนต่อ"""
        try:
            for p in list(self.s["after"]):
                a = review.follow(p, bars)
                if a:
                    self.s["after"].remove(p)
                    self.save()
                    review.add(self.data, a)
                    print(review.after_text(p, a))
        except Exception as e:
            print("  บันทึกสรุปไม่ได้:", e)

    def sync(self, b, bars):
        """เทียบไม้ที่จำไว้กับไม้จริง: ไม้ที่หายไปคือโดน SL หรือถูกปิดเอง"""
        live = b.positions()
        eq = b.account()[0]
        o, pend = self.s["open"], self.s["pending"]
        if pend:   # คำสั่งรอบก่อนที่ไม่แน่ใจว่าเข้าไหม
            for ticket in set(live) - set(o) - set(pend["before"]):
                self.adopt(b, ticket, pend, eq)
                break
            self.s["pending"] = None
            self.save()
        for ticket in [k for k in o if k not in live]:
            t = o[ticket]
            k = 1 if t["side"] == "BUY" else -1
            hit = any(x[0] + 300 > t["seen"] and (x[3] <= t["sl"] if k > 0 else x[2] + 1 >= t["sl"]) for x in bars)
            pnl = (t["sl"] - t["entry"]) * k * t["oz"] if hit else t["pnl"]
            self.closed(ticket, pnl, eq, "โดน SL (ประมาณ)" if hit else "ปิดนอกโปรแกรม (ประมาณ)")
        for ticket in o:
            o[ticket]["pnl"], o[ticket]["seen"] = live[ticket]["pnl"], int(time.time())
        self.save()
        return live, eq

    def adopt(self, b, ticket, want, eq):
        """บันทึกไม้ใหม่ ถ้าไม่มี SL จริงให้ปิดทันทีและหยุดระบบ"""
        t = dict(side=want["side"], oz=want["oz"], mult=want["mult"], entry=0, sl=0, pnl=0.0, seen=int(time.time()),
                 opened=int(time.time()), score=self.score)
        self.s["open"][ticket] = t
        self.s["pending"] = None
        if self.plan:   # นับโควตาของรอบนี้ รวมไม้ที่เพิ่งพบว่าเข้าจริง
            self.plan["done"] += 1
            self.s["entered"] = self.plan["slot"] * 300
        if want["mult"] > 1:
            self.s["doubles"] = max(0, self.s["doubles"] - 1)
        self.save()
        entry, sl = b.details(ticket)
        t["entry"], t["sl"] = entry, sl or 0
        if self.plan:
            t["place"] = review.place(t["side"], entry, self.plan["bars"])
        self.record("OPEN", ticket, t, eq)
        self.save()
        if not sl:
            self.closed(ticket, b.close(ticket), eq, "ไม่มี SL")
            self.s["halted"] = "ไม้ที่เปิดไม่มี SL"
            self.save()
            raise Stop("ไม้ที่เปิดไม่มี SL จึงปิดทันทีและหยุดเปิดไม้ใหม่ (ลบ halted ใน trade_state.json เพื่อเริ่มใหม่)")

    def run(self, b, a, d, m5, slot):
        """1 รอบ 5 นาที เรียกซ้ำในรอบเดิมจะไม่ทำอะไร และไม่โยน error ออกไป"""
        self.score = a["score"]
        self.follow(m5)
        if self.s["round"] == slot:
            return
        self.plan = None
        try:
            self.step(b, a, d, m5, slot)
        except Stop as e:
            print("  หยุดส่งคำสั่งรอบนี้:", e)
        except Exception as e:   # หน้าเว็บไม่ตอบสนอง: ไม่กดซ้ำ รอรอบหน้า
            print("  หยุดส่งคำสั่งรอบนี้:", (str(e).splitlines() or [type(e).__name__])[0])

    def full(self, held, eq, oz, dist):
        """ถ้าเปิดไม้นี้แล้วเกินจำนวนไม้หรือความเสี่ยงรวมสูงสุด คืนข้อความ ไม่งั้นคืน "" """
        if held >= MAX_TRADES:
            return f"ถืออยู่ {held} ไม้ ถึงเพดาน {MAX_TRADES} ไม้แล้ว หยุดซื้อเพิ่มจนกว่าไม้เก่าจะปิด"
        risk = sum(abs(t["entry"] - t["sl"]) * t["oz"] for t in self.s["open"].values())
        cap = eq * MAX_RISK_PCT / 100
        return f"ความเสี่ยงรวม {risk:,.0f}$ ใกล้ถึงเพดาน {cap:,.0f}$ ({MAX_RISK_PCT:g}%) หยุดซื้อเพิ่มจนกว่าไม้เก่าจะปิด" if risk + oz * dist > cap else ""

    def watch_due(self, sig, now=None):
        """ถึงเวลาเช็กไม้หรือยัง เว้นช่วงที่ start กำลังอ่านกราฟบนแท็บเดียวกัน"""
        now = now or time.time()
        if not self.s["open"] or self.score is None or now < self.next_watch:
            return False
        return now % 300 < 285 and (sig["slot"] == now // 300 or now - sig["time"] > 420)

    def basket(self, eq):
        """อัปเดตกำไรรวมของชุด คืนเหตุผลที่ต้องปิดทุกไม้ เมื่อสั่งแล้วจำไว้จนปิดครบ แม้ราคาเด้งหรือเปิดโปรแกรมใหม่"""
        o = self.s["open"].values()
        flo = sum(t["pnl"] for t in o)
        k = self.s["basket"]
        if not k:   # ชุดใหม่ หรือไม้ที่ค้างจากโค้ดเก่า: ประมาณยอดจากกำไรสูงสุดของแต่ละไม้
            k = self.s["basket"] = dict(eq=eq - flo, real=0.0, cut="",
                                        peak=sum(t.get("best", 0) * abs(t["entry"] - t["sl"]) * t["oz"] for t in o))
        gain = k["real"] + flo
        k["peak"] = max(k["peak"], gain)
        k["cut"] = k["cut"] or judge_all(gain, k["peak"], k["eq"])
        line = f"  ปิดหมดที่ {k['peak'] * (1 - ALL_GIVE):+,.2f}$" if ALL_FROM and k["peak"] >= k["eq"] * ALL_FROM / 100 else f"  ปิดหมดที่ {-k['eq'] * ALL_LOSS / 100:+,.2f}$" if ALL_LOSS else ""
        print(f"  รวมชุด {gain:+,.2f}$  สูงสุด {k['peak']:+,.2f}${line}")
        return k["cut"]

    def busy(self):
        """ใกล้เวลาที่ start จะอ่านกราฟบนแท็บเดียวกัน"""
        return time.time() % 300 >= 280

    def closing(self, b, tickets):
        """ปิดต่อเนื่อง หยุดเมื่อใกล้เวลาที่ start จะใช้แท็บ และปิดโหมดคลิกเดียวเสมอ"""
        if not tickets:
            return
        with closing(b.close_many(list(tickets))) as done:
            for x in done:
                yield x
                if self.busy():
                    print("  ใกล้รอบ log ของ start พักไว้ก่อน แล้วเช็กต่อรอบหน้า")
                    return

    def watch(self, b, now=None):
        """ประเมินทุกไม้ที่ถืออยู่ แล้วปิดไม้ที่น่าจะแพ้หรือกำลังคืนกำไร ไม่โยน error ออกไป"""
        now = now or time.time()
        self.next_watch = now + WATCH_SEC
        try:
            b.check()
            live, eq, out = b.positions(), b.account()[0], []
            rows = {}   # ไม้ที่ถือต่อ รวมเป็นบรรทัดเดียวต่อรอบที่เปิด
            for ticket, t in self.s["open"].items():
                risk = abs(t["entry"] - t["sl"]) * t["oz"]
                if ticket not in live or not t["sl"] or not risk:   # ไม้ที่หายไปให้ sync รอบหน้าบันทึก
                    continue
                t["pnl"], t["seen"] = live[ticket]["pnl"], int(now)
                r, s = t["pnl"] / risk, self.score * (1 if t["side"] == "BUY" else -1)
                t["best"] = max(t.get("best", 0), r)
                if "tp" not in t:   # แจกเป้าวนตามลำดับที่เปิด
                    t["tp"] = TP_STEPS[self.s["tp_n"] % len(TP_STEPS)]
                    self.s["tp_n"] += 1
                win, why = win_pct(r, s), judge(r, t["best"], s, t["tp"])
                if why:
                    out.append((ticket, t["side"], why))
                else:
                    rows.setdefault((t.get("opened", 0) // 300 * 300, t["side"]), []).append((t["entry"], t["pnl"], r, win))
            print(f"\n[{datetime.now():%H:%M:%S}] ถือ {len(self.s['open'])} ไม้  คะแนน {self.score:+d}")
            cut = self.basket(eq)
            for (at, side), g in sorted(rows.items()):
                n = len(g)
                print(f"  {datetime.fromtimestamp(at).strftime('%H:%M') if at else '--:--'} {side:<4} {n:>2} ไม้ @{sum(x[0] for x in g) / n:,.2f}"
                      f" {sum(x[1] for x in g):>+9,.2f}$ {sum(x[2] for x in g) / n:>+6.2f}R  โอกาสกำไร {sum(x[3] for x in g) / n:.0f}%")
            if cut:
                print(f"  >>> {cut}")
            else:
                for why in dict.fromkeys(x[2] for x in out):
                    print(f"  >>> ปิด {sum(x[2] == why for x in out)} ไม้: {why}")
                if not out:
                    print("  ถือต่อทุกไม้")
            if cut:
                out = [(k, t["side"], cut) for k, t in self.s["open"].items() if k in live]
                self.plan = None
                for _, side, _ in out:   # พักก่อนเริ่มปิด กันเปิดเพิ่มระหว่างที่ยังปิดไม่ครบ
                    self.s["pause"][side] = int(now) + COOL_MIN * 60
                self.next_watch = now + 10   # ถ้าปิดไม่ครบ กลับมาปิดต่อเร็ว
            self.save()
            if out and self.busy():
                print("  ใกล้รอบ log ของ start พักไว้ก่อน แล้วเช็กต่อรอบหน้า")
                return
            info, began, n = {k: (side, why) for k, side, why in out}, time.time(), 0
            for ticket, pnl in self.closing(b, info):
                side, why = info[ticket]
                n += 1
                if why != FADE:   # เก็บกำไรเพราะแนวโน้มหมดแรงไม่ต้องพัก มีสัญญาณใหม่เปิดได้เลย
                    self.s["pause"][side] = int(now) + COOL_MIN * 60
                if self.plan and self.plan["side"] == side and COOL_MIN and why != FADE:
                    self.plan = None
                self.closed(ticket, pnl, eq, why)
            if n > 1:
                print(f"  ปิด {n} ไม้ ใช้ {time.time() - began:.0f} วินาที")
        except Exception as e:
            print("  เช็กไม้ไม่สำเร็จ ลองใหม่ครั้งหน้า:", (str(e).splitlines() or [type(e).__name__])[0])

    def step(self, b, a, d, m5, slot):
        s = self.s
        b.check()
        s["round"] = slot
        self.save()
        print("--- เทรดบัญชีทดลอง ---")
        live, eq = self.sync(b, m5)
        today = datetime.now().strftime("%Y-%m-%d")
        if s["day"] != today:
            s["day"], s["start"] = today, eq
            self.save()

        # 1) ถือให้นาน: ปิดเมื่อแนวโน้มกลับข้างชัด หรือมีกำไรแล้วแนวโน้มหมดแรง นอกนั้นถือต่อจนโดน SL
        out = {}
        for ticket, t in s["open"].items():
            k = 1 if t["side"] == "BUY" else -1
            why = "แนวโน้มกลับข้าง" if a["score"] * k <= -REVERSE else \
                  FADE if t["pnl"] > 0 and a["score"] * k <= 0 else ""
            if why:
                out[ticket] = why
        for ticket, pnl in self.closing(b, out):
            self.closed(ticket, pnl, eq, out[ticket])
        live, eq = self.sync(b, m5)

        # 2) เปิดไม้ใหม่
        change = eq - s["start"]
        limit = -s["start"] * DAILY_LOSS_PCT / 100
        print(f"  equity {eq:,.2f}$  วันนี้ {change:+,.2f}$ (หยุดที่ {limit:,.2f}$)  ถืออยู่ {len(live)} ไม้")
        if s["halted"]:
            raise Stop("ระบบถูกหยุดไว้: " + s["halted"])
        if change <= limit:
            raise Stop("ขาดทุนถึงขีดจำกัดของวันนี้แล้ว")
        if d["side"] != "รอ":
            side, target = d["side"], SIGNAL_TRADES
        else:
            stop = [w for w in d["wait"] if w in NEVER]
            if stop:
                print("  ไม่เปิดไม้ใหม่:", ", ".join(stop))
                return
            lean = a["score"] or a["m5"] or a["lean"]
            side, target = "BUY" if lean > 0 else "SELL", WEAK_TRADES
            if any(t["side"] != side for t in s["open"].values()):
                print("  ไม่มีสัญญาณ และไม้ที่ถืออยู่เป็นฝั่งตรงข้าม ไม่เปิดเพิ่ม")
                return
        if s["basket"] and s["basket"]["cut"]:
            print("  กำลังปิดทุกไม้ ยังไม่เปิดไม้ใหม่")
            return
        until = s["pause"].get(side, 0)
        if time.time() < until:
            print(f"  เพิ่งตัดไม้ {side} พักฝั่งนี้ถึง {datetime.fromtimestamp(until):%H:%M}")
            return
        ready = s["entered"] + ENTRY_GAP * 60
        if slot * 300 < ready:
            print(f"  เพิ่งเปิดไม้ไป เว้น {ENTRY_GAP} นาที เปิดรอบใหม่ได้ {datetime.fromtimestamp(ready):%H:%M}")
            return
        far = review.place(side, m5[-1][4], m5) if FAR and m5 else None
        if far is not None and far >= FAR:
            print(f"  ราคาอยู่ใกล้{'ยอด' if side == 'BUY' else 'ก้น'}ของ 1 ชม. ({far:.0%} ของช่วง) ไม่เปิด {side} รอรอบหน้า")
            return
        dist = SL_ATR * a["atr"]
        base = int(eq * ROUND_RISK_PCT / 100 / SIGNAL_TRADES / dist)
        if base < 1:
            raise Stop("เงินไม่พอสำหรับไม้ขั้นต่ำ 1 ออนซ์ตามความเสี่ยงที่ตั้งไว้")
        full = self.full(len(live), eq, base * (MAX_MULT if s["doubles"] > 0 else 1), dist)
        if full:
            print("  " + full)
            return
        self.plan = dict(slot=slot, side=side, target=target, done=0, dist=dist, base=base, bars=m5, tries=0, next=0, until=(slot + 1) * 300 - 15)
        print(f"  {'ตามสัญญาณ' if target == SIGNAL_TRADES else 'ไม่มีสัญญาณ เอนไปทาง'} {side}: ทยอยเปิดเพิ่ม {target} ไม้ในรอบนี้")

    def due(self, now=None):
        """ถึงเวลาเปิดไม้ถัดไปของรอบนี้หรือยัง"""
        now, p = now or time.time(), self.plan
        if p and now >= p["until"]:
            print("  หมดเวลารอบนี้ ไม้ที่เหลือประเมินใหม่รอบหน้า")
            self.plan = p = None
        return bool(p) and now >= p["next"]

    def tick(self, b, now=None):
        """เปิด 1 ไม้ตามแผน แล้วเว้นช่วงกระจายให้ครบก่อนหมดรอบ ไม่โยน error ออกไป"""
        p = self.plan
        try:
            left = self.open_one(b, p)
            if left <= 0:
                print(f"  เปิดครบ {p['target']} ไม้ของรอบนี้แล้ว")
                self.plan = None
            else:
                now = now or time.time()
                p["next"] = now + min(30, max(0, (p["until"] - now) / left - 8))
        except Exception as e:
            p["tries"] += 1
            p["next"] = (now or time.time()) + 10
            print("  เปิดไม้ไม่สำเร็จ:", (str(e).splitlines() or [type(e).__name__])[0])
            if self.s["halted"] or p["tries"] >= MAX_TRIES:
                print("  หยุดเปิดไม้รอบนี้")
                self.plan = None

    def open_one(self, b, p):
        """คืนจำนวนไม้ที่ยังเปิดได้ในรอบนี้"""
        s = self.s
        b.check()
        if s["pending"]:   # ครั้งก่อนไม่แน่ใจว่าคำสั่งเข้าไหม ตรวจก่อน ไม่กดซ้ำ
            self.sync(b, p["bars"])
        live, eq = b.positions(), b.account()[0]
        if p["done"] >= p["target"]:
            return 0
        if eq - s["start"] <= -s["start"] * DAILY_LOSS_PCT / 100:
            p["tries"] = MAX_TRIES
            raise Stop("ขาดทุนถึงขีดจำกัดของวันนี้แล้ว")
        mult = MAX_MULT if s["doubles"] > 0 else 1
        full = self.full(len(live), eq, p["base"] * mult, p["dist"])
        if full:
            p["tries"] = MAX_TRIES
            raise Stop(full)
        want = dict(side=p["side"], oz=p["base"] * mult, mult=mult)
        s["pending"] = dict(want, before=list(live))
        self.save()
        ticket, _sl = b.open(want["side"], want["oz"], p["dist"])
        self.adopt(b, ticket, want, eq)
        t = s["open"][ticket]
        print(f"  [{p['done']}/{p['target']} ถือรวม {len(live) + 1}] เปิด {t['side']} {t['oz']} ออนซ์ ที่ {t['entry']:,.2f} SL {t['sl']:,.2f}" + (" (ทบ)" if mult > 1 else ""))
        return p["target"] - p["done"]

def prepare(page):
    """พาแท็บไปหน้ารายการไม้ คืน True ถ้าเพิ่งเปลี่ยนหน้า"""
    if "/trades/positions" in page.url and page.locator("app-order-form:visible").count():
        return False
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    page.locator("app-order-form:visible").first.wait_for(timeout=30000)
    page.wait_for_timeout(5000)
    return True

def read_signal(xm):
    try:
        return json.loads(xm.SIGNAL.read_text("utf-8"))
    except (OSError, ValueError):
        return None

def dock(xm, start):
    """แบ่งช่องขวา: start ครึ่งบน trade ครึ่งล่าง"""
    u = xm.user32()
    me = xm.console(u)
    if not me or not start or me == start or not u.IsWindow(start):
        return
    x0, y0, x1, y1 = xm.work_area(u, start)
    x, y = x0 + int((x1 - x0) * xm.BRAVE_WIDTH), (y0 + y1) // 2
    xm.place(u, start, x, y0, x1 - x, y - y0)
    xm.place(u, me, x, y, x1 - x, y1 - y)

def main():
    import report
    import xm_reader as xm
    from playwright.sync_api import sync_playwright, Error
    lock = socket.socket()   # กันเปิด trade ซ้อนกัน 2 หน้าต่าง
    try:
        lock.bind(("127.0.0.1", 9224))
    except OSError:
        sys.exit("trade เปิดอยู่แล้วในอีกหน้าต่าง")
    print("โหมดเทรด: บัญชีทดลองเท่านั้น (กด Ctrl+C เพื่อหยุด ไม้ที่ค้างยังมี SL)")
    bot = Trader()
    with sync_playwright() as p:
        browser = xm.connect(p, Error)
        ctx = browser.contexts[0]
        sig = read_signal(xm)
        seen, heard, window = sig and sig["slot"], time.time(), None   # รอบที่ log ไปก่อนแล้วไม่เทรด
        reported = None   # ยอดเงินตอนทำรายงานล่าสุด
        print("รอรอบ log ถัดไปของ start")
        while True:
            if not browser.is_connected() or not ctx.pages:
                print("หน้าต่าง Brave ถูกปิด จบการทำงาน"); return
            try:
                ctx.pages[0].wait_for_timeout(1000)
                sig = read_signal(xm)
                if sig and sig["window"] != window:   # start เพิ่งเปิดหรือเปิดใหม่
                    window = sig["window"]
                    dock(xm, window)
                if sig and sig["slot"] != seen and time.time() - sig["time"] < 90:
                    seen, heard = sig["slot"], time.time()
                    print(f"\n{datetime.now():%H:%M:%S} start log รอบใหม่: {sig['side']} (คะแนน {sig['score']:+d})")
                    page = xm.find_chart(ctx, Error)
                    if not page:
                        print("  ไม่เห็นกราฟ GOLD ข้ามรอบนี้")
                        continue
                    prepare(page)
                    broker = Broker(page)
                    bot.run(broker, sig, sig, sig["bars"], sig["slot"])
                    balance = broker.money()[0]
                    if balance != reported:   # มีไม้ปิดใหม่ (รวมไม้ที่โดน SL หรือกดเอง) ค่อยอัปเดตรายงาน
                        try:
                            print("  " + report.update(browser))
                            reported = balance
                        except report.ReportError as e:
                            print("  รายงาน:", e)
                elif sig and bot.watch_due(sig):
                    page = xm.find_chart(ctx, Error)
                    if not page:
                        bot.next_watch = time.time() + 10
                        continue
                    prepare(page)
                    bot.watch(Broker(page))
                elif bot.due():
                    page = xm.find_chart(ctx, Error)
                    if not page:
                        bot.plan["next"] = time.time() + 10
                        continue
                    prepare(page)
                    bot.tick(Broker(page))
                elif time.time() - heard > 420:
                    heard = time.time()
                    print(f"{datetime.now():%H:%M:%S} ไม่ได้รับรอบ log จาก start ให้เช็กว่า start.bat เปิดอยู่ (ไม้ที่ค้างยังมี SL แต่ไม่มีการประเมิน)")
            except (Error, OSError, Stop) as e:
                print("  ข้ามรอบนี้:", (str(e).splitlines() or [""])[0])
                time.sleep(2)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nหยุดแล้ว ไม้ที่ค้างยังเปิดอยู่พร้อม SL")
