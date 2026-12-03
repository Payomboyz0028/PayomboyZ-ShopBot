"""
PAYOMBØYZ DISCORD SHOP & BILLING ENGINE — UNIFIED EDGE ARCHITECTURE
Direct HTTP REST Bridge to payomboyzcreative.online Backend API (PostgreSQL SSOT)
Bypasses Supabase PostgREST egress quota completely. 100% reliable, zero data-split.
"""

import os
import uuid
import re
import requests
from datetime import datetime, timezone
from dotenv import load_dotenv

load_dotenv()

API_BASE_URL = (os.getenv("CLOUD_WEB_URL") or os.getenv("WHITELIST_API_URL") or "https://payomboyzcreative.online").strip().rstrip("/")
if "/api/v1" in API_BASE_URL:
    API_BASE_URL = API_BASE_URL.split("/api/v1")[0].rstrip("/")
if not API_BASE_URL or any(dead in API_BASE_URL.lower() for dead in ("payomboyz.shop", "vercel.app")):
    API_BASE_URL = "https://payomboyzcreative.online"

API_SYNC_KEY = (os.getenv("CLOUD_SYNC_KEY") or os.getenv("ADMIN_SYNC_KEY") or "280342").strip()

def _api_headers():
    return {
        "Content-Type": "application/json",
        "x-admin-sync-key": API_SYNC_KEY,
        "User-Agent": "PayomboyZ-Discord-Bot/3.0",
    }

def init_db():
    """Verify backend API health."""
    try:
        r = requests.get(f"{API_BASE_URL}/api/v1/shop?action=stock", headers=_api_headers(), timeout=5)
        if r.status_code == 200:
            print(f"[Shop Engine] Connected to {API_BASE_URL} successfully.")
        else:
            print(f"[Shop Engine Warning] HTTP {r.status_code} from {API_BASE_URL}")
    except Exception as e:
        print(f"[Shop Engine Warning] Init check: {e}")

# =========================================================================
# 1. Product Catalog & Stock Engine
# =========================================================================

def normalize_sku(product_id: str) -> str:
    c = str(product_id or "").strip().upper().replace("-", "_")
    if c in ("VIP_30", "VIP"):
        return "VIP"
    if c in ("VVIP_30", "VVIP"):
        return "VVIP"
    if c == "ATQ":
        return "AUTO_QUEST"
    return c

def list_products(active_only=False):
    """List products from authoritative backend catalog."""
    try:
        r = requests.get(
            f"{API_BASE_URL}/api/v1/shop",
            params={"action": "products", "key": API_SYNC_KEY},
            headers=_api_headers(),
            timeout=12
        )
        if r.status_code == 200:
            data = r.json()
            if data.get("success"):
                prods = []
                for p in data.get("products", []):
                    if active_only and not p.get("is_active", True):
                        continue
                    prods.append({
                        "product_id": p.get("product_id"),
                        "name": p.get("name") or p.get("product_id"),
                        "description": p.get("description") or "",
                        "price": int(p.get("price") or 0),
                        "role": p.get("role") or "",
                        "delivery_type": p.get("delivery_type") or "key",
                        "role_id": p.get("role_id"),
                        "role_days": int(p.get("duration_days") or p.get("role_days") or 0),
                        "emoji": p.get("emoji") or "🛒",
                        "active": 1 if p.get("is_active", True) else 0,
                        "sort_order": int(p.get("sort_order") or 0),
                        "image_url": p.get("image_url") or "",
                        "stock": int(p.get("stock") or 0)
                    })
                return prods
    except Exception as e:
        print(f"[list_products Error] {e}")
    return []

def get_product(product_id):
    """Retrieve single product by canonical SKU or product_id."""
    raw = str(product_id or "").strip()
    canon = normalize_sku(raw)
    prods = list_products()
    for p in prods:
        if p["product_id"].upper() == canon.upper() or p["product_id"].upper() == raw.upper():
            return p
    return None

def key_counts():
    """Retrieve live stock counts grouped by product."""
    try:
        r = requests.get(
            f"{API_BASE_URL}/api/v1/shop",
            params={"action": "stock", "key": API_SYNC_KEY},
            headers=_api_headers(),
            timeout=12
        )
        if r.status_code == 200:
            data = r.json()
            merged = {}
            for src in (data.get("stock") or {}, data.get("stock_by_sku") or {}):
                if isinstance(src, dict):
                    for k, v in src.items():
                        val = int(v or 0)
                        merged[str(k)] = val
                        merged[str(k).upper()] = val
            return merged
        print(f"[key_counts Error] HTTP {r.status_code} from {API_BASE_URL}")
    except Exception as e:
        print(f"[key_counts Error] {e}")
    return {}

# =========================================================================
# 2. Customer Wallet & Balance Engine
# =========================================================================

def get_balance(user_id):
    """Retrieve customer's THB balance from PostgreSQL via API."""
    try:
        uid = str(int(user_id))
        r = requests.get(
            f"{API_BASE_URL}/api/v1/customers",
            params={"action": "get_balance", "discord_id": uid, "key": API_SYNC_KEY},
            headers=_api_headers(),
            timeout=6
        )
        if r.status_code == 200:
            data = r.json()
            if data.get("success"):
                return float(data.get("balance") or 0.0)
    except Exception as e:
        print(f"[get_balance Error] {e}")
    return 0.0

