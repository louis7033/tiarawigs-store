import hashlib
import hmac
import io
import json
import os
import secrets
import urllib.parse
import urllib.request
import urllib.error
from functools import wraps
from pathlib import Path

import certifi
import mysql.connector
from dotenv import load_dotenv
from werkzeug.utils import secure_filename
from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_bcrypt import Bcrypt

try:
    import cloudinary
    import cloudinary.uploader

    CLOUDINARY_AVAILABLE = True
except ImportError:
    cloudinary = None
    CLOUDINARY_AVAILABLE = False

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "dev_secret")
bcrypt = Bcrypt(app)

UPLOADS_DIR = Path(__file__).parent / "static" / "uploads"
try:
    os.makedirs(UPLOADS_DIR, exist_ok=True)
except OSError:
    pass

GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
FACEBOOK_CLIENT_ID = os.getenv("FACEBOOK_CLIENT_ID", "")
FACEBOOK_CLIENT_SECRET = os.getenv("FACEBOOK_CLIENT_SECRET", "")
PAYSTACK_PUBLIC_KEY = os.getenv("PAYSTACK_PUBLIC_KEY", "")
PAYSTACK_SECRET_KEY = os.getenv("PAYSTACK_SECRET_KEY", "")
PAYSTACK_ENABLED = bool(PAYSTACK_PUBLIC_KEY and PAYSTACK_SECRET_KEY)
STORE_WHATSAPP_NUMBER = os.getenv("STORE_WHATSAPP_NUMBER", "233241503006")

CLOUDINARY_CLOUD_NAME = os.getenv("CLOUDINARY_CLOUD_NAME", "")
CLOUDINARY_API_KEY = os.getenv("CLOUDINARY_API_KEY", "")
CLOUDINARY_API_SECRET = os.getenv("CLOUDINARY_API_SECRET", "")
CLOUDINARY_ENABLED = (
    CLOUDINARY_AVAILABLE
    and bool(CLOUDINARY_CLOUD_NAME and CLOUDINARY_API_KEY and CLOUDINARY_API_SECRET)
)
if CLOUDINARY_ENABLED:
    cloudinary.config(
        cloud_name=CLOUDINARY_CLOUD_NAME,
        api_key=CLOUDINARY_API_KEY,
        api_secret=CLOUDINARY_API_SECRET,
        secure=True,
    )

IS_PRODUCTION = bool(
    os.getenv("RENDER")
    or os.getenv("RENDER_EXTERNAL_HOSTNAME")
    or os.getenv("RENDER_SERVICE_ID")
)

DELIVERY_ZONES = [
    "Ahafo (Goaso)",
    "Ashanti (Kumasi)",
    "Bono (Sunyani)",
    "Bono East (Techiman)",
    "Central (Cape Coast)",
    "Eastern (Koforidua)",
    "Greater Accra (Accra)",
    "North East (Nalerigu)",
    "Northern (Tamale)",
    "Oti (Dambai)",
    "Savannah (Damongo)",
    "Upper East (Bolgatanga)",
    "Upper West (Wa)",
    "Volta (Ho)",
    "Western (Sekondi-Takoradi)",
    "Western North (Sefwi Wiawso)",
    "International Delivery",
]

try:
    from authlib.integrations.flask_client import OAuth

    oauth = OAuth(app)
    if GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET:
        oauth.register(
            name="google",
            client_id=GOOGLE_CLIENT_ID,
            client_secret=GOOGLE_CLIENT_SECRET,
            server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
            client_kwargs={"scope": "openid email profile"},
        )
    if FACEBOOK_CLIENT_ID and FACEBOOK_CLIENT_SECRET:
        oauth.register(
            name="facebook",
            client_id=FACEBOOK_CLIENT_ID,
            client_secret=FACEBOOK_CLIENT_SECRET,
            server_metadata_url="https://www.facebook.com/.well-known/openid-configuration",
            client_kwargs={"scope": "openid email profile"},
        )
except ImportError:
    oauth = None


# ---------- DB helpers ----------

def get_db_connection():
    port = int(os.getenv("DB_PORT", "3306"))
    connect_kwargs = {
        "host": os.getenv("DB_HOST", "127.0.0.1"),
        "user": os.getenv("DB_USER", "root"),
        "password": os.getenv("DB_PASSWORD", ""),
        "database": os.getenv("DB_NAME", "tiarawigs_db"),
        "port": port,
    }
    if os.getenv("DB_SSL", "").lower() == "true" or port == 4000:
        connect_kwargs.update(
            {
                "ssl_ca": certifi.where(),
                "ssl_disabled": False,
            }
        )
    return mysql.connector.connect(**connect_kwargs)


@app.route("/health")
def health():
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT 1")
        cursor.fetchone()
        cursor.close()
        conn.close()
        return "OK", 200
    except Exception as e:
        return str(e), 500


def get_user_by_id(user_id):
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
    user = cursor.fetchone()
    cursor.close()
    conn.close()
    return user


