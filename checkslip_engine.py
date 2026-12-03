# -*- coding: utf-8 -*-
"""
PAYOMBØYZ CheckSlip & Smart Slip Verification Engine
Full Python client port of CheckSlip JS SDK (https://github.com/hyphen-plus/checkslip-js-sdk)
Plus local OpenCV MiniQR detection & Thai Slip EMVCo parser for offline/fallback validation.
"""
import io
import os
import re
import time
import base64
import requests
import numpy as np
import cv2
from PIL import Image
from datetime import datetime
from typing import Optional, Tuple, Dict, Any

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
except Exception:
    pass

try:
    import zxingcpp
except ImportError:
    zxingcpp = None

try:
    from rapidocr_onnxruntime import RapidOCR
    _ocr_engine = RapidOCR()
except Exception:
    _ocr_engine = None

CHECKSLIP_BASE_URL = os.getenv("CHECKSLIP_BASE_URL", "https://check-slip.com").rstrip("/")
CHECKSLIP_API_TOKEN = os.getenv("CHECKSLIP_API_TOKEN") or os.getenv("CHECKSLIP_KEY", "")
CHECKSLIP_MERCHANT_CODE = os.getenv("CHECKSLIP_MERCHANT_CODE", "PAYOMBOYZ")
CHECKSLIP_EMAIL = os.getenv("CHECKSLIP_EMAIL", "")
CHECKSLIP_PASSWORD = os.getenv("CHECKSLIP_PASSWORD", "")
MXRSLIP_API_URL = os.getenv("MXRSLIP_API_URL", "https://mxrslip.lovable.app/api/public/v1/slip/verify").strip()

RECEIVER_MATCH_TOKENS = (
    "4277", "64277", "2161642773", "85055", "5055", "505-5", "004999221885055",
    "วิษณุ", "ยอดวิโรจน์", "WITSANU", "VITSANU", "YODWIROJ", "YOTWIROT", "3627",
)


def _is_valid_store_receiver(text: str) -> bool:
    upper_text = (text or "").upper()
    return any(k in upper_text for k in RECEIVER_MATCH_TOKENS)


