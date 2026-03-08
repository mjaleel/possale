from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel
from typing import List, Optional
import os, traceback, io
from database import get_db, init_db
from printer import print_receipt, test_printer

# ── تهيئة ──────────────────────────────────────────────
app = FastAPI(title="نظام نقطة البيع")
BASE = os.path.dirname(__file__)
init_db()

# ── Models ──────────────────────────────────────────────
class Product(BaseModel):
    barcode: str
    name: str
    price: float
    cost: float
    stock: float
    unit: str = "قطعة"

class SaleItem(BaseModel):
    barcode: str
    name: str
    qty: float
    price: float
    cost: float = 0

class SaleRequest(BaseModel):
    items: List[SaleItem]
    discount: float = 0
    note: str = ""

class PurchaseItem(BaseModel):
    barcode: str
    name: str
    qty: float
    cost: float

class PurchaseRequest(BaseModel):
    supplier: str = ""
    note: str = ""
    items: List[PurchaseItem]

class SettingsUpdate(BaseModel):
    key: str
    value: str

class PrintRequest(BaseModel):
    sale_id: int

# ── Static files ────────────────────────────────────────
app.mount("/static", StaticFiles(directory=os.path.join(BASE, "static")), name="static")

@app.get("/")
def root():
    return FileResponse(os.path.join(BASE, "static", "index.html"))

# ════════════════════════════════════════════════════════
# PRODUCTS
# ════════════════════════════════════════════════════════
@app.get("/api/products")
def get_products(q: str = ""):
    conn = get_db()
    if q:
        rows = conn.execute(
            "SELECT * FROM products WHERE name LIKE ? OR barcode LIKE ? ORDER BY name",
            (f"%{q}%", f"%{q}%")
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM products ORDER BY name").fetchall()
    conn.close()
    return [dict(r) for r in rows]

@app.get("/api/products/{barcode}")
def get_product(barcode: str):
    conn = get_db()
    row = conn.execute("SELECT * FROM products WHERE barcode=?", (barcode,)).fetchone()
    conn.close()
    if not row:
        raise HTTPException(404, "المنتج غير موجود")
    return dict(row)

@app.post("/api/products")
def add_product(p: Product):
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO products(barcode,name,price,cost,stock,unit) VALUES(?,?,?,?,?,?)",
            (p.barcode, p.name, p.price, p.cost, p.stock, p.unit)
        )
        conn.commit()
        return {"ok": True, "barcode": p.barcode}
    except Exception as e:
        raise HTTPException(400, str(e))
    finally:
        conn.close()

@app.put("/api/products/{barcode}")
def update_product(barcode: str, p: Product):
    conn = get_db()
    conn.execute(
        "UPDATE products SET name=?,price=?,cost=?,stock=?,unit=? WHERE barcode=?",
        (p.name, p.price, p.cost, p.stock, p.unit, barcode)
    )
    conn.commit()
    conn.close()
    return {"ok": True}

@app.delete("/api/products/{barcode}")
def delete_product(barcode: str):
    conn = get_db()
    conn.execute("DELETE FROM products WHERE barcode=?", (barcode,))
    conn.commit()
    conn.close()
    return {"ok": True}

# ════════════════════════════════════════════════════════
# SALES
# ════════════════════════════════════════════════════════
@app.post("/api/sales")
def create_sale(req: SaleRequest):
    if not req.items:
        raise HTTPException(400, "السلة فارغة")
    conn = get_db()
    try:
        # ── فحص المخزون ──
        stock_errors = []
        for item in req.items:
            row = conn.execute(
                "SELECT name, stock FROM products WHERE barcode=?", (item.barcode,)
            ).fetchone()
            if row and row["stock"] < item.qty:
                stock_errors.append(
                    f"{row['name']}: المتوفر {row['stock']:.4g}، طلبت {item.qty:.4g}"
                )
        if stock_errors:
            conn.close()
            raise HTTPException(400, "مخزون غير كافٍ: " + " | ".join(stock_errors))

        subtotal = sum(i.qty * i.price for i in req.items)
        total = max(0, subtotal - req.discount)
        cur = conn.execute(
            "INSERT INTO sales(subtotal,discount,total,note) VALUES(?,?,?,?)",
            (subtotal, req.discount, total, req.note)
        )
        sale_id = cur.lastrowid
        for item in req.items:
            conn.execute(
                "INSERT INTO sale_items(sale_id,barcode,name,qty,price,cost) VALUES(?,?,?,?,?,?)",
                (sale_id, item.barcode, item.name, item.qty, item.price, item.cost)
            )
            # تحديث المخزون
            conn.execute(
                "UPDATE products SET stock = stock - ? WHERE barcode=?",
                (item.qty, item.barcode)
            )
        conn.commit()
        return {"ok": True, "sale_id": sale_id, "total": total}
    except Exception:
        conn.rollback()
        raise HTTPException(500, traceback.format_exc())
    finally:
        conn.close()

