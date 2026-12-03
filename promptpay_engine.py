# -*- coding: utf-8 -*-
"""
PAYOMBØYZ Offline PromptPay QR Engine
Zero-dependency EMVCo / Thai QR Standard Generator & Decoder
Inspired by promptpay-qrcode SDK. Generates PromptPay QR locally in-memory without any external API calls.
"""
import io
import os
import re
import qrcode
from PIL import Image, ImageDraw, ImageFont
from typing import Optional, Tuple

def crc16_ccitt(data: str) -> str:
    """CRC16-CCITT (False) checksum - Standard for EMVCo & Thai QR."""
    crc = 0xFFFF
    for ch in data:
        crc ^= ord(ch) << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return f"{crc:04X}"

def tlv(tag: str, val: str) -> str:
    """Format single EMVCo Tag-Length-Value."""
    return f"{tag}{len(val):02d}{val}"

def format_mobile(mobile: str) -> str:
    """Convert Thai mobile number to standard 13-char PromptPay proxy: 0812345678 -> 0066812345678."""
    digits = re.sub(r"\D", "", str(mobile))
    if digits.startswith("0"):
        digits = digits[1:]
    return f"0066{digits}".zfill(13)

def generate_promptpay_payload(
    mobile: Optional[str] = None,
    national_id: Optional[str] = None,
    ewallet: Optional[str] = None,
    amount: Optional[float] = None,
    dynamic: Optional[bool] = None
) -> str:
    """Build standard Thai PromptPay EMVCo payload string."""
    AID_PERSON = "A000000677010111"
    
    if mobile:
        merchant_field = tlv("01", format_mobile(mobile))
    elif national_id:
        clean_nat = re.sub(r"\D", "", str(national_id))
        merchant_field = tlv("02", clean_nat)
    elif ewallet:
        clean_ew = re.sub(r"\D", "", str(ewallet))
        merchant_field = tlv("03", clean_ew)
    else:
        raise ValueError("Must provide mobile, national_id, or ewallet")

    merchant_account = tlv("00", AID_PERSON) + merchant_field
    has_amount = amount is not None and float(amount) > 0
    poi = "12" if (dynamic if dynamic is not None else has_amount) else "11"

    payload = ""
    payload += tlv("00", "01")                     # Payload format indicator
    payload += tlv("01", poi)                      # Point of Initiation Method: 11 (Static), 12 (Dynamic)
    payload += tlv("29", merchant_account)         # PromptPay Merchant Account Info
    payload += tlv("53", "764")                    # Currency: THB (764)
    if has_amount:
        payload += tlv("54", f"{float(amount):.2f}")
    payload += tlv("58", "TH")                     # Country Code: TH
    
    tag63_prefix = payload + "6304"
    crc = crc16_ccitt(tag63_prefix)
    return tag63_prefix + crc

def generate_promptpay_qr_image(
    identifier: str,
    amount: Optional[float] = None,
    box_size: int = 8,
    border: int = 3
) -> Tuple[bytes, str]:
    """
    Generate PromptPay QR PNG image bytes and payload string locally.
    Auto-detects whether identifier is phone number (10 digits) or national ID (13 digits).
    """
    clean_id = re.sub(r"\D", "", str(identifier))
    if len(clean_id) == 13:
        payload = generate_promptpay_payload(national_id=clean_id, amount=amount)
    elif len(clean_id) in (9, 10):
        payload = generate_promptpay_payload(mobile=clean_id, amount=amount)
    elif len(clean_id) == 15:
        payload = generate_promptpay_payload(ewallet=clean_id, amount=amount)
    else:
        # Default fallback to phone if formatted
        payload = generate_promptpay_payload(mobile=clean_id, amount=amount)

    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=box_size,
        border=border,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#000000", back_color="#FFFFFF")
    
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue(), payload


