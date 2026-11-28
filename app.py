import os
import psycopg2
from psycopg2.extras import RealDictCursor
import smtplib
from email.mime.text import MIMEText
from datetime import date, timedelta, datetime
import time
import random

DATABASE_URL = os.environ["DATABASE_URL"]
SMTP_SERVER = os.environ.get("SMTP_SERVER", "smtp.163.com")
SMTP_PORT = int(os.environ.get("SMTP_PORT", 25))
SENDER_EMAIL = os.environ["SENDER_EMAIL"]
SENDER_PASSWORD = os.environ["SENDER_PASSWORD"]

def get_conn():
    return psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)

def get_reminders():
    conn = get_conn()
    cur = conn.cursor()
    today = date.today()
    cur.execute("SELECT id, email, reminder_days_before FROM users WHERE email != ''")
    users = {r["id"]: (r["email"], r["reminder_days_before"]) for r in cur.fetchall()}

    reminders = []
    for uid, (email, raw_val) in users.items():
        # 解析天数：大于等于 10 代表既提前 N 天，也当天提醒
        if raw_val >= 10:
            days_list = [raw_val - 10, 0]
        else:
            days_list = [raw_val]
        days_list = list(set(days_list)) # 去重
        
        for days in days_list:
            check = today + timedelta(days=days)
            
            # 播种/开花
            cur.execute("SELECT m.name, b.sowing_date, b.target_flower_date FROM batches b JOIN mutants m ON b.mutant_id = m.id WHERE b.user_id = %s", (uid,))
            for r in cur.fetchall():
                if r["sowing_date"] == check.isoformat():
                    reminders.append({"email": email, "type": "播种", "text": f"突变体 {r['name']} 最晚播种日是 {r['sowing_date']}，目标花期 {r['target_flower_date']}"})
                if r["target_flower_date"] == check.isoformat():
                    reminders.append({"email": email, "type": "开花/杂交", "text": f"突变体 {r['name']} 目标开花日是 {r['target_flower_date']}，请准备杂交"})

            # 任务
            cur.execute("SELECT t.task_type, t.title, t.start_date, t.is_recurring, t.interval_days, t.end_date, m.name FROM tasks t LEFT JOIN mutants m ON t.mutant_id = m.id WHERE t.user_id = %s", (uid,))
            for r in cur.fetchall():
                detail = r["title"] or r["name"] or ""
                if r["is_recurring"]:
                    start, end, interval = r["start_date"], r["end_date"], r["interval_days"]
                    if check >= start and (end is None or check <= end):
                        if (check - start).days % interval == 0:
                            reminders.append({"email": email, "type": r["task_type"], "text": f"{r['task_type']}：{detail}（今天该做了，每{interval}天循环）"})
                else:
                    if r["start_date"] == check:
                        reminders.append({"email": email, "type": r["task_type"], "text": f"{r['task_type']}：{detail}（今天该做了）"})
    conn.close()
    return reminders

def send_email(to_email, subject, body):
    msg = MIMEText(body, "plain", "utf-8")
    msg["From"] = SENDER_EMAIL; msg["To"] = to_email; msg["Subject"] = subject
    try:
        s = smtplib.SMTP(SMTP_SERVER, SMTP_PORT)
        s.starttls(); s.login(SENDER_EMAIL, SENDER_PASSWORD)
        s.sendmail(SENDER_EMAIL, [to_email], msg.as_string()); s.quit()
        return True
    except Exception as e:
        print(f"发送失败 {to_email}: {e}"); return False

def main():
    print(f"[{datetime.now()}] 检查提醒...")
    reminders = get_reminders()
    if not reminders:
        print("今天没有需要提醒的计划"); return
    grouped = {}
    for r in reminders:
        grouped.setdefault(r["email"], []).append(r)
        
    for email, items in grouped.items():
        lines = ["您好，以下任务即将到期：\n"]
        for it in items:
            lines.append(f"• 【{it['type']}】{it['text']}")
        lines.append("\n—— 拟南芥杂交计划器")
        
        if send_email(email, "🌱 拟南芥任务提醒", "\n".join(lines)):
            print(f"✅ 已发送 {email}")
        else:
            print(f"❌ 失败 {email}")
            
        # 防封号休息逻辑
        sleep_sec = random.randint(3, 8)
        print(f"⏳ 防封号机制启动，休息 {sleep_sec} 秒...")
        time.sleep(sleep_sec)

if __name__ == "__main__":
    main()