@app.get("/api/sales")
def get_sales(date_from: str = "", date_to: str = "", limit: int = 100):
    conn = get_db()
    query = "SELECT * FROM sales WHERE 1=1"
    params = []
    if date_from:
        query += " AND date >= ?"
        params.append(date_from)
    if date_to:
        query += " AND date <= ?"
        params.append(date_to + " 23:59:59")
    query += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(query, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]

@app.get("/api/sales/{sale_id}")
def get_sale(sale_id: int):
    conn = get_db()
    sale = conn.execute("SELECT * FROM sales WHERE id=?", (sale_id,)).fetchone()
    if not sale:
        raise HTTPException(404, "الفاتورة غير موجودة")
    items = conn.execute("SELECT * FROM sale_items WHERE sale_id=?", (sale_id,)).fetchall()
    conn.close()
    return {"sale": dict(sale), "items": [dict(i) for i in items]}

@app.delete("/api/sales/{sale_id}")
def delete_sale(sale_id: int):
    conn = get_db()
    try:
        # إرجاع المخزون
        items = conn.execute("SELECT * FROM sale_items WHERE sale_id=?", (sale_id,)).fetchall()
        for item in items:
            conn.execute(
                "UPDATE products SET stock = stock + ? WHERE barcode=?",
                (item["qty"], item["barcode"])
            )
        conn.execute("DELETE FROM sales WHERE id=?", (sale_id,))
        conn.commit()
        return {"ok": True}
    except Exception:
        conn.rollback()
        raise HTTPException(500, traceback.format_exc())
    finally:
        conn.close()

# ════════════════════════════════════════════════════════
# PURCHASES
# ════════════════════════════════════════════════════════
@app.post("/api/purchases")
def create_purchase(req: PurchaseRequest):
    if not req.items:
        raise HTTPException(400, "لا توجد أصناف")
    conn = get_db()
    try:
        total = sum(i.qty * i.cost for i in req.items)
        cur = conn.execute(
            "INSERT INTO purchases(supplier,total,note) VALUES(?,?,?)",
            (req.supplier, total, req.note)
        )
        purchase_id = cur.lastrowid
        for item in req.items:
            conn.execute(
                "INSERT INTO purchase_items(purchase_id,barcode,name,qty,cost) VALUES(?,?,?,?,?)",
                (purchase_id, item.barcode, item.name, item.qty, item.cost)
            )
            # تحديث المخزون وسعر التكلفة
            exists = conn.execute("SELECT barcode FROM products WHERE barcode=?", (item.barcode,)).fetchone()
            if exists:
                conn.execute(
                    "UPDATE products SET stock=stock+?, cost=? WHERE barcode=?",
                    (item.qty, item.cost, item.barcode)
                )
            else:
                conn.execute(
                    "INSERT INTO products(barcode,name,price,cost,stock) VALUES(?,?,?,?,?)",
                    (item.barcode, item.name, item.cost * 1.2, item.cost, item.qty)
                )
        conn.commit()
        return {"ok": True, "purchase_id": purchase_id, "total": total}
    except Exception:
        conn.rollback()
        raise HTTPException(500, traceback.format_exc())
    finally:
        conn.close()