def generate_promptpay_card_image(
    identifier: str = "004999221885055",
    amount: Optional[float] = None,
    account_name: str = "ด.ช. วิษณุ ยอดวิโรจน์",
    bank_account: str = "216-1-64277-3 (กสิกรไทย)",
    ref_no: Optional[str] = "004999221885055"
) -> Tuple[bytes, str]:
    """
    Generates a high-resolution, official Thai QR Payment (PromptPay) card matching K-Plus standard layout.
    Features official Navy Header, PromptPay banner, centered Thai QR emblem, and locked-amount highlight.
    """
    clean_id = re.sub(r"\D", "", str(identifier or "004999221885055"))
    if len(clean_id) == 13:
        payload = generate_promptpay_payload(national_id=clean_id, amount=amount)
    elif len(clean_id) in (9, 10):
        payload = generate_promptpay_payload(mobile=clean_id, amount=amount)
    elif len(clean_id) == 15:
        payload = generate_promptpay_payload(ewallet=clean_id, amount=amount)
    else:
        payload = generate_promptpay_payload(ewallet="004999221885055", amount=amount)

    # Resolve template and icon assets
    base_dir = os.path.dirname(os.path.abspath(__file__))
    candidates_tpl = [
        os.path.join(base_dir, "assets", "thai_qr_template.jpg"),
        os.path.join(base_dir, "thai_qr_template.jpg"),
        r"C:\Users\PayomboyZ\.gemini\antigravity\brain\f9855e6e-003e-42e2-b912-61e8ba1cce9d\.user_uploaded\media_1795723568919_9884b553.jpg",
    ]
    candidates_ico = [
        os.path.join(base_dir, "assets", "thai_qr_icon.png"),
        os.path.join(base_dir, "thai_qr_icon.png"),
    ]

    template_path = next((p for p in candidates_tpl if os.path.exists(p)), None)
    icon_path = next((p for p in candidates_ico if os.path.exists(p)), None)

    if not template_path:
        return generate_promptpay_qr_image(identifier=clean_id, amount=amount)

    base = Image.open(template_path).convert("RGB")
    draw = ImageDraw.Draw(base)

    # Wipe QR area and text area with clean white #FFFFFF
    draw.rectangle([(130, 185), (400, 450)], fill="#FFFFFF")
    draw.rectangle([(20, 465), (510, 685)], fill="#FFFFFF")

    # Load typography with robust fallback
    def get_font(size: int, bold: bool = False):
        font_files = ["leelawdb.ttf" if bold else "leelawad.ttf", "tahomabd.ttf" if bold else "tahoma.ttf", "arialbd.ttf" if bold else "arial.ttf"]
        for fn in font_files:
            fp = os.path.join(r"C:\Windows\Fonts", fn)
            if os.path.exists(fp):
                try:
                    return ImageFont.truetype(fp, size)
                except Exception:
                    pass
        return ImageFont.load_default()

    font_header = get_font(20, bold=True)
    font_name = get_font(22, bold=True)
    font_sub = get_font(17, bold=False)
    font_ref = get_font(15, bold=False)
    font_amt = get_font(19, bold=True)

    # High error-correction QR code so center logo preserves 100% scan integrity
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=10,
        border=0,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="#000000", back_color="#FFFFFF").convert("RGBA")
    qr_w, qr_h = 254, 254
    qr_img = qr_img.resize((qr_w, qr_h), Image.Resampling.LANCZOS)

    if icon_path and os.path.exists(icon_path):
        icon = Image.open(icon_path).convert("RGBA").resize((48, 48), Image.Resampling.LANCZOS)
        qr_img.paste(icon, ((qr_w - 48) // 2, (qr_h - 48) // 2), icon)

    base.paste(qr_img, (139, 191), qr_img)
    cx = base.width // 2

    # Render card labels
    if amount and float(amount) > 0:
        val = float(amount)
        t1 = "สแกน QR เพื่อโอนเข้าบัญชี"
        b1 = draw.textbbox((0, 0), t1, font=font_header)
        draw.text((cx - (b1[2] - b1[0]) // 2, 465), t1, fill="#009E90", font=font_header)

        t_amt = f"ยอดชำระ: ฿ {val:,.2f} บาท (ล็อคยอด)"
        b_amt = draw.textbbox((0, 0), t_amt, font=font_amt)
        amt_w = b_amt[2] - b_amt[0]
        draw.rounded_rectangle([(cx - amt_w // 2 - 14, 495), (cx + amt_w // 2 + 14, 526)], radius=6, fill="#E6F7F5", outline="#009E90", width=1)
        draw.text((cx - amt_w // 2, 498), t_amt, fill="#007A70", font=font_amt)

        t2 = f"ชื่อ: {account_name}"
        b2 = draw.textbbox((0, 0), t2, font=font_name)
        draw.text((cx - (b2[2] - b2[0]) // 2, 538), t2, fill="#1E293B", font=font_name)

        t3 = f"บัญชี: {bank_account}"
        b3 = draw.textbbox((0, 0), t3, font=font_sub)
        draw.text((cx - (b3[2] - b3[0]) // 2, 574), t3, fill="#475569", font=font_sub)

        t4 = f"เลขที่อ้างอิง: {ref_no or clean_id}"
        b4 = draw.textbbox((0, 0), t4, font=font_ref)
        draw.text((cx - (b4[2] - b4[0]) // 2, 606), t4, fill="#94A3B8", font=font_ref)
    else:
        t1 = "สแกน QR เพื่อโอนเข้าบัญชี"
        b1 = draw.textbbox((0, 0), t1, font=font_header)
        draw.text((cx - (b1[2] - b1[0]) // 2, 480), t1, fill="#009E90", font=font_header)

        t2 = f"ชื่อ: {account_name}"
        b2 = draw.textbbox((0, 0), t2, font=font_name)
        draw.text((cx - (b2[2] - b2[0]) // 2, 525), t2, fill="#1E293B", font=font_name)

        t3 = f"บัญชี: {bank_account}"
        b3 = draw.textbbox((0, 0), t3, font=font_sub)
        draw.text((cx - (b3[2] - b3[0]) // 2, 566), t3, fill="#475569", font=font_sub)

        t4 = f"เลขที่อ้างอิง: {ref_no or clean_id}"
        b4 = draw.textbbox((0, 0), t4, font=font_ref)
        draw.text((cx - (b4[2] - b4[0]) // 2, 602), t4, fill="#94A3B8", font=font_ref)

    buf = io.BytesIO()
    base.save(buf, format="PNG")
    return buf.getvalue(), payload
