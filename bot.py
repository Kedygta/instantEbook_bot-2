
"""
InstantEbook_bot - single-file webhook-ready bot for Render

IMPORTANT:
- This file is a template. **Do not** hard-code your API keys here.
- The script expects environment variables to be set:
    TELEGRAM_TOKEN, OPENAI_API_KEY, NOWPAYMENTS_API_KEY, WEBHOOK_BASE_URL, EBOOK_PRICE_USD (optional), EBOOK_MIN_PAGES (optional)
- Deploy on Render as a Web Service (Python). Use start command:
    gunicorn bot:app --bind 0.0.0.0:$PORT
- This script uses Flask to expose webhook endpoints:
    POST /telegram_webhook  (Telegram updates)
    POST /nowpayments_ipn   (NowPayments IPN)
- Before deploying: set environment variables in Render Dashboard > Environment.
"""

import os
import uuid
import threading
from io import BytesIO
from datetime import datetime

import requests
from flask import Flask, request, jsonify
from sqlalchemy import create_engine, Column, String, Integer, DateTime, Text
from sqlalchemy.orm import sessionmaker, declarative_base

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader
from PIL import Image

import openai
from telegram import Bot, InputFile

# -------------------------
# Config (from environment)
# -------------------------
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
NOWPAYMENTS_API_KEY = os.getenv("NOWPAYMENTS_API_KEY")
WEBHOOK_BASE_URL = os.getenv("WEBHOOK_BASE_URL")  # e.g. https://yourservice.onrender.com
PRICE_USD = float(os.getenv("EBOOK_PRICE_USD", "5.00"))
MIN_PAGES = int(os.getenv("EBOOK_MIN_PAGES", "15"))

if not TELEGRAM_TOKEN or not OPENAI_API_KEY or not NOWPAYMENTS_API_KEY or not WEBHOOK_BASE_URL:
    raise SystemExit("Missing required environment variables. Set TELEGRAM_TOKEN, OPENAI_API_KEY, NOWPAYMENTS_API_KEY and WEBHOOK_BASE_URL.")

openai.api_key = OPENAI_API_KEY

# -------------------------
# Database (SQLite)
# -------------------------
DB_PATH = os.getenv("BOT_DB_PATH", "sqlite:///orders.db")
engine = create_engine(DB_PATH, connect_args={"check_same_thread": False})
Session = sessionmaker(bind=engine)
Base = declarative_base()

class Order(Base):
    __tablename__ = "orders"
    id = Column(Integer, primary_key=True)
    order_id = Column(String, unique=True, index=True)
    nowpayments_payment_id = Column(String, nullable=True)
    chat_id = Column(String)
    username = Column(String, nullable=True)
    subject = Column(Text)
    status = Column(String, default="pending")
    created_at = Column(DateTime, default=datetime.utcnow)

Base.metadata.create_all(engine)

# -------------------------
# Telegram bot & Flask app
# -------------------------
bot = Bot(TELEGRAM_TOKEN)
app = Flask(__name__)

# Utilities
def generate_order_id():
    return "order_" + uuid.uuid4().hex[:16]

def create_nowpayments_payment(subject, order_id, price_usd=PRICE_USD):
    url = "https://api.nowpayments.io/v1/invoice"
    headers = {"x-api-key": NOWPAYMENTS_API_KEY, "Content-Type": "application/json"}
    payload = {
        "price_amount": price_usd,
        "price_currency": "usd",
        "pay_currency": "usdt",
        "order_id": order_id,
        "order_description": f"Ebook: {subject}",
        "ipn_callback_url": f"{WEBHOOK_BASE_URL}/nowpayments_ipn"
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=30)
    resp.raise_for_status()
    return resp.json()

def verify_nowpayments_payment(payment_id):
    url = f"https://api.nowpayments.io/v1/invoice/{payment_id}"
    headers = {"x-api-key": NOWPAYMENTS_API_KEY}
    resp = requests.get(url, headers=headers, timeout=30)
    resp.raise_for_status()
    return resp.json()