@app.get("/api/purchases")
def get_purchases(limit: int = 100):
    conn = get_db()
    rows = conn.execute("SELECT * FROM purchases ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

@app.get("/api/purchases/{purchase_id}")
def get_purchase(purchase_id: int):
    conn = get_db()
    po = conn.execute("SELECT * FROM purchases WHERE id=?", (purchase_id,)).fetchone()
    if not po:
        raise HTTPException(404, "أمر الشراء غير موجود")
    items = conn.execute("SELECT * FROM purchase_items WHERE purchase_id=?", (purchase_id,)).fetchall()
    conn.close()
    return {"purchase": dict(po), "items": [dict(i) for i in items]}

# ════════════════════════════════════════════════════════
# REPORTS
# ════════════════════════════════════════════════════════
@app.get("/api/reports/summary")
def report_summary(period: str = "today"):
    conn = get_db()
    if period == "today":
        date_filter = "date(date) = date('now','localtime')"
    elif period == "week":
        date_filter = "date(date) >= date('now','localtime','-7 days')"
    elif period == "month":
        date_filter = "strftime('%Y-%m', date) = strftime('%Y-%m', 'now','localtime')"
    else:
        date_filter = "1=1"

    sales_row = conn.execute(f"""
        SELECT COUNT(*) as count, COALESCE(SUM(total),0) as revenue,
               COALESCE(SUM(discount),0) as discounts
        FROM sales WHERE {date_filter}
    """).fetchone()

    profit_row = conn.execute(f"""
        SELECT COALESCE(SUM((si.price - si.cost) * si.qty), 0) as profit
        FROM sale_items si
        JOIN sales s ON s.id = si.sale_id
        WHERE {date_filter}
    """).fetchone()

    purchases_row = conn.execute(f"""
        SELECT COUNT(*) as count, COALESCE(SUM(total),0) as total
        FROM purchases WHERE {date_filter}
    """).fetchone()

    low_stock = conn.execute("""
        SELECT COUNT(*) as cnt FROM products
        WHERE stock <= (SELECT CAST(value AS REAL) FROM settings WHERE key='low_stock_threshold')
    """).fetchone()

    top_products = conn.execute(f"""
        SELECT si.name, SUM(si.qty) as qty, SUM(si.qty*si.price) as revenue
        FROM sale_items si JOIN sales s ON s.id=si.sale_id
        WHERE {date_filter}
        GROUP BY si.barcode ORDER BY revenue DESC LIMIT 5
    """).fetchall()

    conn.close()
    return {
        "sales_count": sales_row["count"],
        "revenue": sales_row["revenue"],
        "discounts": sales_row["discounts"],
        "profit": profit_row["profit"],
        "purchases_count": purchases_row["count"],
        "purchases_total": purchases_row["total"],
        "low_stock_count": low_stock["cnt"],
        "top_products": [dict(r) for r in top_products],
    }

@app.get("/api/reports/low-stock")
def low_stock_report():
    conn = get_db()
    rows = conn.execute("""
        SELECT * FROM products
        WHERE stock <= (SELECT CAST(value AS REAL) FROM settings WHERE key='low_stock_threshold')
        ORDER BY stock ASC
    """).fetchall()
    conn.close()
    return [dict(r) for r in rows]

@app.get("/api/reports/export-excel")
def export_excel(date_from: str = "", date_to: str = "", report_type: str = "sales"):
    """تصدير التقارير إلى Excel"""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import (PatternFill, Font, Alignment,
                                      Border, Side)
        from openpyxl.utils import get_column_letter
    except ImportError:
        raise HTTPException(500, "openpyxl غير مثبتة. شغّل: pip install openpyxl")

    conn = get_db()
    settings_rows = conn.execute("SELECT key,value FROM settings").fetchall()
    s = {r["key"]: r["value"] for r in settings_rows}
    shop_name = s.get("shop_name", "متجري")
    currency  = s.get("currency", "د.ع")

    wb = Workbook()

    # ── Styles ──────────────────────────────────────────
    hdr_fill   = PatternFill("solid", fgColor="1A73E8")
    hdr_font   = Font(bold=True, color="FFFFFF", size=11)
    title_font = Font(bold=True, size=13)
    total_fill = PatternFill("solid", fgColor="E8F5E9")
    total_font = Font(bold=True, color="1B5E20", size=11)
    alt_fill   = PatternFill("solid", fgColor="F5F5F5")
    center     = Alignment(horizontal="center", vertical="center")
    right_al   = Alignment(horizontal="right",  vertical="center")
    thin       = Side(style="thin", color="CCCCCC")
    border     = Border(left=thin, right=thin, top=thin, bottom=thin)

    def style_header_row(ws, row, cols):
        for c in range(1, cols+1):
            cell = ws.cell(row=row, column=c)
            cell.fill = hdr_fill
            cell.font = hdr_font
            cell.alignment = center
            cell.border = border

    def style_data_row(ws, row, cols, alternate=False):
        for c in range(1, cols+1):
            cell = ws.cell(row=row, column=c)
            if alternate:
                cell.fill = alt_fill
            cell.border = border
            cell.alignment = right_al

    def set_col_widths(ws, widths):
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w

    def date_filter_sql(alias=""):
        p = alias + "." if alias else ""
        clauses = []
        if date_from:
            clauses.append(f"{p}date >= '{date_from}'")
        if date_to:
            clauses.append(f"{p}date <= '{date_to} 23:59:59'")
        return " AND ".join(clauses) if clauses else "1=1"

    period_label = ""
    if date_from and date_to:
        period_label = f"{date_from} — {date_to}"
    elif date_from:
        period_label = f"من {date_from}"
    elif date_to:
        period_label = f"حتى {date_to}"
    else:
        period_label = "كامل السجل"

    # ════════════════════════════════════════════════════
    # SHEET 1: المبيعات
    # ════════════════════════════════════════════════════
    ws1 = wb.active
    ws1.title = "المبيعات"
    ws1.sheet_view.rightToLeft = True

    ws1.merge_cells("A1:G1")
    ws1["A1"] = f"{shop_name} — تقرير المبيعات ({period_label})"
    ws1["A1"].font = title_font
    ws1["A1"].alignment = center
    ws1.row_dimensions[1].height = 28

    headers1 = ["رقم الفاتورة", "التاريخ", "الصنف", "الكمية",
                 f"سعر البيع ({currency})", f"الإجمالي ({currency})", f"الخصم ({currency})"]
    for ci, h in enumerate(headers1, 1):
        ws1.cell(row=2, column=ci, value=h)
    style_header_row(ws1, 2, len(headers1))

    df = date_filter_sql("s")
    rows = conn.execute(f"""
        SELECT s.id, s.date, s.discount,
               si.name, si.qty, si.price, (si.qty * si.price) as line_total
        FROM sale_items si
        JOIN sales s ON s.id = si.sale_id
        WHERE {df}
        ORDER BY s.id DESC, si.id
    """).fetchall()

    grand_total = 0
    for ri, row in enumerate(rows, 3):
        alt = (ri % 2 == 0)
        ws1.cell(ri, 1, row["id"])
        ws1.cell(ri, 2, row["date"][:16])
        ws1.cell(ri, 3, row["name"])
        ws1.cell(ri, 4, row["qty"])
        ws1.cell(ri, 5, row["price"])
        ws1.cell(ri, 6, row["line_total"])
        ws1.cell(ri, 7, row["discount"])
        grand_total += row["line_total"]
        style_data_row(ws1, ri, len(headers1), alt)

    total_row = len(rows) + 3
    ws1.cell(total_row, 5, "الإجمالي الكلي:")
    ws1.cell(total_row, 5).font = total_font
    ws1.cell(total_row, 6, grand_total)
    ws1.cell(total_row, 6).font = total_font
    for c in range(1, len(headers1)+1):
        ws1.cell(total_row, c).fill = total_fill
        ws1.cell(total_row, c).border = border

    set_col_widths(ws1, [14, 18, 28, 10, 18, 18, 14])

    # ════════════════════════════════════════════════════
    # SHEET 2: الفواتير ملخص
    # ════════════════════════════════════════════════════
    ws2 = wb.create_sheet("ملخص الفواتير")
    ws2.sheet_view.rightToLeft = True

    ws2.merge_cells("A1:E1")
    ws2["A1"] = f"{shop_name} — ملخص الفواتير ({period_label})"
    ws2["A1"].font = title_font
    ws2["A1"].alignment = center
    ws2.row_dimensions[1].height = 28

    headers2 = ["رقم الفاتورة", "التاريخ", f"المجموع ({currency})",
                 f"الخصم ({currency})", f"الصافي ({currency})"]
    for ci, h in enumerate(headers2, 1):
        ws2.cell(row=2, column=ci, value=h)
    style_header_row(ws2, 2, len(headers2))

    df2 = date_filter_sql()
    sales_rows = conn.execute(f"""
        SELECT id, date, subtotal, discount, total
        FROM sales WHERE {df2} ORDER BY id DESC
    """).fetchall()

    for ri, row in enumerate(sales_rows, 3):
        alt = (ri % 2 == 0)
        ws2.cell(ri, 1, row["id"])
        ws2.cell(ri, 2, row["date"][:16])
        ws2.cell(ri, 3, row["subtotal"])
        ws2.cell(ri, 4, row["discount"])
        ws2.cell(ri, 5, row["total"])
        style_data_row(ws2, ri, len(headers2), alt)

    tr2 = len(sales_rows) + 3
    net_total = sum(r["total"] for r in sales_rows)
    ws2.cell(tr2, 4, "الإجمالي:")
    ws2.cell(tr2, 4).font = total_font
    ws2.cell(tr2, 5, net_total)
    ws2.cell(tr2, 5).font = total_font
    for c in range(1, len(headers2)+1):
        ws2.cell(tr2, c).fill = total_fill
        ws2.cell(tr2, c).border = border

    set_col_widths(ws2, [14, 18, 18, 16, 18])

    # ════════════════════════════════════════════════════
    # SHEET 3: المشتريات
    # ════════════════════════════════════════════════════
    ws3 = wb.create_sheet("المشتريات")
    ws3.sheet_view.rightToLeft = True

    ws3.merge_cells("A1:F1")
    ws3["A1"] = f"{shop_name} — تقرير المشتريات ({period_label})"
    ws3["A1"].font = title_font
    ws3["A1"].alignment = center
    ws3.row_dimensions[1].height = 28

    headers3 = ["رقم الأمر", "التاريخ", "المورد", "الصنف",
                 "الكمية", f"التكلفة ({currency})"]
    for ci, h in enumerate(headers3, 1):
        ws3.cell(row=2, column=ci, value=h)
    style_header_row(ws3, 2, len(headers3))

    df3 = date_filter_sql("p")
    pur_rows = conn.execute(f"""
        SELECT p.id, p.date, p.supplier,
               pi.name, pi.qty, pi.cost, (pi.qty * pi.cost) as line_total
        FROM purchase_items pi
        JOIN purchases p ON p.id = pi.purchase_id
        WHERE {df3}
        ORDER BY p.id DESC
    """).fetchall()

    pur_grand = 0
    for ri, row in enumerate(pur_rows, 3):
        alt = (ri % 2 == 0)
        ws3.cell(ri, 1, row["id"])
        ws3.cell(ri, 2, row["date"][:16])
        ws3.cell(ri, 3, row["supplier"] or "—")
        ws3.cell(ri, 4, row["name"])
        ws3.cell(ri, 5, row["qty"])
        ws3.cell(ri, 6, row["line_total"])
        pur_grand += row["line_total"]
        style_data_row(ws3, ri, len(headers3), alt)

    tr3 = len(pur_rows) + 3
    ws3.cell(tr3, 5, "الإجمالي:")
    ws3.cell(tr3, 5).font = total_font
    ws3.cell(tr3, 6, pur_grand)
    ws3.cell(tr3, 6).font = total_font
    for c in range(1, len(headers3)+1):
        ws3.cell(tr3, c).fill = total_fill
        ws3.cell(tr3, c).border = border

    set_col_widths(ws3, [14, 18, 20, 28, 10, 18])

    # ════════════════════════════════════════════════════
    # SHEET 4: المخزون
    # ════════════════════════════════════════════════════
    ws4 = wb.create_sheet("المخزون")
    ws4.sheet_view.rightToLeft = True

    ws4.merge_cells("A1:F1")
    ws4["A1"] = f"{shop_name} — تقرير المخزون"
    ws4["A1"].font = title_font
    ws4["A1"].alignment = center
    ws4.row_dimensions[1].height = 28

    headers4 = ["الباركود", "اسم المنتج", "المخزون", "الوحدة",
                 f"سعر البيع ({currency})", f"التكلفة ({currency})"]
    for ci, h in enumerate(headers4, 1):
        ws4.cell(row=2, column=ci, value=h)
    style_header_row(ws4, 2, len(headers4))

    prod_rows = conn.execute("SELECT * FROM products ORDER BY name").fetchall()
    low_thresh = float(s.get("low_stock_threshold", "10"))
    red_fill  = PatternFill("solid", fgColor="FFEBEE")

    for ri, row in enumerate(prod_rows, 3):
        alt = (ri % 2 == 0)
        ws4.cell(ri, 1, row["barcode"])
        ws4.cell(ri, 2, row["name"])
        ws4.cell(ri, 3, row["stock"])
        ws4.cell(ri, 4, row["unit"])
        ws4.cell(ri, 5, row["price"])
        ws4.cell(ri, 6, row["cost"])
        style_data_row(ws4, ri, len(headers4), alt)
        if row["stock"] <= low_thresh:
            for c in range(1, len(headers4)+1):
                ws4.cell(ri, c).fill = red_fill

    set_col_widths(ws4, [18, 28, 12, 10, 18, 18])

    conn.close()

    # ── Save to buffer ──────────────────────────────────
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    fname_parts = ["report"]
    if date_from: fname_parts.append(date_from)
    if date_to:   fname_parts.append(date_to)
    filename = "_".join(fname_parts) + ".xlsx"

    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )

