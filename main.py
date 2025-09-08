import requests
import time

# ==============================
# Replace these with your details
BOT_TOKEN = "7656065588:AAEEENt3Xm5bCwyhZSdTkRry-9kyROGxb10"  # Get from BotFather
CHAT_ID = "1400356418"               # Your Telegram chat ID
# ==============================

def send_alert(message):
    """Send a message to your Telegram"""
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {"chat_id": CHAT_ID, "text": message}
    try:
        requests.post(url, data=payload)
    except Exception as e:
        print("Error sending message:", e)

def check_market():
    """
    Placeholder function for market logic.
    Right now it sends a dummy alert every interval.
    We'll replace this with live NSE option chain analysis later.
    """
    # Example dummy alert:
    return "🚨 Alert: NIFTY 22500 CE Buy @ 120 | SL: 100 | Target: 150"

# ==============================
# Main loop
# ==============================
if __name__ == "__main__":
    print("Telegram alert bot started...")
    while True:
        alert_message = check_market()
        if alert_message:
            send_alert(alert_message)
            print("Alert sent:", alert_message)
        time.sleep(300)  # wait 5 minutes before next check