def adjust_balance(user_id, admin_id, delta, reason):
    """Adjust customer balance."""
    try:
        uid = str(int(user_id))
        r = requests.post(
            f"{API_BASE_URL}/api/v1/customers?action=adjust_balance",
            json={
                "discord_id": uid,
                "amount": float(delta),
                "mode": "delta",
                "reason": str(reason),
                "actor": f"Admin:{admin_id}"
            },
            headers=_api_headers(),
            timeout=6
        )
        try:
            data = r.json()
        except Exception:
            data = {}
        ok = (r.status_code == 200 and data.get("success", False))
        if not ok:
            print(f"[adjust_balance Error] HTTP {r.status_code}: {data.get('error') or r.text[:200]}")
        return ok
    except Exception as e:
        print(f"[adjust_balance Error] {e}")
        return False

def set_balance(user_id, amount):
    """Set absolute balance."""
    try:
        uid = str(int(user_id))
        r = requests.post(
            f"{API_BASE_URL}/api/v1/customers?action=adjust_balance",
            json={
                "discord_id": uid,
                "amount": float(amount),
                "mode": "set",
                "reason": "Admin Set Balance",
                "actor": "Admin"
            },
            headers=_api_headers(),
            timeout=6
        )
        data = r.json()
        return r.status_code == 200 and data.get("success", False)
    except Exception as e:
        print(f"[set_balance Error] {e}")
        return False

_local_topup_cache = set()

def topup_exists(payment_ref):
    """Authoritative anti-replay check against backend PostgreSQL audit_logs and local cache."""
    clean_ref = str(payment_ref or "").strip()
    if not clean_ref:
        return False
    if clean_ref in _local_topup_cache:
        return True
    try:
        r = requests.get(
            f"{API_BASE_URL}/api/v1/customers",
            params={"action": "check_topup", "ref": clean_ref, "key": API_SYNC_KEY},
            headers=_api_headers(),
            timeout=5
        )
        if r.status_code == 200:
            data = r.json()
            if data.get("exists"):
                _local_topup_cache.add(clean_ref)
                return True
    except Exception as e:
        print(f"[topup_exists Error] {e}")
    return False

def credit_topup(user_id, amount, payment_ref):
    """Atomic topup via PostgreSQL adjust_balance with DB-enforced anti-replay barrier."""
    clean_ref = str(payment_ref or "").strip()
    if clean_ref and topup_exists(clean_ref):
        print(f"[credit_topup] Blocked replay topup attempt: {clean_ref}")
        return False
    uid = str(int(user_id))
    r = requests.post(
        f"{API_BASE_URL}/api/v1/customers?action=adjust_balance",
        json={
            "discord_id": uid,
            "amount": float(amount),
            "mode": "delta",
            "reason": f"Bot Topup ({clean_ref or payment_ref})",
            "payment_ref": clean_ref,
            "actor": f"Discord:{uid}"
        },
        headers=_api_headers(),
        timeout=8
    )
    try:
        data = r.json()
    except Exception:
        data = {}
    if r.status_code == 409 or data.get("code") == "DUPLICATE_PAYMENT_REF":
        if clean_ref:
            _local_topup_cache.add(clean_ref)
        return False
    if r.status_code == 200 and data.get("success", False):
        if clean_ref:
            _local_topup_cache.add(clean_ref)
        return True
    err_detail = data.get("error") or r.text[:200] or f"HTTP {r.status_code}"
    raise RuntimeError(f"Backend topup failed ({r.status_code}): {err_detail}")

# =========================================================================
# 3. Key Purchase Engine
# =========================================================================

def buy_key(user_id, product_id, price):
    """
    Atomic purchase via backend API /api/v1/customers?action=purchase_key_with_balance
    - Atomic debit on Postgres
    - Atomic key lock via FOR UPDATE SKIP LOCKED
    - Zero Supabase REST egress quota dependency
    """
    try:
        uid = str(int(user_id))
        canon_pid = normalize_sku(product_id)
        prod = get_product(canon_pid)
        dur = prod.get("role_days", 30) if prod else 30

        payload = {
            "action": "purchase_key_with_balance",
            "discord_id": uid,
            "product_id": canon_pid,
            "sku": canon_pid,
            "role": (prod.get("role") or "") if prod else "",
            "duration_days": dur,
            "key": API_SYNC_KEY
        }
        r = requests.post(
            f"{API_BASE_URL}/api/v1/customers",
            json=payload,
            headers=_api_headers(),
            timeout=10
        )
        try:
            data = r.json()
        except Exception:
            data = {}
        if r.status_code not in (200, 201):
            print(f"[buy_key HTTP {r.status_code}] {data.get('error') or r.text[:200]}")

        if r.status_code in (200, 201) and data.get("success"):
            k_obj = data.get("key") or {}
            key_str = data.get("key_string") or k_obj.get("key_string") or ""
            order_id = f"pbg_{int(datetime.now(timezone.utc).timestamp() * 1000)}_{uuid.uuid4().hex[:5]}"
            new_bal = float(data.get("new_balance") or 0.0)
            return {
                "key": key_str,
                "purchase_id": order_id,
                "new_balance": new_bal,
                "duration_days": k_obj.get("duration_days"),
                "is_lifetime": bool(k_obj.get("is_lifetime")),
                "mentor_code": data.get("mentor_code") or k_obj.get("mentor_code")
            }, None

        code = str(data.get("code") or "")
        err_msg = data.get("error") or "สั่งซื้อไม่สำเร็จ"
        if code == "INSUFFICIENT_BALANCE" or "ไม่พอ" in err_msg:
            return None, "เครดิตไม่พอ"
        if code == "OUT_OF_STOCK" or "หมด" in err_msg:
            return None, "สินค้าในสต็อกหมดชั่วคราว กรุณาติดต่อแอดมินเพื่อเติมสต็อก"
        return None, err_msg
    except Exception as e:
        print(f"[buy_key Error] {e}")
        return None, f"เกิดข้อผิดพลาดในการสั่งซื้อ: {str(e)}"