# ════════════════════════════════════════════════════════
# SETTINGS
# ════════════════════════════════════════════════════════
@app.get("/api/settings")
def get_settings():
    conn = get_db()
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    conn.close()
    return {r["key"]: r["value"] for r in rows}

@app.post("/api/settings")
def update_setting(s: SettingsUpdate):
    conn = get_db()
    conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (s.key, s.value))
    conn.commit()
    conn.close()
    return {"ok": True}

# ════════════════════════════════════════════════════════
# PRINTING
# ════════════════════════════════════════════════════════
@app.post("/api/print/receipt")
def print_receipt_api(req: PrintRequest):
    conn = get_db()
    sale = conn.execute("SELECT * FROM sales WHERE id=?", (req.sale_id,)).fetchone()
    if not sale:
        conn.close()
        raise HTTPException(404, "الفاتورة غير موجودة")
    items = conn.execute("SELECT * FROM sale_items WHERE sale_id=?", (req.sale_id,)).fetchall()
    conn.close()
    result = print_receipt(dict(sale), [dict(i) for i in items])
    return result

@app.post("/api/print/test")
def print_test_api():
    return test_printer()

@app.get("/api/print/receipt-html/{sale_id}")
def receipt_html(sale_id: int):
    """إرجاع HTML للطباعة A4 أو الحرارية من المتصفح"""
    conn = get_db()
    sale = conn.execute("SELECT * FROM sales WHERE id=?", (sale_id,)).fetchone()
    if not sale:
        conn.close()
        raise HTTPException(404, "الفاتورة غير موجودة")
    items = conn.execute("SELECT * FROM sale_items WHERE sale_id=?", (sale_id,)).fetchall()
    settings_rows = conn.execute("SELECT key,value FROM settings").fetchall()
    conn.close()

    s = {r["key"]: r["value"] for r in settings_rows}
    sale = dict(sale)
    items = [dict(i) for i in items]

    rows_html = ""
    for item in items:
        total = item["qty"] * item["price"]
        rows_html += f"""
        <tr>
            <td>{item['name']}</td>
            <td style="text-align:center">{item['qty']:g}</td>
            <td style="text-align:left">{int(item['price']):,}</td>
            <td style="text-align:left">{int(total):,}</td>
        </tr>"""

    discount_row = ""
    if sale.get("discount", 0) > 0:
        discount_row = f"""
        <tr class="discount">
            <td colspan="3">خصم</td>
            <td style="text-align:left">-{int(sale['discount']):,}</td>
        </tr>"""

    html = f"""<!DOCTYPE html>
<html dir="rtl" lang="ar">
<head>
<meta charset="UTF-8">
<title>فاتورة #{sale['id']}</title>
<style>
  * {{ margin:0; padding:0; box-sizing:border-box; }}
  body {{ font-family: 'Segoe UI', Tahoma, Arial, sans-serif; font-size: 13px; color: #000; }}
  .receipt {{ max-width: 800px; margin: 20px auto; padding: 30px; border: 1px solid #ccc; }}
  .header {{ text-align: center; border-bottom: 2px solid #000; padding-bottom: 12px; margin-bottom: 16px; }}
  .header h1 {{ font-size: 22px; margin-bottom: 4px; }}
  .header p {{ font-size: 12px; color: #444; }}
  .meta {{ display: flex; justify-content: space-between; margin-bottom: 16px; font-size: 12px; }}
  table {{ width: 100%; border-collapse: collapse; margin-bottom: 12px; }}
  th {{ background: #f0f0f0; padding: 8px; border: 1px solid #ddd; font-size: 13px; }}
  td {{ padding: 7px 8px; border: 1px solid #eee; }}
  tr:nth-child(even) td {{ background: #fafafa; }}
  .totals {{ margin-top: 8px; text-align: left; }}
  .totals tr td {{ border: none; padding: 4px 8px; }}
  .total-row td {{ font-weight: bold; font-size: 15px; border-top: 2px solid #000 !important; }}
  .discount td {{ color: #c00; }}
  .footer {{ text-align: center; margin-top: 20px; padding-top: 12px; border-top: 1px dashed #999; color: #555; font-size: 12px; }}
  @media print {{
    body {{ margin: 0; }}
    .receipt {{ border: none; margin: 0; padding: 10px; }}
    .no-print {{ display: none; }}
  }}
</style>
</head>
<body>
<div class="receipt">
  <div class="header">
    <h1>{s.get('shop_name','متجري')}</h1>
    {'<p>' + s.get('shop_phone','') + '</p>' if s.get('shop_phone') else ''}
    {'<p>' + s.get('shop_address','') + '</p>' if s.get('shop_address') else ''}
  </div>
  <div class="meta">
    <span>فاتورة رقم: <strong>#{sale['id']}</strong></span>
    <span>التاريخ: {sale['date'][:16]}</span>
  </div>
  <table>
    <thead>
      <tr>
        <th>الصنف</th>
        <th>الكمية</th>
        <th>السعر</th>
        <th>الإجمالي</th>
      </tr>
    </thead>
    <tbody>
      {rows_html}
    </tbody>
  </table>
  <table class="totals">
    {discount_row}
    <tr class="total-row">
      <td colspan="3">المبلغ الإجمالي:</td>
      <td><strong>{int(sale['total']):,} {s.get('currency','د.ع')}</strong></td>
    </tr>
  </table>
  {'<p class="footer">' + s.get('receipt_footer','') + '</p>' if s.get('receipt_footer') else ''}
  <div class="no-print" style="text-align:center; margin-top:20px">
    <button onclick="window.print()" style="padding:10px 30px;font-size:14px;cursor:pointer;background:#1a73e8;color:#fff;border:none;border-radius:6px">🖨 طباعة A4</button>
    <button onclick="window.close()" style="padding:10px 20px;font-size:14px;cursor:pointer;margin-right:10px">إغلاق</button>
  </div>
</div>
</body>
</html>"""
    from fastapi.responses import HTMLResponse
    return HTMLResponse(html)