def get_cart_count(user_id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM cart_items WHERE user_id = %s", (user_id,))
    count = cursor.fetchone()[0]
    cursor.close()
    conn.close()
    return count


def add_to_cart(user_id, product_id, size_label, quantity=1):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO cart_items (user_id, product_id, size_label, quantity)
        VALUES (%s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE quantity = quantity + VALUES(quantity)
        """,
        (user_id, product_id, size_label, quantity),
    )
    conn.commit()
    cursor.close()
    conn.close()


def flush_pending_cart(user_id):
    """Move any pre-login 'Add to Cart' intent into cart_items."""
    pending = session.pop("pending_cart", None)
    if not pending:
        return False
    add_to_cart(
        user_id,
        pending["product_id"],
        pending["size_label"],
        pending.get("quantity", 1),
    )
    flash("Your selected item has been added to your cart.", "success")
    return True


# ---------- Decorators ----------

def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in to continue.", "info")
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in to continue.", "info")
            return redirect(url_for("login"))
        if session.get("role") != "admin":
            flash("You do not have access to that page.", "error")
            return redirect(url_for("index"))
        return view(*args, **kwargs)

    return wrapped


@app.context_processor
def inject_globals():
    cart_count = 0
    if "user_id" in session:
        cart_count = get_cart_count(session["user_id"])
    return {
        "cart_count": cart_count,
        "current_user_name": session.get("username"),
        "current_user_role": session.get("role"),
        "whatsapp_number": STORE_WHATSAPP_NUMBER,
        "flashes": get_flashed_messages_with_categories(),
    }


def get_flashed_messages_with_categories():
    from flask import get_flashed_messages

    return get_flashed_messages(with_categories=True)


# ---------- Storefront ----------

@app.route("/")
def index():
    q = request.args.get("q", "").strip()
    category = request.args.get("category", "All")
    length = (request.args.get("length") or request.args.get("size") or "").strip()

    where = []
    params = []
    if q:
        where.append("(p.name LIKE %s OR p.description LIKE %s OR p.hair_texture LIKE %s)")
        like = f"%{q}%"
        params += [like, like, like]
    if category and category != "All":
        where.append("p.category = %s")
        params.append(category)
    if length:
        where.append(
            "p.is_out_of_stock = FALSE AND EXISTS ("
            "  SELECT 1 FROM product_sizes psf"
            "  WHERE psf.product_id = p.id AND psf.size_label = %s AND psf.stock_qty > 0"
            ")"
        )
        params.append(length)

    where_sql = ("WHERE " + " AND ".join(where)) if where else ""

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)

    cursor.execute(
        f"""
        SELECT p.*,
               COALESCE(SUM(ps.stock_qty), 0) AS total_stock
        FROM products p
        LEFT JOIN product_sizes ps ON ps.product_id = p.id
        {where_sql}
        GROUP BY p.id
        ORDER BY p.created_at DESC
        """,
        params,
    )
    products = cursor.fetchall()

    cursor.execute("SELECT product_id, size_label, stock_qty FROM product_sizes")
    sizes_by_product = {}
    for row in cursor.fetchall():
        sizes_by_product.setdefault(row["product_id"], []).append(row)

    cursor.close()
    conn.close()

    for product in products:
        product["sizes"] = sizes_by_product.get(product["id"], [])
        product["total_stock"] = int(product["total_stock"])

    return render_template(
        "index.html",
        products=products,
        filters={"q": q, "category": category, "length": length},
    )


@app.route("/product/<int:product_id>")
def product_detail(product_id):
    product = fetch_product_with_sizes(product_id)
    if not product:
        flash("Product not found.", "error")
        return redirect(url_for("index"))
    product["total_stock"] = sum(s["stock_qty"] for s in product["sizes"])
    product["is_sold_out"] = bool(product["is_out_of_stock"]) or product["total_stock"] == 0
    return render_template("product_detail.html", product=product)


@app.route("/cart/add", methods=["POST"])
def cart_add():
    data = request.get_json(silent=True) or request.form
    product_id = data.get("product_id")
    size_label = data.get("size_label")
    try:
        quantity = max(1, int(data.get("quantity", 1)))
    except (TypeError, ValueError):
        quantity = 1

    if not product_id or not size_label:
        return jsonify({"ok": False, "error": "Missing product or option"}), 400

    # Validate size exists, has stock, and product isn't flagged out of stock
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT is_out_of_stock FROM products WHERE id = %s", (int(product_id),))
    product = cursor.fetchone()
    cursor.execute(
        "SELECT stock_qty FROM product_sizes WHERE product_id = %s AND size_label = %s",
        (int(product_id), size_label),
    )
    size_row = cursor.fetchone()
    cursor.close()
    conn.close()

    if not product or not size_row:
        return jsonify({"ok": False, "error": "Invalid product or option"}), 400
    if product["is_out_of_stock"] or size_row["stock_qty"] <= 0:
        return jsonify({"ok": False, "error": "This item is out of stock"}), 400
    if quantity > size_row["stock_qty"]:
        return jsonify({"ok": False, "error": f"Only {size_row['stock_qty']} left in this option"}), 400

    if "user_id" not in session:
        session["pending_cart"] = {
            "product_id": int(product_id),
            "size_label": size_label,
            "quantity": quantity,
        }
        return jsonify({"ok": False, "auth_required": True}), 401

    try:
        add_to_cart(session["user_id"], int(product_id), size_label, quantity)
    except mysql.connector.Error:
        return jsonify({"ok": False, "error": "Could not add item"}), 500

    return jsonify({"ok": True, "cart_count": get_cart_count(session["user_id"])})


@app.route("/cart")
@login_required
def cart_page():
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT ci.id AS cart_item_id, ci.quantity, ci.size_label,
               p.id AS product_id, p.name, p.price_ghs, p.image_url, p.is_out_of_stock,
               ps.stock_qty
        FROM cart_items ci
        JOIN products p ON p.id = ci.product_id
        LEFT JOIN product_sizes ps
               ON ps.product_id = ci.product_id AND ps.size_label = ci.size_label
        WHERE ci.user_id = %s
        ORDER BY ci.created_at DESC
        """,
        (session["user_id"],),
    )
    items = cursor.fetchall()
    cursor.close()
    conn.close()

    subtotal = 0
    for item in items:
        item["line_total"] = float(item["price_ghs"]) * item["quantity"]
        item["available"] = (
            not item["is_out_of_stock"]
            and item["stock_qty"] is not None
            and item["quantity"] <= item["stock_qty"]
        )
        subtotal += item["line_total"]

    return render_template("cart.html", items=items, subtotal=subtotal)


@app.route("/cart/update/<int:cart_item_id>", methods=["POST"])
@login_required
def cart_update(cart_item_id):
    try:
        quantity = int(request.form.get("quantity", 1))
    except (TypeError, ValueError):
        quantity = 1
    if quantity < 1:
        flash("Quantity must be at least 1.", "error")
        return redirect(url_for("cart_page"))

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT ci.id, ci.product_id, ci.size_label, ps.stock_qty
        FROM cart_items ci
        LEFT JOIN product_sizes ps
               ON ps.product_id = ci.product_id AND ps.size_label = ci.size_label
        WHERE ci.id = %s AND ci.user_id = %s
        """,
        (cart_item_id, session["user_id"]),
    )
    item = cursor.fetchone()
    if not item:
        cursor.close()
        conn.close()
        flash("Cart item not found.", "error")
        return redirect(url_for("cart_page"))

    if item["stock_qty"] is not None and quantity > item["stock_qty"]:
        cursor.close()
        conn.close()
        flash(f"Only {item['stock_qty']} available in this option.", "error")
        return redirect(url_for("cart_page"))

    cursor.execute(
        "UPDATE cart_items SET quantity = %s WHERE id = %s AND user_id = %s",
        (quantity, cart_item_id, session["user_id"]),
    )
    conn.commit()
    cursor.close()
    conn.close()
    flash("Cart updated.", "success")
    return redirect(url_for("cart_page"))


@app.route("/cart/remove/<int:cart_item_id>", methods=["POST"])
@login_required
def cart_remove(cart_item_id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        "DELETE FROM cart_items WHERE id = %s AND user_id = %s",
        (cart_item_id, session["user_id"]),
    )
    conn.commit()
    cursor.close()
    conn.close()
    flash("Item removed from cart.", "info")
    return redirect(url_for("cart_page"))


# ---------- Checkout & Payments ----------

def get_cart_items_with_stock(user_id):
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT ci.id AS cart_item_id, ci.quantity, ci.size_label,
               p.id AS product_id, p.name, p.price_ghs, p.image_url, p.is_out_of_stock,
               ps.stock_qty
        FROM cart_items ci
        JOIN products p ON p.id = ci.product_id
        LEFT JOIN product_sizes ps
               ON ps.product_id = ci.product_id AND ps.size_label = ci.size_label
        WHERE ci.user_id = %s
        ORDER BY ci.created_at DESC
        """,
        (user_id,),
    )
    items = cursor.fetchall()
    cursor.close()
    conn.close()
    return items


