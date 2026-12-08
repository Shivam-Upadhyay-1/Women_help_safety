import os
import smtplib
from dotenv import load_dotenv

load_dotenv()
from email.mime.text import MIMEText

# 🔐 YOUR DETAILS
SENDER = os.getenv("ALERT_SENDER_EMAIL")
APP_PASSWORD = os.getenv("ALERT_APP_PASSWORD")
RECEIVER = os.getenv("ALERT_RECEIVER_EMAILS", "").split(",")[0]

msg = MIMEText("🚑 Ambulance detected! Traffic is blocked.")
msg['Subject'] = "Ambulance Alert"
msg['From'] = SENDER
msg['To'] = RECEIVER

try:
    server = smtplib.SMTP("smtp.gmail.com", 587)
    server.starttls()
    server.login(SENDER, APP_PASSWORD)
    server.send_message(msg)
    server.quit()
    print("✅ Email sent successfully!")
except Exception as e:
    print("❌ Error:", e)