# ════════════════════════════════════════════════════════
# PRODUCT STATS
# ════════════════════════════════════════════════════════
@app.get("/api/products/{barcode}/stats")
def product_stats(barcode: str):
    conn = get_db()
    product = conn.execute("SELECT * FROM products WHERE barcode=?", (barcode,)).fetchone()
    if not product:
        raise HTTPException(404, "المنتج غير موجود")

    row = conn.execute("""
        SELECT
            COALESCE(SUM(si.qty), 0)                        as total_sold,
            COALESCE(SUM(si.qty * si.price), 0)             as total_revenue,
            COALESCE(SUM(si.qty * (si.price - si.cost)), 0) as total_profit,
            COUNT(DISTINCT si.sale_id)                      as sale_count
        FROM sale_items si WHERE si.barcode=?
    """, (barcode,)).fetchone()

    month_row = conn.execute("""
        SELECT COALESCE(SUM(si.qty), 0) as month_sold
        FROM sale_items si
        JOIN sales s ON s.id = si.sale_id
        WHERE si.barcode=?
          AND strftime('%Y-%m', s.date) = strftime('%Y-%m', 'now','localtime')
    """, (barcode,)).fetchone()

    last_purchase = conn.execute("""
        SELECT pi.cost FROM purchase_items pi
        JOIN purchases p ON p.id = pi.purchase_id
        WHERE pi.barcode=? ORDER BY p.id DESC LIMIT 1
    """, (barcode,)).fetchone()

    conn.close()
    return {
        "barcode":       product["barcode"],
        "current_stock": product["stock"],
        "current_price": product["price"],
        "last_cost":     last_purchase["cost"] if last_purchase else product["cost"],
        "total_sold":    row["total_sold"],
        "total_revenue": row["total_revenue"],
        "total_profit":  row["total_profit"],
        "sale_count":    row["sale_count"],
        "month_sold":    month_row["month_sold"],
    }