def cart_stock_problems(items):
    problems = []
    for item in items:
        if item["is_out_of_stock"] or item["stock_qty"] is None or item["stock_qty"] <= 0:
            problems.append(f"{item['name']} ({item['size_label']}) is out of stock")
        elif item["quantity"] > item["stock_qty"]:
            problems.append(
                f"{item['name']} ({item['size_label']}): only {item['stock_qty']} left, you have {item['quantity']}"
            )
    return problems


@app.route("/checkout", methods=["GET", "POST"])
@login_required
def checkout():
    items = get_cart_items_with_stock(session["user_id"])
    if not items:
        flash("Your cart is empty.", "info")
        return redirect(url_for("cart_page"))

    subtotal = sum(float(i["price_ghs"]) * i["quantity"] for i in items)

    if request.method == "GET":
        return render_template(
            "checkout.html",
            items=items,
            subtotal=subtotal,
            delivery_zones=DELIVERY_ZONES,
            paystack_enabled=PAYSTACK_ENABLED,
        )

    # POST — validate and create pending order
    name = request.form.get("full_name", "").strip()
    phone = request.form.get("phone", "").strip()
    zone = request.form.get("delivery_zone", "")
    address = request.form.get("address", "").strip()

    if not name or not phone or zone not in DELIVERY_ZONES or not address:
        flash("Please fill in all delivery details.", "error")
        return redirect(url_for("checkout"))

    problems = cart_stock_problems(items)
    if problems:
        for p in problems:
            flash(p, "error")
        return redirect(url_for("cart_page"))

    # Paystack charges items only — delivery is paid to the rider on arrival
    delivery_fee = 0.00
    grand_total = subtotal
    paystack_ref = f"MN-{secrets.token_hex(8).upper()}"

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO orders
            (user_id, customer_name, phone, delivery_address, total_amount_ghs,
             delivery_zone, delivery_fee_ghs, paystack_reference, payment_status, order_status)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'pending', 'pending')
        """,
        (
            session["user_id"], name, phone, address,
            grand_total, zone, delivery_fee, paystack_ref,
        ),
    )
    order_id = cursor.lastrowid
    for item in items:
        cursor.execute(
            """
            INSERT INTO order_items (order_id, product_id, size_label, quantity, unit_price_ghs)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (order_id, item["product_id"], item["size_label"], item["quantity"], item["price_ghs"]),
        )
    conn.commit()

    if not PAYSTACK_ENABLED:
        # WhatsApp confirmation flow: keep the order pending and clear the cart
        cursor.execute(
            "DELETE FROM cart_items WHERE user_id = %s",
            (session["user_id"],),
        )
        conn.commit()
        cursor.close()
        conn.close()
        flash("Order placed! Use the WhatsApp button on your order to confirm payment.", "success")
        return redirect(url_for("dashboard"))

    cursor.close()
    conn.close()

    callback_url = url_for("payment_callback", _external=True)

    payload = {
        "email": session.get("email") or f"customer{session['user_id']}@tiarawigs.com",
        "amount": int(round(grand_total * 100)),
        "currency": "GHS",
        "reference": paystack_ref,
        "channels": ["mobile_money", "card"],
        "callback_url": callback_url,
    }
    try:
        data = paystack_request("https://api.paystack.co/transaction/initialize", payload)
        if data.get("status") and data.get("data", {}).get("authorization_url"):
            return redirect(data["data"]["authorization_url"])
        flash("Could not start payment. Please try again.", "error")
    except Exception:
        flash("Payment gateway error. Please try again.", "error")
    return redirect(url_for("cart_page"))


