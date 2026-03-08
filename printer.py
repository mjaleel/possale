"""
printer.py — طباعة الفاتورة
يدعم: USB (python-escpos) و COM Port (بلوتوث كـ Serial Port)
"""
import traceback
from database import get_db

def get_settings():
    conn = get_db()
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    conn.close()
    return {r["key"]: r["value"] for r in rows}

def format_receipt_lines(sale: dict, items: list, settings: dict) -> list:
    """تحضير أسطر الفاتورة كنصوص"""
    W = 32  # عرض الطابعة الحرارية (حروف)
    lines = []

    def center(text, width=W):
        text = str(text)
        pad = max(0, width - len(text))
        return " " * (pad // 2) + text

    def cols(left, right, width=W):
        left, right = str(left), str(right)
        space = max(1, width - len(left) - len(right))
        return left + " " * space + right

    lines.append(center(settings.get("shop_name", "متجري")))
    phone = settings.get("shop_phone", "")
    address = settings.get("shop_address", "")
    if phone:
        lines.append(center(phone))
    if address:
        lines.append(center(address))
    lines.append("-" * W)
    lines.append(f"فاتورة رقم: {sale['id']}")
    lines.append(f"التاريخ:   {sale['date'][:16]}")
    lines.append("-" * W)

    for item in items:
        name = item["name"][:18]
        qty_price = f"{item['qty']} x {int(item['price'])}"
        total = int(item["qty"] * item["price"])
        lines.append(name)
        lines.append(cols(qty_price, f"{total:,}"))

    lines.append("-" * W)
    if sale.get("discount", 0) > 0:
        lines.append(cols("المجموع:", f"{int(sale['subtotal']):,}"))
        lines.append(cols("الخصم:", f"-{int(sale['discount']):,}"))
    lines.append(cols("الإجمالي:", f"{int(sale['total']):,} {settings.get('currency','د.ع')}"))
    lines.append("-" * W)
    footer = settings.get("receipt_footer", "شكراً لزيارتكم")
    if footer:
        lines.append(center(footer))
    lines.append("")
    lines.append("")
    return lines

def print_usb(lines: list, settings: dict) -> dict:
    """طباعة عبر USB باستخدام python-escpos"""
    try:
        from escpos.printer import Usb
        vendor  = int(settings.get("printer_usb_vendor",  "0x04b8"), 16)
        product = int(settings.get("printer_usb_product", "0x0e15"), 16)
        p = Usb(vendor, product, 0)
        for line in lines:
            p.text(line + "\n")
        p.cut()
        p.close()
        return {"ok": True}
    except ImportError:
        return {"ok": False, "error": "python-escpos غير مثبتة. شغّل: pip install python-escpos"}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def print_com(lines: list, settings: dict) -> dict:
    """طباعة عبر COM Port (بلوتوث أو USB Serial)"""
    try:
        import serial
        port = settings.get("printer_com_port", "COM3")
        with serial.Serial(port, baudrate=9600, timeout=2) as ser:
            for line in lines:
                ser.write((line + "\n").encode("cp864", errors="replace"))
            # ESC/POS cut command
            ser.write(b"\x1d\x56\x41\x00")
        return {"ok": True}
    except ImportError:
        return {"ok": False, "error": "pyserial غير مثبتة. شغّل: pip install pyserial"}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def print_receipt(sale: dict, items: list) -> dict:
    """الدالة الرئيسية — تختار USB أو COM تلقائياً"""
    try:
        settings = get_settings()
        lines = format_receipt_lines(sale, items, settings)
        printer_type = settings.get("printer_type", "usb")

        if printer_type == "usb":
            return print_usb(lines, settings)
        elif printer_type == "com":
            return print_com(lines, settings)
        else:
            return {"ok": False, "error": f"نوع طابعة غير معروف: {printer_type}"}
    except Exception:
        return {"ok": False, "error": traceback.format_exc()}

def test_printer() -> dict:
    """اختبار الطابعة بطباعة نص تجريبي"""
    try:
        settings = get_settings()
        test_lines = [
            "*** اختبار الطابعة ***",
            f"المحل: {settings.get('shop_name','')}",
            "الطابعة تعمل بشكل صحيح",
            "",
            "",
        ]
        printer_type = settings.get("printer_type", "usb")
        if printer_type == "usb":
            return print_usb(test_lines, settings)
        else:
            return print_com(test_lines, settings)
    except Exception:
        return {"ok": False, "error": traceback.format_exc()}