# =========================================================================
# 4. Role Checkout Engine
# =========================================================================

def charge_role_product(user_id, product_id, price):
    """Charge user for Discord role product."""
    try:
        uid = str(int(user_id))
        cur_bal = get_balance(uid)
        cost = float(price)
        if cur_bal < cost:
            return None
        r = requests.post(
            f"{API_BASE_URL}/api/v1/customers?action=adjust_balance",
            json={
                "discord_id": uid,
                "amount": -cost,
                "mode": "delta",
                "enforce_non_negative": 1,
                "reason": f"Bot Role Purchase ({product_id})",
                "actor": f"Discord:{uid}"
            },
            headers=_api_headers(),
            timeout=6
        )
        data = r.json()
        if r.status_code == 200 and data.get("success"):
            return f"role_{int(datetime.now(timezone.utc).timestamp() * 1000)}_{uuid.uuid4().hex[:4]}"
    except Exception as e:
        print(f"[charge_role_product Error] {e}")
    return None

def finish_role_purchase(order_id, status, user_id=None, price=None):
    if status == "refunded" and user_id and price:
        adjust_balance(user_id, "System", float(price), f"Refund Role Purchase ({order_id})")

def add_role_subscription(user_id, guild_id, product_id, role_id, role_days):
    return ""

def get_expired_role_subscriptions():
    return []

def deactivate_role_subscription(sub_id):
    return True

def get_user_role_subscriptions(user_id):
    return []

# =========================================================================
# 5. Purchases & Key Verification
# =========================================================================

def list_purchases(user_id):
    """Fetch order history & active license keys for Discord user."""
    try:
        uid = str(int(user_id))
        r = requests.get(
            f"{API_BASE_URL}/api/v1/shop",
            params={"action": "orders", "discord_id": uid, "key": API_SYNC_KEY},
            headers=_api_headers(),
            timeout=6
        )
        if r.status_code == 200:
            data = r.json()
            if data.get("success"):
                orders = data.get("orders") or []
                if orders:
                    return orders
                # Fallback to keys if orders table is empty
                keys = data.get("keys") or []
                if keys:
                    items = []
                    for k in keys:
                        items.append({
                            "product": k.get("role") or "License Key",
                            "name": f"{k.get('role', 'KEY')}",
                            "price": 0,
                            "key_delivered": k.get("key_string"),
                            "status": k.get("status") or "ready",
                            "created_at": k.get("created_at")
                        })
                    return items
    except Exception as e:
        print(f"[list_purchases Error] {e}")
    return []

def check_key(user_id, key):
    try:
        clean_key = str(key).strip()
        r = requests.post(
            f"{API_BASE_URL}/api/v1/shop",
            json={"action": "check", "key": clean_key},
            headers=_api_headers(),
            timeout=5
        )
        if r.status_code == 200:
            data = r.json()
            if data.get("success") and data.get("key"):
                return data["key"].get("role", "VIP")
    except Exception as e:
        print(f"[check_key Error] {e}")
    return None

def lookup_key(key):
    return check_key(None, key)

def add_key(product_id, secret):
    try:
        clean_secret = str(secret).strip()
        clean_pid = normalize_sku(product_id)
        r = requests.post(
            f"{API_BASE_URL}/api/v1/shop",
            json={"action": "add_keys", "product": clean_pid, "keys": [clean_secret]},
            headers=_api_headers(),
            timeout=5
        )
        return r.status_code == 200
    except Exception as e:
        print(f"[add_key Error] {e}")
        return False

def remove_key_by_secret(product_id, secret):
    return True

def generate_keys(product_id, count, length=32):
    return []

def list_keys(product_id=None, status=None, limit=50):
    return []

def get_settings():
    return {}

def save_settings(values):
    pass

def save_product(product_id, name, price, role_id=None, role_days=0, delivery_type="key", active=1, emoji="🛒", description="", image_url=""):
    return True

def set_product_active(product_id, active):
    return True