PAYSTACK_HEADERS = {
    "Authorization": f"Bearer {PAYSTACK_SECRET_KEY}",
    "Content-Type": "application/json",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
}


def paystack_request(url, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=PAYSTACK_HEADERS, method="POST" if payload is not None else "GET")
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def verify_paystack(reference):
    if not PAYSTACK_SECRET_KEY:
        return True
    try:
        data = paystack_request(f"https://api.paystack.co/transaction/verify/{reference}")
        return bool(data.get("status") and data.get("data", {}).get("status") == "success")
    except Exception:
        return False


def fulfill_order(order_id):
    """Mark paid, deduct stock, clear cart. Idempotent via payment_status check."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT * FROM orders WHERE id = %s", (order_id,))
    order = cursor.fetchone()
    if not order or order["payment_status"] == "paid":
        cursor.close()
        conn.close()
        return

    cursor.execute("SELECT * FROM order_items WHERE order_id = %s", (order_id,))
    items = cursor.fetchall()

    for item in items:
        cursor.execute(
            """
            UPDATE product_sizes
            SET stock_qty = GREATEST(stock_qty - %s, 0)
            WHERE product_id = %s AND size_label = %s
            """,
            (item["quantity"], item["product_id"], item["size_label"]),
        )
        # Flag product out of stock if every size is depleted
        cursor.execute(
            """
            UPDATE products p
            SET is_out_of_stock = TRUE
            WHERE p.id = %s AND p.is_out_of_stock = FALSE
              AND NOT EXISTS (
                  SELECT 1 FROM product_sizes ps
                  WHERE ps.product_id = p.id AND ps.stock_qty > 0
              )
            """,
            (item["product_id"],),
        )

    cursor.execute(
        "UPDATE orders SET payment_status = 'paid' WHERE id = %s", (order_id,)
    )
    cursor.execute("DELETE FROM cart_items WHERE user_id = %s", (order["user_id"],))
    conn.commit()
    cursor.close()
    conn.close()


def fulfill_paid_order(paystack_ref):
    """Fulfill by Paystack reference; safe against double-fulfillment."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT id FROM orders WHERE paystack_reference = %s", (paystack_ref,))
    row = cursor.fetchone()
    cursor.close()
    conn.close()
    if row:
        fulfill_order(row["id"])
        return True
    return False


@app.route("/payment/callback")
def payment_callback():
    reference = request.args.get("reference", "")
    demo = request.args.get("demo") == "1"

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT id, payment_status FROM orders WHERE paystack_reference = %s", (reference,))
    order = cursor.fetchone()
    cursor.close()
    conn.close()

    if not order:
        flash("Order not found.", "error")
        return redirect(url_for("index"))

    if order["payment_status"] == "paid":
        return redirect(url_for("dashboard"))

    paid = demo or verify_paystack(reference)
    if paid:
        fulfill_paid_order(reference)
        flash("Payment successful! Your order has been placed.", "success")
        return redirect(url_for("dashboard"))

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE orders SET payment_status = 'failed' WHERE id = %s", (order["id"],)
    )
    conn.commit()
    cursor.close()
    conn.close()
    flash("Payment failed or was cancelled. Please try again.", "error")
    return redirect(url_for("cart_page"))


@app.route("/paystack/webhook", methods=["POST"])
def paystack_webhook():
    payload = request.get_data()
    signature = request.headers.get("x-paystack-signature", "")
    if PAYSTACK_SECRET_KEY:
        expected = hmac.new(
            PAYSTACK_SECRET_KEY.encode("utf-8"), payload, hashlib.sha512
        ).hexdigest()
        if not hmac.compare_digest(expected, signature):
            return jsonify({"status": False, "message": "Invalid signature"}), 401

    try:
        event = json.loads(payload)
    except (ValueError, TypeError):
        return jsonify({"status": False, "message": "Invalid payload"}), 400

    if event.get("event") == "charge.success":
        reference = (event.get("data") or {}).get("reference")
        if reference:
            fulfill_paid_order(reference)

    return "", 200