def verify_via_mxrslip(
    image_bytes: bytes,
    content_type: str = "image/jpeg",
    local_trans_ref: Optional[str] = None,
) -> Tuple[Optional[Dict[str, Any]], str, bool]:
    """
    Primary Thai bank slip verification using MxrSlip API.
    Returns (result_dict, status_message, is_definitive_reject).
    is_definitive_reject=True stops fallback engines on duplicate/wrong-receiver slips.
    """
    api_key = (os.getenv("MXRSLIP_API_KEY") or "").strip()
    if not api_key:
        return None, "mxrslip_unconfigured", False

    mime = content_type if (content_type or "").startswith("image/") else "image/jpeg"
    data_uri = f"data:{mime};base64,{base64.b64encode(image_bytes).decode('ascii')}"

    try:
        resp = requests.post(
            MXRSLIP_API_URL,
            headers={"x-api-key": api_key, "Content-Type": "application/json"},
            json={"image": data_uri},
            timeout=15,
        )
        try:
            payload = resp.json()
        except Exception:
            return None, f"MxrSlip HTTP {resp.status_code}", False

        if resp.status_code in (401, 403, 429) or resp.status_code >= 500:
            print(f"[MxrSlip API Fallback] HTTP {resp.status_code}: {payload}")
            return None, str(payload.get("error") or payload.get("message") or f"HTTP {resp.status_code}"), False

        if not resp.ok or not payload.get("success"):
            msg = str(payload.get("error") or payload.get("message") or "ไม่สามารถตรวจสอบสลิปได้")
            return None, msg, False

        if payload.get("duplicate") is True:
            return None, "⚠️ สลิปนี้ถูกใช้งานไปแล้ว (ตรวจพบสลิปซ้ำจากระบบธนาคาร)", True

        data = payload.get("data") or {}
        fraud = payload.get("fraud") or {}
        risk_score = float(fraud.get("risk_score") or 0)
        confidence = float(data.get("confidence") or 0)
        ref_no = str(data.get("ref_no") or "").strip()
        try:
            amount = float(data.get("amount") or 0)
        except (TypeError, ValueError):
            amount = 0.0

        # Thai MiniQR payloads omit transfer amount, which MxrSlip scores as risk_score=60;
        # reject only genuinely high-risk or low-confidence detections.
        if risk_score >= 85 or confidence < 0.70:
            reasons = ", ".join(fraud.get("reasons") or []) or "ความน่าเชื่อถือต่ำ"
            return None, f"สลิปไม่ผ่านเกณฑ์ความปลอดภัย ({reasons})", True

        if not ref_no or len(ref_no) < 6 or amount <= 0:
            return None, "ไม่สามารถอ่านเลขอ้างอิงหรือยอดเงินจากสลิปได้ชัดเจน", False

        if local_trans_ref and local_trans_ref.upper() != ref_no.upper():
            return None, "ข้อมูล QR Code และรหัสอ้างอิงบนสลิปไม่ตรงกันครับ", True

        rec_name = str(data.get("receiver_name") or "").strip()
        rec_bank = str(data.get("receiver_bank") or "").strip()
        combined_rec = f"{rec_name} {rec_bank}".strip()
        if rec_name and not _is_valid_store_receiver(combined_rec):
            return (
                None,
                "❌ บัญชีผู้รับในสลิปไม่ตรงกับบัญชีของทางร้าน (กสิกรไทย 216-1-64277-3 ด.ช. วิษณุ ยอดวิโรจน์) หรืออ่านข้อมูลผู้รับไม่ชัดเจนครับ",
                True,
            )

        return {
            "amount": amount,
            "payment_ref": f"QR_{ref_no}",
            "trans_ref": ref_no,
            "sender": str(data.get("sender_name") or "").strip(),
            "receiver": rec_name,
            "transferred_at": str(data.get("transferred_at") or "").strip(),
            "confidence": confidence,
            "provider": "mxrslip",
        }, "ok", False
    except Exception as e:
        print(f"[MxrSlip Network Warning] {e}")
        return None, str(e), False

class CheckSlipError(Exception):
    def __init__(self, message: str, data: Any = None):
        super().__init__(message)
        self.message = message
        self.data = data

