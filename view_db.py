"""Print what's stored in commerce.db. Run: python view_db.py"""
import sqlite3
from pathlib import Path

db = Path(__file__).with_name("commerce.db")
if not db.exists():
    raise SystemExit("No database yet. Start the server once, then run this again.")

con = sqlite3.connect(db)
QUERIES = {
    "Users": "SELECT id, email, role, full_name FROM users",
    "Products": "SELECT id, name, price, qty FROM products",
    "Orders": "SELECT order_number, user_email, qty, total, status, tracking_code FROM orders",
}
for title, sql in QUERIES.items():
    cur = con.execute(sql)
    print(f"\n{title}")
    print(" | ".join(c[0] for c in cur.description))
    for row in cur:
        print(" | ".join(str(v) for v in row))
con.close()