def whatsapp_order_message(order):
    lines = [
        f"Hello Tiarawigs! I'd like to confirm my order #{order['id']}.",
        "",
        "Items:",
    ]
    for item in order["items"]:
        line_total = float(item["unit_price_ghs"]) * item["quantity"]
        lines.append(
            f"- {item['product_name']} (Length / Option: {item['size_label']}) "
            f"× {item['quantity']} — GH₵ {line_total:.2f}"
        )
    lines += [
        "",
        f"Total: GH₵ {float(order['total_amount_ghs']):.2f}",
        f"Delivery Region: {order.get('delivery_zone') or 'N/A'}",
    ]
    if order.get("customer_name"):
        lines.append(f"Name: {order['customer_name']}")
    if order.get("phone"):
        lines.append(f"Phone: {order['phone']}")
    if order.get("delivery_address"):
        lines.append(f"Address: {order['delivery_address']}")
    lines.append("")
    lines.append("Please confirm availability and delivery details. Thank you!")
    return "\n".join(lines)


def whatsapp_order_link(order):
    number = "".join(c for c in STORE_WHATSAPP_NUMBER if c.isdigit())
    text = urllib.parse.quote(whatsapp_order_message(order))
    return f"https://wa.me/{number}?text={text}"


@app.route("/dashboard")
@login_required
def dashboard():
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        "SELECT * FROM orders WHERE user_id = %s ORDER BY created_at DESC",
        (session["user_id"],),
    )
    orders = cursor.fetchall()
    if orders:
        ids = [o["id"] for o in orders]
        placeholders = ",".join(["%s"] * len(ids))
        cursor.execute(
            f"""
            SELECT oi.*, p.name AS product_name, p.image_url
            FROM order_items oi
            JOIN products p ON p.id = oi.product_id
            WHERE oi.order_id IN ({placeholders})
            ORDER BY oi.id
            """,
            ids,
        )
        items_by_order = {}
        for row in cursor.fetchall():
            items_by_order.setdefault(row["order_id"], []).append(row)
    else:
        items_by_order = {}
    cursor.close()
    conn.close()

    for order in orders:
        order["items"] = items_by_order.get(order["id"], [])
        order["items_total"] = sum(i["quantity"] * float(i["unit_price_ghs"]) for i in order["items"])
        if order["payment_status"] == "pending":
            order["whatsapp_url"] = whatsapp_order_link(order)

    return render_template("dashboard.html", orders=orders)


# ---------- Auth ----------

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not name or not email or not password:
            flash("All fields are required.", "error")
            return render_template("register.html")
        if len(password) < 6:
            flash("Password must be at least 6 characters.", "error")
            return render_template("register.html")

        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        try:
            cursor.execute("SELECT id, oauth_provider FROM users WHERE email = %s", (email,))
            existing = cursor.fetchone()
            if existing:
                flash("An account with that email already exists. Try logging in.", "error")
                return render_template("register.html")

            cursor.execute(
                """
                INSERT INTO users (full_name, email, password_hash, role, oauth_provider)
                VALUES (%s, %s, %s, 'customer', 'local')
                """,
                (name, email, bcrypt.generate_password_hash(password).decode("utf-8")),
            )
            conn.commit()
            user_id = cursor.lastrowid
        except mysql.connector.IntegrityError:
            flash("An account with that email already exists. Try logging in.", "error")
            return render_template("register.html")
        finally:
            cursor.close()
            conn.close()

        session["user_id"] = user_id
        session["username"] = name
        session["email"] = email
        session["role"] = "customer"
        flush_pending_cart(user_id)
        flash("Welcome! Your account has been created.", "success")
        return redirect(url_for("index"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM users WHERE email = %s", (email,))
        user = cursor.fetchone()
        cursor.close()
        conn.close()

        if not user:
            flash("No account found with that email.", "error")
            return render_template("login.html")

        if user["oauth_provider"] in ("google", "facebook"):
            provider = user["oauth_provider"].capitalize()
            flash(f"This email is registered with {provider}. Please use 'Continue with {provider}'.", "error")
            return render_template("login.html")

        if not user["password_hash"] or not bcrypt.check_password_hash(user["password_hash"], password):
            flash("Incorrect password. Please try again.", "error")
            return render_template("login.html")

        session["user_id"] = user["id"]
        session["username"] = user["full_name"]
        session["email"] = user["email"]
        session["role"] = user["role"]

        if user["role"] == "admin":
            flush_pending_cart(user["id"])
            return redirect(url_for("admin_panel"))

        flush_pending_cart(user["id"])
        flash(f"Welcome back, {user['full_name']}!", "success")
        return redirect(url_for("index"))

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("index"))


def _social_login(provider):
    if oauth is None or provider not in oauth._clients:
        flash("Social login keys not configured yet.", "info")
        return redirect(url_for("login"))
    redirect_uri = url_for("oauth_callback", provider=provider, _external=True)
    return oauth.create_client(provider).authorize_redirect(redirect_uri)


def _social_callback(provider):
    if oauth is None or provider not in oauth._clients:
        flash("Social login keys not configured yet.", "info")
        return redirect(url_for("login"))
    try:
        token = oauth.create_client(provider).authorize_access_token()
    except Exception:
        flash("Social login failed. Please try again.", "error")
        return redirect(url_for("login"))

    userinfo = token.get("userinfo") or {}
    email = (userinfo.get("email") or "").lower()
    if not email:
        flash("Could not retrieve your email from the provider.", "error")
        return redirect(url_for("login"))

    name = userinfo.get("name") or email.split("@")[0]
    oauth_id = str(userinfo.get("sub") or userinfo.get("id") or "")

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)

    cursor.execute(
        "SELECT * FROM users WHERE oauth_provider = %s AND oauth_id = %s",
        (provider, oauth_id),
    )
    user = cursor.fetchone()

    if not user:
        cursor.execute("SELECT * FROM users WHERE email = %s", (email,))
        user = cursor.fetchone()
        if user and user["oauth_provider"] not in (None, "local"):
            cursor.close()
            conn.close()
            flash("This email is linked to a different sign-in method.", "error")
            return redirect(url_for("login"))
        if user:
            cursor.execute(
                "UPDATE users SET oauth_provider = %s, oauth_id = %s WHERE id = %s",
                (provider, oauth_id, user["id"]),
            )
            conn.commit()
        else:
            cursor.execute(
                """
                INSERT INTO users (full_name, email, password_hash, role, oauth_provider, oauth_id)
                VALUES (%s, %s, NULL, 'customer', %s, %s)
                """,
                (name, email, provider, oauth_id),
            )
            conn.commit()
            user = {"id": cursor.lastrowid, "full_name": name, "role": "customer", "email": email}

    cursor.close()
    conn.close()

    session["user_id"] = user["id"]
    session["username"] = user["full_name"]
    session["email"] = user.get("email", f"user{user['id']}@tiarawigs.com")
    session["role"] = user.get("role", "customer")
    flush_pending_cart(user["id"])
    flash(f"Welcome, {user['full_name']}!", "success")
    return redirect(url_for("admin_panel") if user.get("role") == "admin" else url_for("index"))