# ════════════════════════════════════════════════════════
# BACKUP
# ════════════════════════════════════════════════════════
@app.get("/api/backup/download")
def download_backup():
    import shutil, datetime
    db_path = os.path.join(BASE, "shop.db")
    if not os.path.exists(db_path):
        raise HTTPException(404, "قاعدة البيانات غير موجودة")
    date_str = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M")
    filename = f"shop_backup_{date_str}.db"
    return FileResponse(
        db_path,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )

# ════════════════════════════════════════════════════════
# PURCHASE PRINT HTML
# ════════════════════════════════════════════════════════
@app.get("/api/print/purchase-html/{purchase_id}")
def purchase_html(purchase_id: int):
    conn = get_db()
    po = conn.execute("SELECT * FROM purchases WHERE id=?", (purchase_id,)).fetchone()
    if not po:
        conn.close()
        raise HTTPException(404, "أمر الشراء غير موجود")
    items = conn.execute(
        "SELECT * FROM purchase_items WHERE purchase_id=?", (purchase_id,)
    ).fetchall()
    settings_rows = conn.execute("SELECT key,value FROM settings").fetchall()
    conn.close()

    s    = {r["key"]: r["value"] for r in settings_rows}
    po   = dict(po)
    items = [dict(i) for i in items]

    rows_html = ""
    for item in items:
        total = item["qty"] * item["cost"]
        rows_html += f"""
        <tr>
            <td>{item['name']}</td>
            <td style="text-align:center">{item['qty']:g}</td>
            <td style="text-align:left">{int(item['cost']):,}</td>
            <td style="text-align:left">{int(total):,}</td>
        </tr>"""

    html = f"""<!DOCTYPE html>
<html dir="rtl" lang="ar">
<head>
<meta charset="UTF-8">
<title>أمر شراء #{po['id']}</title>
<style>
  * {{ margin:0; padding:0; box-sizing:border-box; }}
  body {{ font-family: 'Segoe UI', Tahoma, Arial, sans-serif; font-size: 13px; color:#000; }}
  .receipt {{ max-width:800px; margin:20px auto; padding:30px; border:1px solid #ccc; }}
  .header {{ text-align:center; border-bottom:2px solid #000; padding-bottom:12px; margin-bottom:16px; }}
  .header h1 {{ font-size:22px; margin-bottom:4px; }}
  .meta {{ display:flex; justify-content:space-between; margin-bottom:16px; font-size:12px; }}
  table {{ width:100%; border-collapse:collapse; margin-bottom:12px; }}
  th {{ background:#f0f0f0; padding:8px; border:1px solid #ddd; }}
  td {{ padding:7px 8px; border:1px solid #eee; }}
  tr:nth-child(even) td {{ background:#fafafa; }}
  .total-row td {{ font-weight:bold; font-size:15px; border-top:2px solid #000 !important; }}
  .footer {{ text-align:center; margin-top:20px; padding-top:12px; border-top:1px dashed #999; color:#555; font-size:12px; }}
  @media print {{ .no-print {{ display:none; }} .receipt {{ border:none; margin:0; padding:10px; }} }}
</style>
</head>
<body>
<div class="receipt">
  <div class="header">
    <h1>{s.get('shop_name','متجري')}</h1>
    {'<p>' + s.get('shop_phone','') + '</p>' if s.get('shop_phone') else ''}
    <p style="color:#666;font-size:13px">سند استلام بضاعة</p>
  </div>
  <div class="meta">
    <span>أمر رقم: <strong>#{po['id']}</strong></span>
    <span>المورد: <strong>{po.get('supplier','—')}</strong></span>
    <span>التاريخ: {po['date'][:16]}</span>
  </div>
  <table>
    <thead>
      <tr><th>الصنف</th><th>الكمية</th><th>سعر الشراء</th><th>الإجمالي</th></tr>
    </thead>
    <tbody>{rows_html}</tbody>
  </table>
  <table>
    <tr class="total-row">
      <td colspan="3">إجمالي الشراء:</td>
      <td><strong>{int(po['total']):,} {s.get('currency','د.ع')}</strong></td>
    </tr>
  </table>
  {'<p class="footer">' + po.get('note','') + '</p>' if po.get('note') else ''}
  <div class="no-print" style="text-align:center;margin-top:20px">
    <button onclick="window.print()" style="padding:10px 30px;font-size:14px;cursor:pointer;background:#1a73e8;color:#fff;border:none;border-radius:6px">🖨 طباعة</button>
    <button onclick="window.close()" style="padding:10px 20px;font-size:14px;cursor:pointer;margin-right:10px">إغلاق</button>
  </div>
</div>
</body>
</html>"""
    from fastapi.responses import HTMLResponse
    return HTMLResponse(html)

if __name__ == "__main__":
    import uvicorn, socket, os

    hostname = socket.gethostname()
    try:
        local_ip = socket.gethostbyname(hostname)
    except:
        local_ip = "127.0.0.1"

    cert = os.path.join(BASE, "cert.pem")
    key  = os.path.join(BASE, "key.pem")
    use_https = os.path.exists(cert) and os.path.exists(key)

    scheme = "https" if use_https else "http"
    print(f"\n{'='*55}")
    print(f"  System is running!")
    print(f"  PC    : {scheme}://localhost:8000")
    print(f"  Mobile: {scheme}://{local_ip}:8000")
    if use_https:
        print(f"  NOTE  : On mobile, accept the certificate warning")
        print(f"          (Advanced -> Proceed) - one time only")
    print(f"{'='*55}\n")

    kwargs = dict(host="0.0.0.0", port=8000, reload=False)
    if use_https:
        kwargs["ssl_certfile"] = cert
        kwargs["ssl_keyfile"]  = key

    uvicorn.run("main:app", **kwargs)
