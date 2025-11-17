InstantEbook_bot - single-file package (Ready for Render)

Files in this ZIP:
- bot.py : main webhook-ready bot (rename to bot.py)
- requirements.txt : python dependencies

Quick steps to deploy on Render WITHOUT GitHub:
1. Download and unzip this package.
2. Create a new Web Service on Render and choose "Deploy from an uploaded tar/zip".
3. Upload this zip file.
4. Set the following Environment variables in Render dashboard for the service:
   - TELEGRAM_TOKEN = your Telegram bot token
   - OPENAI_API_KEY = your OpenAI API key (sk-...)
   - NOWPAYMENTS_API_KEY = your NowPayments secret key (sk_ or ZJW...)
   - WEBHOOK_BASE_URL = https://<your-render-service>.onrender.com
   - EBOOK_PRICE_USD = 5.00
   - EBOOK_MIN_PAGES = 15
5. Set Build Command: pip install -r requirements.txt
   Set Start Command: gunicorn bot:app --bind 0.0.0.0:$PORT
6. Deploy. After first deploy, copy the generated service URL and set WEBHOOK_BASE_URL accordingly,
   then update NowPayments IPN callback URL to https://<your-service>/nowpayments_ipn
7. Configure Telegram webhook (run locally or use any terminal):
   curl -F "url=https://<your-service>/telegram_webhook" https://api.telegram.org/bot<TELEGRAM_TOKEN>/setWebhook
8. Test: Send /ebook <subject> to your bot in Telegram, follow payment link, confirm payment and receive PDF.

Security notes:
- Never share your API keys publicly.
- Use small payments for testing (e.g. 1.00 USD).
- Monitor Render logs for errors.

If you want, I can also produce a step-by-step screenshot guide for Render's UI.