@app.route("/login/google")
def login_google():
    return _social_login("google")


@app.route("/login/google/callback")
def google_callback():
    return _social_callback("google")


@app.route("/login/facebook")
def login_facebook():
    return _social_login("facebook")


@app.route("/login/facebook/callback")
def facebook_callback():
    return _social_callback("facebook")


# ---------- Admin ----------

def format_ghana_phone(phone):
    """Normalize a Ghana phone number to wa.me format (233XXXXXXXXX)."""
    digits = "".join(c for c in (phone or "") if c.isdigit())
    if digits.startswith("0"):
        digits = "233" + digits[1:]
    elif not digits.startswith("233"):
        digits = "233" + digits
    return digits


def whatsapp_dispatch_link(order):
    phone = format_ghana_phone(order.get("phone", ""))
    if not phone:
        return "#"
    items_text = ", ".join(
        f"{i['product_name']} (Length / Option: {i['size_label']} x{i['quantity']})"
        for i in order.get("items", [])
    )
    message = (
        f"Hello {order.get('customer_name', 'customer')}, this is Tiarawigs "
        f"confirming your order #{order['id']}.\n\n"
        f"Items: {items_text}\n"
        f"Delivery: {order.get('delivery_zone', '')}\n"
        f"Address: {order.get('delivery_address', '')}\n"
        f"Total: GH₵ {float(order.get('total_amount_ghs') or 0):.2f}\n\n"
        "Please confirm the delivery fee with the rider on arrival. Thank you!"
    )
    return f"https://wa.me/{phone}?text={urllib.parse.quote(message)}"


ALLOWED_CATEGORIES = (
    "Lace Front Wigs",
    "Closure Wigs",
    "Bundles & Frontals",
    "Braided Wigs",
    "Hair Care & Accessories",
)
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}
SIZE_PRESETS = {
    "standard_lengths": [f'{n}"' for n in range(10, 32, 2)],
    "braided_lengths": ['14"', '18"', '22"', '26"', '30"'],
    "standard": ["Standard"],
}


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def compress_image(file):
    """Compress an uploaded image in memory to an optimized JPEG (max width 1200px, q=82)."""
    from PIL import Image

    img = Image.open(file.stream).convert("RGB")
    if img.width > 1200:
        ratio = 1200 / img.width
        img = img.resize((1200, int(img.height * ratio)), Image.LANCZOS)

    buffer = io.BytesIO()
    img.save(buffer, "JPEG", quality=82, optimize=True)
    buffer.seek(0)
    return buffer


def save_upload(file):
    """Compress an upload, then store it on Cloudinary when configured, else in static/uploads.

    Returns (image_url, error_message); error_message is None on a clean Cloudinary upload.
    """
    if not file or file.filename == "":
        return None, None
    if not allowed_file(file.filename):
        return None, None

    try:
        buffer = compress_image(file)
    except Exception:
        return None, None

    base = Path(secure_filename(file.filename)).stem or "product"
    error = None

    if CLOUDINARY_ENABLED:
        try:
            result = cloudinary.uploader.upload(
                buffer,
                folder="tiarawigs",
                public_id=f"{base}-{secrets.token_hex(4)}",
                resource_type="image",
            )
            secure_url = result.get("secure_url")
            if secure_url:
                return secure_url, None
            error = "Cloudinary upload failed: response did not include secure_url"
        except Exception as e:
            error = f"Cloudinary upload failed: {e}"
    elif IS_PRODUCTION:
        error = (
            "Cloudinary is not configured in this environment — set "
            "CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY and CLOUDINARY_API_SECRET. "
            "Fell back to local static/uploads storage."
        )

    try:
        filename = f"{base}.jpg"
        # avoid collisions
        counter = 1
        while (UPLOADS_DIR / filename).exists():
            filename = f"{base}-{counter}.jpg"
            counter += 1

        with open(UPLOADS_DIR / filename, "wb") as f:
            f.write(buffer.getvalue())
        return f"/static/uploads/{filename}", error
    except Exception as e:
        return None, error or f"Local image save failed: {e}"