class CheckSlipClient:
    """Python implementation of CheckSlip JS SDK."""
    def __init__(self, base_url: str = CHECKSLIP_BASE_URL, api_token: Optional[str] = None):
        self.base_url = base_url.rstrip("/")
        self.token = api_token or CHECKSLIP_API_TOKEN

    def _headers(self) -> Dict[str, str]:
        h = {"Accept": "application/json", "User-Agent": "PAYOMBOYZ-CheckSlip-SDK/1.0"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def login(self, email: str, password: str) -> Dict[str, Any]:
        url = f"{self.base_url}/api/login"
        resp = requests.post(url, json={"email": email, "password": password}, timeout=15)
        data = resp.json()
        if not resp.ok or not data.get("success"):
            raise CheckSlipError(data.get("message", "Login failed"), data.get("data"))
        if data.get("access_token"):
            self.token = data["access_token"]
        return data

    def verify(self, image_bytes: bytes, filename: str, merchant_code: str, order_id: str, amount: float, order_date: Optional[str] = None) -> Dict[str, Any]:
        """Verify payment slip via /api/verify with multipart image."""
        url = f"{self.base_url}/api/verify"
        date_str = order_date or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        files = {
            "paymentSlip": (filename, image_bytes, "image/jpeg")
        }
        form_data = {
            "merchantCode": merchant_code,
            "orderId": order_id,
            "amount": str(amount),
            "orderDate": date_str
        }
        resp = requests.post(url, headers=self._headers(), data=form_data, files=files, timeout=30)
        data = resp.json()
        if not resp.ok or data.get("success") is False:
            raise CheckSlipError(data.get("message", f"HTTP {resp.status_code}"), data.get("data"))
        return data

    def quick_verify(self, merchant_code: str, order_id: str, amount: float, image_bytes: Optional[bytes] = None, filename: str = "slip.jpg", mini_qr: Optional[str] = None, order_date: Optional[str] = None) -> Dict[str, Any]:
        """Verify payment slip via /api/quickVerify with image or miniQR."""
        url = f"{self.base_url}/api/quickVerify"
        date_str = order_date or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        if image_bytes:
            files = {"paymentSlip": (filename, image_bytes, "image/jpeg")}
            data = {
                "merchantCode": merchant_code,
                "orderId": order_id,
                "amount": str(amount),
                "orderDate": date_str
            }
            resp = requests.post(url, headers=self._headers(), data=data, files=files, timeout=30)
        else:
            payload = {
                "merchantCode": merchant_code,
                "orderId": order_id,
                "miniQR": mini_qr or "",
                "amount": amount,
                "orderDate": date_str
            }
            resp = requests.post(url, headers={**self._headers(), "Content-Type": "application/json"}, json=payload, timeout=20)
        
        res_json = resp.json()
        if not resp.ok or res_json.get("success") is False:
            raise CheckSlipError(res_json.get("message", f"HTTP {resp.status_code}"), res_json.get("data"))
        return res_json

    def verify_by_mini_qr(self, merchant_code: str, order_id: str, mini_qr: str, amount: float, order_date: Optional[str] = None) -> Dict[str, Any]:
        """Verify payment slip via /api/verifyByMiniQR without image."""
        url = f"{self.base_url}/api/verifyByMiniQR"
        date_str = order_date or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        payload = {
            "merchantCode": merchant_code,
            "orderId": order_id,
            "miniQR": mini_qr,
            "amount": amount,
            "orderDate": date_str
        }
        resp = requests.post(url, headers={**self._headers(), "Content-Type": "application/json"}, json=payload, timeout=20)
        res_json = resp.json()
        if not resp.ok or res_json.get("success") is False:
            raise CheckSlipError(res_json.get("message", f"HTTP {resp.status_code}"), res_json.get("data"))
        return res_json


def extract_qr_from_image_bytes(image_bytes: bytes) -> Optional[str]:
    """Extract QR Code / MiniQR text from slip image bytes using zxing-cpp and OpenCV."""
    try:
        # 1. Primary: zxing-cpp (Industrial-grade barcode & QR decoder)
        if zxingcpp:
            try:
                pil_img = Image.open(io.BytesIO(image_bytes))
                barcodes = zxingcpp.read_barcodes(pil_img)
                if barcodes and barcodes[0].text:
                    return barcodes[0].text.strip()
            except Exception as ze:
                print(f"[zxing-cpp notice] {ze}")

        # 2. Secondary: OpenCV detector with multiple preprocessing filters
        nparr = np.frombuffer(image_bytes, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None:
            return None

        detector = cv2.QRCodeDetector()
        data, bbox, _ = detector.detectAndDecode(img)
        if data and len(data.strip()) > 0:
            return data.strip()

        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        data, bbox, _ = detector.detectAndDecode(gray)
        if data and len(data.strip()) > 0:
            return data.strip()

        _, thresh = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        data, bbox, _ = detector.detectAndDecode(thresh)
        if data and len(data.strip()) > 0:
            return data.strip()

    except Exception as e:
        print(f"[QR Extraction Error] {e}")
    return None


def parse_thai_slip_qr(qr_text: str) -> Dict[str, Any]:
    """Parse Thai Bank MiniQR or PromptPay QR into transaction metadata using EMV TLV."""
    res = {"raw": qr_text, "type": "unknown", "transRef": None, "amount": None, "bank_code": None}
    if not qr_text:
        return res

    def parse_emv_tlv(raw: str):
        idx, tags = 0, {}
        while idx < len(raw):
            if idx + 4 > len(raw):
                break
            tag = raw[idx:idx+2]
            length_str = raw[idx+2:idx+4]
            if not length_str.isdigit():
                break
            length = int(length_str)
            tags[tag] = raw[idx+4:idx+4+length]
            idx += 4 + length
        return tags

    # 1. Thai MiniQR standard (0038... / 0046... with AID 000001)
    if qr_text.startswith("00") and "000001" in qr_text:
        res["type"] = "mini_qr"
        root = parse_emv_tlv(qr_text)
        if "00" in root:
            sub = parse_emv_tlv(root["00"])
            res["bank_code"] = sub.get("01")
            res["transRef"] = sub.get("02")

        if not res["transRef"]:
            m = re.search(r"([A-Za-z0-9]{15,35})", qr_text)
            res["transRef"] = m.group(1) if m else qr_text[:32]
        return res

    # 2. EMVCo standard (000201...)
    if qr_text.startswith("000201"):
        res["type"] = "emvco_qr"
        amt_match = re.search(r"540[4-8](\d+\.\d{2})", qr_text)
        if amt_match:
            try:
                res["amount"] = float(amt_match.group(1))
            except ValueError:
                pass
        ref_match = re.search(r"62\d{2}.*?07\d{2}([A-Za-z0-9_-]+)", qr_text)
        if ref_match:
            res["transRef"] = ref_match.group(1)
        else:
            res["transRef"] = qr_text[-24:]
        return res

    # Generic fallback
    res["transRef"] = re.sub(r"[^A-Za-z0-9]", "", qr_text)[:32]
    return res


def extract_slip_text_and_amount(image_bytes: bytes) -> Tuple[Optional[float], bool, str]:
    """Extract transfer amount and verify merchant recipient via RapidOCR."""
    if not _ocr_engine:
        return None, False, ""
    try:
        nparr = np.frombuffer(image_bytes, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None:
            return None, False, ""

        result, _ = _ocr_engine(img)
        if not result:
            return None, False, ""

        full_text = " ".join([line[1] for line in result])

        # Verify recipient account (Kasikorn 216-1-64277-3 / PromptPay 004999221885055 / ด.ช. วิษณุ ยอดวิโรจน์)
        valid_receiver = _is_valid_store_receiver(full_text)

        # Extract amount from slip text
        amt = None
        amt_match = re.search(r"(\d+(?:,\d{3})*\.\d{2})\s*(?:บาท|THB|uin|un)?", full_text)
        if amt_match:
            try:
                amt = float(amt_match.group(1).replace(",", ""))
            except ValueError:
                pass

        return amt, valid_receiver, full_text
    except Exception as e:
        print(f"[OCR Extract Error] {e}")
        return None, False, ""


def verify_checkslip_or_smart_qr(
    image_bytes: bytes,
    filename: str,
    content_type: str,
    user_id: int,
    expected_amount: Optional[float] = None
) -> Tuple[Optional[Dict[str, Any]], str]:
    """
    Unified Verification Service:
    0. Primary: MxrSlip API (if MXRSLIP_API_KEY configured), cross-checked against local MiniQR ref when present.
    1. Secondary: CheckSlip API SDK (if CHECKSLIP_API_TOKEN configured).
    2. Fallback: Local ZXing-CPP + RapidOCR Computer Vision Engine.
    """
    if len(image_bytes) > 12 * 1024 * 1024:
        return None, "ไฟล์สลิปต้องมีขนาดไม่เกิน 12 MB ครับ"

    qr_text = extract_qr_from_image_bytes(image_bytes)
    parsed_qr = parse_thai_slip_qr(qr_text) if qr_text else {}
    local_trans_ref = parsed_qr.get("transRef") if parsed_qr.get("type") == "mini_qr" else None

    # -------------------------------------------------------------------------
    # Option 0: MxrSlip API (Primary verifier)
    # -------------------------------------------------------------------------
    mxr_res, mxr_status, mxr_definitive = verify_via_mxrslip(
        image_bytes, content_type=content_type, local_trans_ref=local_trans_ref
    )
    if mxr_res is not None:
        return mxr_res, "ok"
    if mxr_definitive:
        return None, mxr_status

    order_id = f"PAYOMBOYZ_{user_id}_{int(time.time())}"
    token = os.getenv("CHECKSLIP_API_TOKEN") or os.getenv("CHECKSLIP_KEY", "")

    # -------------------------------------------------------------------------
    # Option A: CheckSlip API SDK (If configured with token)
    # -------------------------------------------------------------------------
    if token:
        try:
            client = CheckSlipClient(api_token=token)
            amount_to_check = expected_amount if expected_amount else 100.0
            resp = client.quick_verify(
                merchant_code=CHECKSLIP_MERCHANT_CODE,
                order_id=order_id,
                amount=amount_to_check,
                image_bytes=image_bytes,
                filename=filename
            )
            data = resp.get("data") or {}
            status_val = str(data.get("status") or "").lower()
            if status_val in ("success", "approved", "ok") or resp.get("success"):
                amt = float(data.get("amount") or amount_to_check)
                ref = data.get("transRef") or data.get("orderId") or order_id
                return {"amount": amt, "payment_ref": ref, "provider": "checkslip_api"}, "ok"
            else:
                return None, f"CheckSlip ตรวจสอบไม่ผ่าน: {resp.get('message', 'สลิปไม่ถูกต้อง')}"
        except CheckSlipError as cse:
            print(f"[CheckSlip API Notice] {cse.message}")
        except Exception as e:
            print(f"[CheckSlip Network Warning] {e}")

    # -------------------------------------------------------------------------
    # Option B: Local ZXing-CPP + RapidOCR Computer Vision Engine
    # -------------------------------------------------------------------------
    if not qr_text:
        return None, "ไม่พบ QR Code ในภาพสลิป หรือรูปภาพสลิปไม่ชัดเจน กรุณาถ่ายหรือแคปหน้าจอที่มี QR Code ชัดเจนครับ"

    parsed = parsed_qr
    trans_ref = parsed.get("transRef")
    if parsed.get("type") != "mini_qr" or not parsed.get("bank_code") or not trans_ref or len(trans_ref) < 8:
        return None, "QR Code ในภาพไม่ใช่สลิปโอนเงินธนาคารที่ถูกต้อง กรุณาใช้สลิปโอนเงินจริงครับ"

    # Run OCR to get actual slip amount & verify recipient
    ocr_amt, is_valid_rec, ocr_text = extract_slip_text_and_amount(image_bytes)

    # Check recipient: Require OCR text confirming store account
    if not ocr_text or not is_valid_rec:
        return None, "❌ บัญชีผู้รับในสลิปไม่ตรงกับบัญชีของทางร้าน (กสิกรไทย 216-1-64277-3 ด.ช. วิษณุ ยอดวิโรจน์) หรืออ่านข้อมูลผู้รับไม่ชัดเจนครับ"

    # Determine credited amount strictly from verified OCR / QR data
    final_amount = ocr_amt or parsed.get("amount")
    if not final_amount or float(final_amount) <= 0:
        return None, "ไม่สามารถอ่านยอดเงินจากภาพสลิปได้ชัดเจน กรุณาแคปสลิปให้ชัดหรือแจ้งแอดมินพร้อมสลิปครับ"

    return {
        "amount": float(final_amount),
        "payment_ref": f"QR_{trans_ref}",
        "bank_code": parsed.get("bank_code"),
        "trans_ref": trans_ref,
        "mini_qr": qr_text,
        "provider": "smart_vision_engine"
    }, "ok"