def generate_ebook_text(subject, min_pages=MIN_PAGES, language_hint=None):
    target_words = max(300 * min_pages, 4500)
    prompt = (
        f"Écris un ebook d'environ {min_pages} pages (~{target_words} mots) sur : {subject}.\n"
        "Structure: Titre, Table des matières, Introduction, chapitres détaillés, Conclusion, Ressources pratiques.\n"
        "Ton: motivant, pratique et clair. Détecte et écris dans la langue de l'utilisateur si possible."
    )
    completion = openai.ChatCompletion.create(
        model="gpt-4o-mini",
        messages=[{"role":"system","content":"Tu es un assistant qui rédige des ebooks professionnels."},
                  {"role":"user","content":prompt}],
        max_tokens=3000,
        temperature=0.7,
    )
    return completion.choices[0].message.content.strip()

def generate_cover_image(subject, size="1024x1024"):
    prompt = f"Couverture d'ebook professionnelle et attrayante pour : {subject}. Style moderne, lisible."
    img_resp = openai.Image.create(prompt=prompt, n=1, size=size)
    # Extract URL or b64
    try:
        image_url = img_resp['data'][0]['url']
        r = requests.get(image_url, timeout=30)
        r.raise_for_status()
        return r.content
    except Exception:
        try:
            b64 = img_resp['data'][0]['b64_json']
            import base64
            return base64.b64decode(b64)
        except Exception as e:
            raise

def assemble_pdf(title, author, text_content, cover_bytes):
    buffer = BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4

    # Cover
    if cover_bytes:
        try:
            img = Image.open(BytesIO(cover_bytes))
            img_w, img_h = img.size
            ratio = min(width / img_w, height / img_h)
            new_w, new_h = int(img_w * ratio), int(img_h * ratio)
            img = img.resize((new_w, new_h))
            img_reader = ImageReader(img)
            c.drawImage(img_reader, (width - new_w) / 2, (height - new_h) / 2, width=new_w, height=new_h)
            c.showPage()
        except Exception as e:
            print("Cover insertion error:", e)

    # Simple text rendering
    lines = []
    for para in text_content.split("\n\n"):
        for line in para.split("\n"):
            if not line.strip():
                lines.append("")
            else:
                max_chars = 95
                words = line.split()
                cur = ""
                for w in words:
                    if len(cur) + len(w) + 1 <= max_chars:
                        cur = (cur + " " + w).strip()
                    else:
                        lines.append(cur)
                        cur = w
                if cur:
                    lines.append(cur)
        lines.append("")

    y_start = height - 2 * 28
    line_height = 12
    x_left = 72
    y = y_start
    c.setFont("Helvetica", 11)
    for ln in lines:
        if y < 72 + line_height:
            c.showPage()
            y = y_start
            c.setFont("Helvetica", 11)
        c.drawString(x_left, y, ln)
        y -= line_height
    c.save()
    buffer.seek(0)
    return buffer

def process_order_and_send(order_db_id):
    session = Session()
    order = session.query(Order).filter_by(id=order_db_id).first()
    if not order:
        session.close()
        return
    chat_id = order.chat_id
    subject = order.subject
    try:
        text = generate_ebook_text(subject, min_pages=MIN_PAGES)
        try:
            cover_bytes = generate_cover_image(subject)
        except Exception:
            cover_bytes = None
        pdf_buf = assemble_pdf(subject, "InstantEbook_bot", text, cover_bytes)
        pdf_buf.seek(0)
        filename = f"Ebook_{order.order_id}.pdf"
        bot.send_document(chat_id=int(chat_id), document=InputFile(pdf_buf, filename=filename),
                          caption=f"✅ Paiement reçu — Voici votre ebook : {subject}")
        order.status = "delivered"
        session.commit()
    except Exception as e:
        print("Error generating/sending ebook:", e)
        order.status = "failed"
        session.commit()
    finally:
        session.close()