def fetch_product_with_sizes(product_id):
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT * FROM products WHERE id = %s", (product_id,))
    product = cursor.fetchone()
    if product:
        cursor.execute(
            "SELECT id, size_label, stock_qty FROM product_sizes WHERE product_id = %s ORDER BY id",
            (product_id,),
        )
        product["sizes"] = cursor.fetchall()
    cursor.close()
    conn.close()
    return product


def parse_size_stock(form):
    """Zip submitted size_labels[] with stock_qtys[] into {label: qty}."""
    labels = form.getlist("size_labels")
    qtys = form.getlist("stock_qtys")
    result = {}
    for label, qty in zip(labels, qtys):
        label = label.strip()
        if not label:
            continue
        try:
            result[label] = max(0, int(qty))
        except (TypeError, ValueError):
            result[label] = 0
    return result


def sync_product_sizes(product_id, size_stock):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM product_sizes WHERE product_id = %s", (product_id,))
    for label, qty in size_stock.items():
        cursor.execute(
            "INSERT INTO product_sizes (product_id, size_label, stock_qty) VALUES (%s, %s, %s)",
            (product_id, label, qty),
        )
    conn.commit()
    cursor.close()
    conn.close()


@app.route("/admin")
@admin_required
def admin_panel():
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)

    cursor.execute("SELECT COUNT(*) AS c FROM products")
    total_products = cursor.fetchone()["c"]
    cursor.execute("SELECT COUNT(*) AS c FROM users")
    total_users = cursor.fetchone()["c"]

    cursor.execute(
        """
        SELECT p.*,
               COALESCE(SUM(ps.stock_qty), 0) AS total_stock,
               COALESCE(SUM(CASE WHEN ps.stock_qty <= 5 THEN ps.stock_qty ELSE 0 END), 0) AS low_units
        FROM products p
        LEFT JOIN product_sizes ps ON ps.product_id = p.id
        GROUP BY p.id
        ORDER BY p.created_at DESC
        """
    )
    products = cursor.fetchall()

    cursor.execute("SELECT product_id, size_label, stock_qty FROM product_sizes")
    sizes_by_product = {}
    for row in cursor.fetchall():
        sizes_by_product.setdefault(row["product_id"], []).append(row)

    cursor.execute(
        """
        SELECT o.*, u.full_name AS customer_name_db, u.email AS customer_email,
               (SELECT COUNT(*) FROM order_items oi WHERE oi.order_id = o.id) AS item_count
        FROM orders o
        JOIN users u ON u.id = o.user_id
        ORDER BY o.created_at DESC
        """
    )
    orders = cursor.fetchall()
    order_items_by_order = {}
    if orders:
        order_ids = [o["id"] for o in orders]
        placeholders = ",".join(["%s"] * len(order_ids))
        cursor.execute(
            f"""
            SELECT oi.*, p.name AS product_name
            FROM order_items oi
            JOIN products p ON p.id = oi.product_id
            WHERE oi.order_id IN ({placeholders})
            ORDER BY oi.id
            """,
            order_ids,
        )
        for row in cursor.fetchall():
            order_items_by_order.setdefault(row["order_id"], []).append(row)

    cursor.close()
    conn.close()

    out_of_stock_count = 0
    low_stock_count = 0
    for product in products:
        product["sizes"] = sizes_by_product.get(product["id"], [])
        product["total_stock"] = int(product["total_stock"])
        product["is_sold_out"] = bool(product["is_out_of_stock"]) or product["total_stock"] == 0
        if product["is_sold_out"]:
            out_of_stock_count += 1
        elif product["total_stock"] <= 10:
            low_stock_count += 1

    for order in orders:
        order["items"] = order_items_by_order.get(order["id"], [])
        order["whatsapp_url"] = whatsapp_dispatch_link(order)

    return render_template(
        "admin.html",
        products=products,
        orders=orders,
        stats={
            "total_products": total_products,
            "out_of_stock": out_of_stock_count,
            "low_stock": low_stock_count,
            "total_users": total_users,
        },
    )


