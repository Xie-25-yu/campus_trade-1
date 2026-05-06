from __future__ import annotations

import os
import re
import sqlite3
from hmac import compare_digest
from functools import wraps
from pathlib import Path

from flask import Flask, flash, g, redirect, render_template, request, session, url_for

app = Flask(__name__)
app.secret_key = "campus-trade-course-demo"
app.config["ADMIN_PASSWORD"] = os.environ.get("ADMIN_PASSWORD", "admin123")

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "campus_trade.db"
DEFAULT_ROLE = "viewer"

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

DROP VIEW IF EXISTS sold_items_view;
DROP VIEW IF EXISTS unsold_items_view;
DROP TRIGGER IF EXISTS trg_orders_before_insert;
DROP TRIGGER IF EXISTS trg_orders_after_insert;
DROP TRIGGER IF EXISTS trg_item_status_before_update;
DROP TABLE IF EXISTS orders;
DROP TABLE IF EXISTS item;
DROP TABLE IF EXISTS "user";

CREATE TABLE "user" (
    user_id TEXT PRIMARY KEY,
    user_name TEXT NOT NULL,
    phone TEXT NOT NULL UNIQUE
);

CREATE TABLE item (
    item_id TEXT PRIMARY KEY,
    item_name TEXT NOT NULL,
    category TEXT NOT NULL,
    price REAL NOT NULL CHECK (price >= 0),
    status INTEGER NOT NULL CHECK (status IN (0, 1)),
    seller_id TEXT NOT NULL,
    FOREIGN KEY (seller_id) REFERENCES "user" (user_id)
);

CREATE TABLE orders (
    order_id TEXT PRIMARY KEY,
    item_id TEXT NOT NULL UNIQUE,
    buyer_id TEXT NOT NULL,
    order_date TEXT NOT NULL,
    FOREIGN KEY (item_id) REFERENCES item (item_id),
    FOREIGN KEY (buyer_id) REFERENCES "user" (user_id)
);

CREATE TRIGGER trg_orders_before_insert
BEFORE INSERT ON orders
FOR EACH ROW
BEGIN
    SELECT
        CASE
            WHEN NOT EXISTS (
                SELECT 1 FROM item WHERE item_id = NEW.item_id
            ) THEN RAISE(ABORT, '商品不存在')
            WHEN EXISTS (
                SELECT 1 FROM item WHERE item_id = NEW.item_id AND status = 1
            ) THEN RAISE(ABORT, '商品已售出，不能重复购买')
        END;
END;

CREATE TRIGGER trg_orders_after_insert
AFTER INSERT ON orders
FOR EACH ROW
BEGIN
    UPDATE item
    SET status = 1
    WHERE item_id = NEW.item_id;
END;

CREATE TRIGGER trg_item_status_before_update
BEFORE UPDATE OF status ON item
FOR EACH ROW
WHEN NEW.status = 0 AND EXISTS (
    SELECT 1 FROM orders WHERE item_id = NEW.item_id
)
BEGIN
    SELECT RAISE(ABORT, '已成交商品不能改回未售状态');
END;

CREATE VIEW sold_items_view AS
SELECT
    i.item_id,
    i.item_name,
    i.category,
    i.price,
    o.buyer_id,
    u.user_name AS buyer_name,
    o.order_date
FROM item AS i
JOIN orders AS o ON i.item_id = o.item_id
JOIN "user" AS u ON o.buyer_id = u.user_id
WHERE i.status = 1;

CREATE VIEW unsold_items_view AS
SELECT
    item_id,
    item_name,
    category,
    price,
    seller_id
FROM item
WHERE status = 0;
"""

SEED_SQL = """
INSERT INTO "user" (user_id, user_name, phone) VALUES
('u001', 'ZhangSan', '13800000001'),
('u002', 'LiSi', '13800000002'),
('u003', 'WangWu', '13800000003'),
('u004', 'ZhaoLiu', '13800000004');

INSERT INTO item (item_id, item_name, category, price, status, seller_id) VALUES
('i001', 'CalculusBook', 'Book', 20, 0, 'u001'),
('i002', 'DeskLamp', 'DailyGoods', 35, 0, 'u002'),
('i003', 'Microcontroller', 'Electronics', 80, 0, 'u001'),
('i004', 'Chair', 'Furniture', 50, 0, 'u003'),
('i005', 'WaterBottle', 'DailyGoods', 15, 0, 'u004');