# Flask endpoints
@app.route("/telegram_webhook", methods=["POST"])
def telegram_webhook():
    data = request.get_json(force=True)
    # Telegram update handling minimal: look for message with /ebook
    try:
        message = data.get("message") or data.get("edited_message")
        if not message:
            return jsonify({"ok": True})
        text = message.get("text", "")
        chat = message.get("chat", {})
        chat_id = chat.get("id")
        username = message.get("from", {}).get("username")
        if text and text.startswith("/start"):
            bot.send_message(chat_id=chat_id, text="👋 Bonjour ! Envoie /ebook <sujet> pour commander.")
            return jsonify({"ok": True})
        if text and text.startswith("/ebook"):
            parts = text.split(maxsplit=1)
            if len(parts) < 2:
                bot.send_message(chat_id=chat_id, text="❗ Usage : /ebook <sujet>")
                return jsonify({"ok": True})
            subject = parts[1].strip()
            order_id = generate_order_id()
            session = Session()
            order = Order(order_id=order_id, chat_id=str(chat_id), username=username, subject=subject, status="pending")
            session.add(order)
            session.commit()
            try:
                np_resp = create_nowpayments_payment(subject, order_id, price_usd=PRICE_USD)
                payment_url = np_resp.get("invoice_url") or np_resp.get("payment_url") or np_resp.get("data", {}).get("url")
                np_id = np_resp.get("id") or np_resp.get("invoice_id") or np_resp.get("data", {}).get("id")
                if np_id:
                    order.nowpayments_payment_id = str(np_id)
                    session.commit()
            except Exception as e:
                session.close()
                bot.send_message(chat_id=chat_id, text=f"❌ Erreur création paiement : {e}")
                return jsonify({"ok": True})
            session.close()
            bot.send_message(chat_id=chat_id,
                             text=(f"✅ Commande reçue pour: *{subject}*\n\n"
                                   f"💵 Prix: {PRICE_USD} USD (tu paies en USDT ou carte)\n"
                                   f"🔗 Pour payer: {payment_url}\n\n"
                                   "Après paiement confirmé, je générerai et t'enverrai l'ebook automatiquement."),
                             parse_mode="Markdown")
            return jsonify({"ok": True})
    except Exception as exc:
        print("Telegram webhook error:", exc)
    return jsonify({"ok": True})

@app.route("/nowpayments_ipn", methods=["POST"])
def nowpayments_ipn():
    try:
        payload = request.get_json(force=True)
    except Exception:
        return jsonify({"status":"error","msg":"invalid json"}), 400
    invoice_id = payload.get("invoice_id") or payload.get("id") or payload.get("payment_id")
    order_id = payload.get("order_id") or payload.get("order")
    payment_status = payload.get("payment_status") or payload.get("status") or payload.get("pay_status")
    session = Session()
    order = None
    if order_id:
        order = session.query(Order).filter_by(order_id=order_id).first()
    else:
        if invoice_id:
            order = session.query(Order).filter_by(nowpayments_payment_id=str(invoice_id)).first()
    if not order:
        session.close()
        return jsonify({"status":"ok","msg":"no order found"}), 200
    # Defensive verify
    status = payment_status
    if invoice_id:
        try:
            verify = verify_nowpayments_payment(invoice_id)
            status = verify.get("payment_status") or verify.get("status") or status
        except Exception as e:
            print("Verify error:", e)
    if status and str(status).lower() in ["confirmed","finished","paid","success","complete"]:
        order.status = "paid"
        session.commit()
        threading.Thread(target=process_order_and_send, args=(order.id,)).start()
        session.close()
        return jsonify({"status":"ok","msg":"processing started"}), 200
    else:
        order.status = str(status)
        session.commit()
        session.close()
        return jsonify({"status":"ok","msg":"not paid"}), 200

if __name__ == "__main__":
    # For local testing only (Render will use gunicorn)
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")))