@app.route("/admin/products/add", methods=["GET", "POST"])
@admin_required
def admin_product_add():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        category = request.form.get("category", "")
        hair_texture = request.form.get("hair_texture", "").strip()[:80] or None
        description = request.form.get("description", "").strip()
        price = request.form.get("price_ghs", "")
        size_stock = parse_size_stock(request.form)

        if not name or category not in ALLOWED_CATEGORIES:
            flash("Name and a valid category are required.", "error")
            return redirect(url_for("admin_panel"))
        try:
            price = float(price)
            if price < 0:
                raise ValueError
        except (TypeError, ValueError):
            flash("A valid price is required.", "error")
            return redirect(url_for("admin_panel"))
        if not size_stock:
            flash("Add at least one length/option with stock.", "error")
            return redirect(url_for("admin_panel"))

        image_url, upload_error = save_upload(request.files.get("image"))
        if upload_error:
            flash(upload_error, "error")
        if not image_url:
            image_url = "/static/uploads/placeholder.png"

        total_stock = sum(size_stock.values())
        manual_oos = request.form.get("manual_out_of_stock") == "1"
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO products (name, category, hair_texture, description, price_ghs, image_url, is_out_of_stock)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (name, category, hair_texture, description, price, image_url, manual_oos or total_stock == 0),
        )
        product_id = cursor.lastrowid
        conn.commit()
        cursor.close()
        conn.close()

        sync_product_sizes(product_id, size_stock)
        flash(f"'{name}' added to the store.", "success")
        return redirect(url_for("admin_panel"))

    return render_template("admin_edit_product.html", product=None, action=url_for("admin_product_add"), size_presets=SIZE_PRESETS)


@app.route("/admin/products/<int:product_id>/edit", methods=["GET", "POST"])
@admin_required
def admin_product_edit(product_id):
    product = fetch_product_with_sizes(product_id)
    if not product:
        flash("Product not found.", "error")
        return redirect(url_for("admin_panel"))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        category = request.form.get("category", "")
        hair_texture = request.form.get("hair_texture", "").strip()[:80] or None
        description = request.form.get("description", "").strip()
        price = request.form.get("price_ghs", "")
        size_stock = parse_size_stock(request.form)

        if not name or category not in ALLOWED_CATEGORIES:
            flash("Name and a valid category are required.", "error")
            return redirect(url_for("admin_product_edit", product_id=product_id))
        try:
            price = float(price)
            if price < 0:
                raise ValueError
        except (TypeError, ValueError):
            flash("A valid price is required.", "error")
            return redirect(url_for("admin_product_edit", product_id=product_id))
        if not size_stock:
            flash("Add at least one length/option with stock.", "error")
            return redirect(url_for("admin_product_edit", product_id=product_id))

        new_image, upload_error = save_upload(request.files.get("image"))
        if upload_error:
            flash(upload_error, "error")
        image_url = new_image or product["image_url"]
        total_stock = sum(size_stock.values())
        manual_oos = request.form.get("manual_out_of_stock") == "1"

        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE products
            SET name = %s, category = %s, hair_texture = %s, description = %s, price_ghs = %s,
                image_url = %s, is_out_of_stock = %s
            WHERE id = %s
            """,
            (name, category, hair_texture, description, price, image_url, manual_oos or total_stock == 0, product_id),
        )
        conn.commit()
        cursor.close()
        conn.close()

        sync_product_sizes(product_id, size_stock)
        flash(f"'{name}' updated.", "success")
        return redirect(url_for("admin_panel"))

    return render_template("admin_edit_product.html", product=product, action=url_for("admin_product_edit", product_id=product_id), size_presets=SIZE_PRESETS)


@app.route("/admin/products/<int:product_id>/toggle-stock", methods=["POST"])
@admin_required
def admin_product_toggle_stock(product_id):
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT is_out_of_stock FROM products WHERE id = %s", (product_id,))
    row = cursor.fetchone()
    if row:
        cursor.execute(
            "UPDATE products SET is_out_of_stock = NOT is_out_of_stock WHERE id = %s",
            (product_id,),
        )
        conn.commit()
    cursor.close()
    conn.close()
    if row:
        flash("Stock status updated.", "success")
    return redirect(url_for("admin_panel"))


@app.route("/admin/orders/<int:order_id>/status", methods=["POST"])
@admin_required
def admin_order_status(order_id):
    new_status = request.form.get("order_status", "")
    new_payment = request.form.get("payment_status", "")
    allowed = ("pending", "processing", "shipped", "delivered", "cancelled")
    allowed_payment = ("pending", "paid", "failed")
    if new_status not in allowed or new_payment not in allowed_payment:
        flash("Invalid order status.", "error")
        return redirect(url_for("admin_panel"))

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT payment_status FROM orders WHERE id = %s", (order_id,))
    order = cursor.fetchone()
    if not order:
        cursor.close()
        conn.close()
        flash("Order not found.", "error")
        return redirect(url_for("admin_panel"))

    should_fulfill = new_payment == "paid" and order["payment_status"] != "paid"
    cursor.execute(
        "UPDATE orders SET order_status = %s WHERE id = %s",
        (new_status, order_id),
    )
    if not should_fulfill:
        cursor.execute(
            "UPDATE orders SET payment_status = %s WHERE id = %s",
            (new_payment, order_id),
        )
    conn.commit()
    cursor.close()
    conn.close()

    if should_fulfill:
        fulfill_order(order_id)
        flash(f"Order #{order_id} marked as paid — stock updated.", "success")
    else:
        flash(f"Order #{order_id} marked as {new_status}.", "success")
    return redirect(url_for("admin_panel"))


@app.route("/admin/products/<int:product_id>/delete", methods=["POST"])
@admin_required
def admin_product_delete(product_id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM products WHERE id = %s", (product_id,))
    conn.commit()
    cursor.close()
    conn.close()
    flash("Product deleted.", "success")
    return redirect(url_for("admin_panel"))


if __name__ == "__main__":
    app.run(debug=True)
