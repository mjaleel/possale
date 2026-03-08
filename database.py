import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(__file__), "shop.db")

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

def init_db():
    conn = get_db()
    c = conn.cursor()

    c.executescript("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        );

        CREATE TABLE IF NOT EXISTS products (
            barcode     TEXT PRIMARY KEY,
            name        TEXT NOT NULL,
            price       REAL NOT NULL DEFAULT 0,
            cost        REAL NOT NULL DEFAULT 0,
            stock       REAL NOT NULL DEFAULT 0,
            unit        TEXT NOT NULL DEFAULT 'قطعة',
            created_at  TEXT DEFAULT (datetime('now','localtime'))
        );

        CREATE TABLE IF NOT EXISTS sales (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            date        TEXT DEFAULT (datetime('now','localtime')),
            subtotal    REAL NOT NULL DEFAULT 0,
            discount    REAL NOT NULL DEFAULT 0,
            total       REAL NOT NULL DEFAULT 0,
            note        TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS sale_items (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            sale_id     INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
            barcode     TEXT NOT NULL,
            name        TEXT NOT NULL,
            qty         REAL NOT NULL DEFAULT 1,
            price       REAL NOT NULL DEFAULT 0,
            cost        REAL NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS purchases (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            date        TEXT DEFAULT (datetime('now','localtime')),
            supplier    TEXT DEFAULT '',
            total       REAL NOT NULL DEFAULT 0,
            note        TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS purchase_items (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            purchase_id INTEGER NOT NULL REFERENCES purchases(id) ON DELETE CASCADE,
            barcode     TEXT NOT NULL,
            name        TEXT NOT NULL,
            qty         REAL NOT NULL DEFAULT 1,
            cost        REAL NOT NULL DEFAULT 0
        );
    """)

    # Default settings
    defaults = {
        "shop_name": "متجري",
        "shop_phone": "",
        "shop_address": "",
        "printer_type": "usb",
        "printer_usb_vendor": "0x04b8",
        "printer_usb_product": "0x0e15",
        "printer_com_port": "COM3",
        "receipt_footer": "شكراً لزيارتكم",
        "currency": "د.ع",
        "low_stock_threshold": "10",
    }
    for k, v in defaults.items():
        c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (k, v))

    conn.commit()
    conn.close()
    print("✅ قاعدة البيانات جاهزة")

if __name__ == "__main__":
    init_db()