INSERT INTO orders (order_id, item_id, buyer_id, order_date) VALUES
('o001', 'i002', 'u001', '2024-05-01'),
('o002', 'i004', 'u002', '2024-05-03');
"""

QUERY_GROUPS = [
    {
        "title": "基础查询",
        "items": [
            {
                "key": "basic_unsold",
                "title": "按售卖状态查询商品",
                "form_type": "status",
            },
            {
                "key": "basic_price",
                "title": "按价格区间查询商品",
                "form_type": "price_range",
            },
            {
                "key": "basic_daily_goods",
                "title": "按商品类别查询商品",
                "form_type": "category",
            },
            {
                "key": "basic_u001",
                "title": "按发布用户查询商品",
                "form_type": "seller",
            },
        ],
    },
    {
        "title": "连接查询",
        "items": [
            {
                "key": "join_sold_buyer",
                "title": "查询所有已售商品及其买家姓名",
                "sql": """
                    SELECT i.item_id, i.item_name, u.user_name AS buyer_name, o.order_date
                    FROM item AS i
                    JOIN orders AS o ON i.item_id = o.item_id
                    JOIN "user" AS u ON o.buyer_id = u.user_id
                    WHERE i.status = 1
                    ORDER BY o.order_id;
                """,
            },
            {
                "key": "join_order_detail",
                "title": "查询每个订单的商品名、买家名、日期",
                "sql": """
                    SELECT o.order_id, i.item_name, u.user_name AS buyer_name, o.order_date
                    FROM orders AS o
                    JOIN item AS i ON o.item_id = i.item_id
                    JOIN "user" AS u ON o.buyer_id = u.user_id
                    ORDER BY o.order_id;
                """,
            },
            {
                "key": "join_u001_sales",
                "title": "按发布用户查询商品是否被购买",
                "form_type": "sales_seller",
            },
        ],
    },
    {
        "title": "聚合与分组",
        "items": [
            {
                "key": "agg_total_items",
                "title": "统计商品总数",
                "sql": "SELECT COUNT(*) AS total_items FROM item;",
            },
            {
                "key": "agg_by_category",
                "title": "统计每类商品数量",
                "sql": "SELECT category, COUNT(*) AS item_count FROM item GROUP BY category ORDER BY item_count DESC, category;",
            },
            {
                "key": "agg_avg_price",
                "title": "计算所有商品平均价格",
                "sql": "SELECT ROUND(AVG(price), 2) AS average_price FROM item;",
            },
            {
                "key": "agg_top_seller",
                "title": "查询发布商品数量最多的用户",
                "sql": """
                    SELECT u.user_id, u.user_name, COUNT(i.item_id) AS item_count
                    FROM "user" AS u
                    JOIN item AS i ON u.user_id = i.seller_id
                    GROUP BY u.user_id, u.user_name
                    ORDER BY item_count DESC, u.user_id
                    LIMIT 1;
                """,
            },
        ],
    },
    {
        "title": "视图查询",
        "items": [
            {
                "key": "view_sold",
                "title": "已售商品视图",
                "sql": "SELECT item_id, item_name, category, price, buyer_id, buyer_name, order_date FROM sold_items_view ORDER BY item_id;",
            },
            {
                "key": "view_unsold",
                "title": "未售商品视图",
                "sql": "SELECT item_id, item_name, category, price, seller_id FROM unsold_items_view ORDER BY item_id;",
            },
        ],
    },
]


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        connection = sqlite3.connect(DB_PATH)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON;")
        connection.execute("PRAGMA journal_mode = WAL;")
        g.db = connection
    return g.db


@app.teardown_appcontext
def close_db(_error: Exception | None) -> None:
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


def init_db() -> None:
    connection = sqlite3.connect(DB_PATH)
    try:
        connection.execute("PRAGMA foreign_keys = ON;")
        connection.executescript(SCHEMA_SQL)
        connection.executescript(SEED_SQL)
        connection.commit()
    finally:
        connection.close()


def ensure_database() -> None:
    if not DB_PATH.exists():
        init_db()
        return

    connection = sqlite3.connect(DB_PATH)
    try:
        connection.execute('SELECT 1 FROM "user" LIMIT 1;')
        connection.execute("SELECT 1 FROM item LIMIT 1;")
        connection.execute("SELECT 1 FROM orders LIMIT 1;")
    except sqlite3.DatabaseError:
        connection.close()
        init_db()
        return
    finally:
        if connection:
            connection.close()


def fetch_all(sql: str, params: tuple = ()) -> list[dict]:
    rows = get_db().execute(sql, params).fetchall()
    return [dict(row) for row in rows]


def fetch_one(sql: str, params: tuple = ()) -> dict | None:
    row = get_db().execute(sql, params).fetchone()
    return dict(row) if row else None


def next_code(prefix: str, table_name: str, column_name: str) -> str:
    rows = fetch_all(f"SELECT {column_name} AS code FROM {table_name} ORDER BY {column_name};")
    numbers = []
    for row in rows:
        match = re.search(r"(\d+)$", row["code"])
        if match:
            numbers.append(int(match.group(1)))
    next_number = max(numbers, default=0) + 1
    return f"{prefix}{next_number:03d}"


def current_role() -> str:
    return session.get("role", DEFAULT_ROLE)


def admin_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if current_role() != "admin":
            flash("当前为访客模式，仅允许查询。如需执行增删改或购买，请切换到管理员模式。", "error")
            return redirect(request.referrer or url_for("home"))
        return view(*args, **kwargs)

    return wrapped_view


def page_data() -> dict:
    return {
        "current_role": current_role(),
        "next_item_id": next_code("i", "item", "item_id"),
        "next_order_id": next_code("o", "orders", "order_id"),
        "users": fetch_all('SELECT user_id, user_name FROM "user" ORDER BY user_id;'),
        "items": fetch_all("SELECT item_id, item_name FROM item ORDER BY item_id;"),
        "unsold_items": fetch_all(
            "SELECT item_id, item_name FROM item WHERE status = 0 ORDER BY item_id;"
        ),
    }


def query_lookup() -> dict:
    mapping = {}
    for group in QUERY_GROUPS:
        for item in group["items"]:
            mapping[item["key"]] = item
    return mapping


def parse_optional_float(value: str) -> float | None:
    value = value.strip()
    if not value:
        return None

    try:
        return float(value)
    except ValueError:
        return None


def format_price_value(value: float) -> str:
    return str(int(value)) if value.is_integer() else f"{value:.2f}".rstrip("0").rstrip(".")


def build_query_state(users: list[dict], categories: list[str]) -> dict[str, dict[str, str]]:
    user_ids = {user["user_id"] for user in users}
    default_category = "DailyGoods" if "DailyGoods" in categories else (categories[0] if categories else "")
    default_seller = "u001" if "u001" in user_ids else (users[0]["user_id"] if users else "")
    status = request.args.get("status", "0").strip()

    return {
        "basic_unsold": {
            "status": "1" if status == "1" else "0",
        },
        "basic_price": {
            "min_price": request.args.get("min_price", "30").strip(),
            "max_price": request.args.get("max_price", "").strip(),
        },
        "basic_daily_goods": {
            "category": request.args.get("category", default_category).strip(),
        },
        "basic_u001": {
            "seller_id": request.args.get("seller_id", default_seller).strip(),
        },
        "join_u001_sales": {
            "sales_seller_id": request.args.get("sales_seller_id", default_seller).strip(),
        },
    }


def execute_selected_query(
    selected_key: str, query_state: dict[str, dict[str, str]], users: list[dict]
) -> tuple[dict | None, list[dict], list[str], str | None]:
    selected_query = query_lookup().get(selected_key)
    if not selected_query:
        return None, [], [], None

    selected_query = dict(selected_query)
    selected_query["result_title"] = selected_query["title"]
    result_error = None
    sql = selected_query.get("sql", "")
    params: tuple = ()

    if selected_key == "basic_unsold":
        status = query_state["basic_unsold"]["status"]
        status_label = "已售出" if status == "1" else "未售出"
        sql = """
            SELECT item_id, item_name, category, price, status, seller_id
            FROM item
            WHERE status = ?
            ORDER BY item_id;
        """
        params = (int(status),)
        selected_query["result_title"] = f"查询所有{status_label}商品"
    elif selected_key == "basic_price":
        min_price_text = query_state["basic_price"]["min_price"]
        max_price_text = query_state["basic_price"]["max_price"]
        min_price = parse_optional_float(min_price_text)
        max_price = parse_optional_float(max_price_text)

        if (min_price_text and min_price is None) or (max_price_text and max_price is None):
            result_error = "价格区间必须填写合法数字。"
        else:
            clauses = []
            values = []
            if min_price is not None:
                clauses.append("price >= ?")
                values.append(min_price)
            if max_price is not None:
                clauses.append("price <= ?")
                values.append(max_price)

            where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            sql = f"""
                SELECT item_id, item_name, category, price, status, seller_id
                FROM item
                {where_clause}
                ORDER BY price DESC, item_id;
            """
            params = tuple(values)

            range_parts = []
            if min_price is not None:
                range_parts.append(f"最低价 {format_price_value(min_price)}")
            if max_price is not None:
                range_parts.append(f"最高价 {format_price_value(max_price)}")
            if range_parts:
                selected_query["result_title"] = f"按价格区间查询商品（{'，'.join(range_parts)}）"
    elif selected_key == "basic_daily_goods":
        category = query_state["basic_daily_goods"]["category"]
        if not category:
            result_error = "请选择商品类别。"
        else:
            sql = """
                SELECT item_id, item_name, category, price, status, seller_id
                FROM item
                WHERE category = ?
                ORDER BY item_id;
            """
            params = (category,)
            selected_query["result_title"] = f"查询 {category} 类商品"
    elif selected_key == "basic_u001":
        seller_id = query_state["basic_u001"]["seller_id"]
        seller_name = next(
            (user["user_name"] for user in users if user["user_id"] == seller_id),
            "",
        )
        if not seller_id:
            result_error = "请选择发布用户。"
        else:
            sql = """
                SELECT item_id, item_name, category, price, status
                FROM item
                WHERE seller_id = ?
                ORDER BY item_id;
            """
            params = (seller_id,)
            seller_label = f"{seller_id} / {seller_name}" if seller_name else seller_id
            selected_query["result_title"] = f"查询 {seller_label} 发布的所有商品"
    elif selected_key == "join_u001_sales":
        seller_id = query_state["join_u001_sales"]["sales_seller_id"]
        seller_name = next(
            (user["user_name"] for user in users if user["user_id"] == seller_id),
            "",
        )
        if not seller_id:
            result_error = "请选择发布用户。"
        else:
            sql = """
                SELECT
                    i.item_id,
                    i.item_name,
                    CASE WHEN o.order_id IS NULL THEN '未购买' ELSE '已购买' END AS purchase_state,
                    COALESCE(b.user_name, '-') AS buyer_name
                FROM item AS i
                LEFT JOIN orders AS o ON i.item_id = o.item_id
                LEFT JOIN "user" AS b ON o.buyer_id = b.user_id
                WHERE i.seller_id = ?
                ORDER BY i.item_id;
            """
            params = (seller_id,)
            seller_label = f"{seller_id} / {seller_name}" if seller_name else seller_id
            selected_query["result_title"] = f"查询 {seller_label} 发布的商品是否被购买"

    if result_error:
        return selected_query, [], [], result_error

    result_rows = fetch_all(sql, params)
    columns = list(result_rows[0].keys()) if result_rows else []
    return selected_query, result_rows, columns, None


@app.before_request
def set_default_role() -> None:
    session.setdefault("role", DEFAULT_ROLE)


@app.route("/")
def home():
    summary = {
        "users": fetch_one('SELECT COUNT(*) AS total FROM "user";')["total"],
        "items": fetch_one("SELECT COUNT(*) AS total FROM item;")["total"],
        "orders": fetch_one("SELECT COUNT(*) AS total FROM orders;")["total"],
        "sold": fetch_one("SELECT COUNT(*) AS total FROM item WHERE status = 1;")["total"],
        "unsold": fetch_one("SELECT COUNT(*) AS total FROM item WHERE status = 0;")["total"],
        "views": 2,
    }
    return render_template("home.html", summary=summary, **page_data())


@app.route("/set-role", methods=["POST"])
def set_role():
    role = request.form.get("role", DEFAULT_ROLE).strip()
    if role != "admin":
        session["role"] = DEFAULT_ROLE
        flash("当前身份已切换为：访客。", "success")
        return redirect(request.referrer or url_for("home"))

    password = request.form.get("admin_password", "")
    if current_role() == "admin" and not password:
        flash("当前身份保持为：管理员。", "success")
        return redirect(request.referrer or url_for("home"))

    if compare_digest(password, app.config["ADMIN_PASSWORD"]):
        session["role"] = "admin"
        flash("管理员密码验证成功，当前身份已切换为：管理员。", "success")
    else:
        flash("管理员密码错误，身份未切换。", "error")
    return redirect(request.referrer or url_for("home"))


@app.route("/reset", methods=["POST"])
@admin_required
def reset_database():
    init_db()
    flash("数据库已重置为题目给定的初始数据。", "success")
    return redirect(request.referrer or url_for("home"))


@app.route("/users")
def users():
    rows = fetch_all(
        """
        SELECT
            u.user_id,
            u.user_name,
            u.phone,
            COUNT(i.item_id) AS published_items
        FROM "user" AS u
        LEFT JOIN item AS i ON u.user_id = i.seller_id
        GROUP BY u.user_id, u.user_name, u.phone
        ORDER BY u.user_id;
        """
    )
    return render_template("users.html", rows=rows, **page_data())


@app.route("/items")
def items():
    rows = fetch_all(
        """
        SELECT
            item_id,
            item_name,
            category,
            price,
            status,
            seller_id
        FROM item
        ORDER BY item_id;
        """
    )
    return render_template("items.html", rows=rows, **page_data())


@app.route("/items/add", methods=["POST"])
@admin_required
def add_item():
    form = request.form
    try:
        get_db().execute(
            """
            INSERT INTO item (item_id, item_name, category, price, status, seller_id)
            VALUES (?, ?, ?, ?, 0, ?);
            """,
            (
                form["item_id"].strip(),
                form["item_name"].strip(),
                form["category"].strip(),
                float(form["price"]),
                form["seller_id"].strip(),
            ),
        )
        get_db().commit()
        flash("新商品已写入数据库，默认状态为未售出。", "success")
    except (KeyError, ValueError):
        flash("新增商品失败：请填写完整且合法的商品信息。", "error")
    except sqlite3.IntegrityError as error:
        flash(f"新增商品失败：{error}.", "error")
    return redirect(url_for("items"))


@app.route("/items/update-price", methods=["POST"])
@admin_required
def update_price():
    item_id = request.form.get("item_id", "").strip()
    new_price = request.form.get("new_price", "").strip()
    try:
        result = get_db().execute(
            "UPDATE item SET price = ? WHERE item_id = ?;",
            (float(new_price), item_id),
        )
        get_db().commit()
        if result.rowcount == 0:
            flash("未找到需要修改价格的商品。", "error")
        else:
            flash("商品价格已更新。", "success")
    except ValueError:
        flash("价格必须是合法数字。", "error")
    return redirect(url_for("items"))


@app.route("/items/delete", methods=["POST"])
@admin_required
def delete_item():
    item_id = request.form.get("item_id", "").strip()
    result = get_db().execute(
        "DELETE FROM item WHERE item_id = ? AND status = 0;",
        (item_id,),
    )
    get_db().commit()
    if result.rowcount == 0:
        flash("删除失败：只能删除存在且未售出的商品。", "error")
    else:
        flash("未售商品已删除。", "success")
    return redirect(url_for("items"))


@app.route("/orders")
def orders():
    rows = fetch_all(
        """
        SELECT
            o.order_id,
            o.item_id,
            i.item_name,
            o.buyer_id,
            u.user_name AS buyer_name,
            o.order_date
        FROM orders AS o
        JOIN item AS i ON o.item_id = i.item_id
        JOIN "user" AS u ON o.buyer_id = u.user_id
        ORDER BY o.order_id;
        """
    )
    return render_template("orders.html", rows=rows, **page_data())


@app.route("/orders/buy", methods=["POST"])
@admin_required
def buy_item():
    order_id = request.form.get("order_id", "").strip()
    item_id = request.form.get("item_id", "").strip()
    buyer_id = request.form.get("buyer_id", "").strip()
    order_date = request.form.get("order_date", "").strip()
    db = get_db()
    try:
        db.execute("BEGIN IMMEDIATE;")
        db.execute(
            """
            INSERT INTO orders (order_id, item_id, buyer_id, order_date)
            VALUES (?, ?, ?, ?);
            """,
            (order_id, item_id, buyer_id, order_date),
        )
        db.commit()
        flash("购买事务提交成功：订单已创建，商品状态已自动更新为已售出。", "success")
    except sqlite3.DatabaseError as error:
        db.rollback()
        flash(f"购买失败：{error}.", "error")
    return redirect(url_for("orders"))


@app.route("/queries")
def queries():
    page_context = page_data()
    categories = [
        row["category"]
        for row in fetch_all("SELECT DISTINCT category FROM item ORDER BY category;")
    ]
    query_state = build_query_state(page_context["users"], categories)
    selected_key = request.args.get("query", "").strip()
    selected_query = None
    result_rows = []
    columns = []
    result_error = None

    if selected_key:
        selected_query, result_rows, columns, result_error = execute_selected_query(
            selected_key, query_state, page_context["users"]
        )

    return render_template(
        "queries.html",
        query_groups=QUERY_GROUPS,
        selected_query=selected_query,
        result_rows=result_rows,
        columns=columns,
        result_error=result_error,
        query_state=query_state,
        categories=categories,
        **page_context,
    )


ensure_database()


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
