import streamlit as st
import hashlib
import os
from datetime import date, timedelta
import psycopg2
from psycopg2.extras import RealDictCursor
import pandas as pd

# 从云端 secrets 读取数据库连接
DB_URL = st.secrets["DATABASE_URL"]

TASK_TYPES = ["喷Dex", "浇水", "除蚜虫", "拍照", "其他"]
COLOR_MAP = {
    "播种": "#c8e6c9",
    "开花/杂交": "#f8bbd0",
    "喷Dex": "#bbdefb",
    "浇水": "#b3e5fc",
    "除蚜虫": "#ffe0b2",
    "拍照": "#fff9c4",
    "其他": "#e0e0e0",
}

def get_conn():
    return psycopg2.connect(DB_URL, cursor_factory=RealDictCursor)

def hash_password(password, salt=None):
    if salt is None:
        salt = os.urandom(16).hex()
    h = hashlib.sha256((password + salt).encode()).hexdigest()
    return h, salt

def register_user(username, password, email):
    conn = get_conn()
    cur = conn.cursor()
    h, salt = hash_password(password)
    try:
        cur.execute("INSERT INTO users (username, password_hash, salt, email) VALUES (%s, %s, %s, %s)",
                    (username, h, salt, email))
        conn.commit()
        return True
    except psycopg2.errors.UniqueViolation:
        return False
    finally:
        conn.close()

def authenticate(username, password):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT id, password_hash, salt FROM users WHERE username = %s", (username,))
    row = cur.fetchone()
    conn.close()
    if row:
        h, _ = hash_password(password, row["salt"])
        if h == row["password_hash"]:
            return row["id"]
    return None

def get_user_info(user_id):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT email, reminder_days_before FROM users WHERE id = %s", (user_id,))
    row = cur.fetchone()
    conn.close()
    return (row["email"], row["reminder_days_before"]) if row else ("", 3)

def update_user_info(user_id, email, days):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("UPDATE users SET email = %s, reminder_days_before = %s WHERE id = %s", (email, days, user_id))
    conn.commit()
    conn.close()

def add_mutant(user_id, name, days):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("INSERT INTO mutants (user_id, name, weeks_to_flower) VALUES (%s, %s, %s)", (user_id, name, days))
    conn.commit()
    conn.close()

def get_mutants(user_id):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT id, name, weeks_to_flower FROM mutants WHERE user_id = %s", (user_id,))
    rows = cur.fetchall()
    conn.close()
    return [(r["id"], r["name"], r["weeks_to_flower"]) for r in rows]

def delete_mutant(mutant_id, user_id):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("DELETE FROM mutants WHERE id = %s AND user_id = %s", (mutant_id, user_id))
    cur.execute("DELETE FROM batches WHERE mutant_id = %s AND user_id = %s", (mutant_id, user_id))
    cur.execute("DELETE FROM tasks WHERE mutant_id = %s AND user_id = %s", (mutant_id, user_id))
    conn.commit()
    conn.close()

def add_batch(user_id, mutant_id, target_date):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT weeks_to_flower FROM mutants WHERE id = %s AND user_id = %s", (mutant_id, user_id))
    row = cur.fetchone()
    if not row:
        conn.close()
        return False
    days = row["weeks_to_flower"]
    sowing = target_date - timedelta(days=days) 
    cur.execute("INSERT INTO batches (user_id, mutant_id, target_flower_date, sowing_date) VALUES (%s, %s, %s, %s)",
                (user_id, mutant_id, target_date.isoformat(), sowing.isoformat()))
    conn.commit()
    conn.close()
    return True

def get_batches(user_id):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
        SELECT b.id, m.name, m.weeks_to_flower, b.target_flower_date, b.sowing_date, b.created_at
        FROM batches b JOIN mutants m ON b.mutant_id = m.id
        WHERE b.user_id = %s ORDER BY b.target_flower_date
    """, (user_id,))
    rows = cur.fetchall()
    conn.close()
    return [(r["id"], r["name"], r["weeks_to_flower"], r["target_flower_date"], r["sowing_date"], r["created_at"]) for r in rows]

def delete_batch(batch_id, user_id):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("DELETE FROM batches WHERE id = %s AND user_id = %s", (batch_id, user_id))
    conn.commit()
    conn.close()

def add_task(user_id, mutant_id, task_type, title, start_date, is_recurring, interval_days, end_date):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO tasks (user_id, mutant_id, task_type, title, start_date, is_recurring, interval_days, end_date)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
    """, (user_id, mutant_id, task_type, title, start_date, is_recurring, interval_days, end_date))
    conn.commit()
    conn.close()

def get_tasks(user_id):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
        SELECT t.id, t.task_type, t.title, t.start_date, t.is_recurring, t.interval_days, t.end_date, m.name
        FROM tasks t LEFT JOIN mutants m ON t.mutant_id = m.id
        WHERE t.user_id = %s ORDER BY t.start_date
    """, (user_id,))
    rows = cur.fetchall()
    conn.close()
    return rows

def delete_task(task_id, user_id):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("DELETE FROM tasks WHERE id = %s AND user_id = %s", (task_id, user_id))
    conn.commit()
    conn.close()

def get_all_plans(user_id):
    conn = get_conn()
    cur = conn.cursor()
    plans = []

    cur.execute("""
        SELECT m.name, b.sowing_date, b.target_flower_date
        FROM batches b JOIN mutants m ON b.mutant_id = m.id WHERE b.user_id = %s
    """, (user_id,))
    for r in cur.fetchall():
        plans.append({"日期": r["sowing_date"], "任务类型": "播种", "详情": f"{r['name']} → 目标花期 {r['target_flower_date']}", "_sort": r["sowing_date"]})
        plans.append({"日期": r["target_flower_date"], "任务类型": "开花/杂交", "详情": r["name"], "_sort": r["target_flower_date"]})

    cur.execute("""
        SELECT t.task_type, t.title, t.start_date, t.is_recurring, t.interval_days, t.end_date, m.name
        FROM tasks t LEFT JOIN mutants m ON t.mutant_id = m.id WHERE t.user_id = %s
    """, (user_id,))
    for r in cur.fetchall():
        task_type, title, start_date, is_rec, interval, end_date, mut_name = r["task_type"], r["title"], r["start_date"], r["is_recurring"], r["interval_days"], r["end_date"], r["name"]
        detail = title or mut_name or ""
        if is_rec:
            today = date.today()
            next_date = start_date
            if next_date < today:
                diff = (today - next_date).days
                steps = (diff + interval - 1) // interval
                next_date = next_date + timedelta(days=steps * interval)
            if end_date and next_date > end_date:
                display_date = f"循环：{start_date} 起每{interval}天（已结束）"
            else:
                display_date = f"循环：{start_date} 起每{interval}天，下次 {next_date}"
            plans.append({"日期": display_date, "任务类型": task_type, "详情": detail, "_sort": next_date.isoformat()})
        else:
            plans.append({"日期": start_date.isoformat(), "任务类型": task_type, "详情": detail, "_sort": start_date.isoformat()})

    conn.close()
    plans.sort(key=lambda x: x["_sort"])
    return plans

def login_page():
    st.title("🌱 植物播种计划器")
    choice = st.radio("选择操作", ["登录", "注册"], horizontal=True)
    username = st.text_input("用户名")
    password = st.text_input("密码", type="password")
    email = ""
    if choice == "注册":
        email = st.text_input("邮箱（用于提醒）")
    if st.button("确认"):
        if choice == "注册":
            if len(username) < 3 or len(password) < 4:
                st.error("用户名至少3位，密码至少4位")
            elif not email:
                st.error("请填写邮箱")
            else:
                if register_user(username, password, email):
                    st.success("注册成功，请登录")
                else:
                    st.error("用户名已存在")
        else:
            uid = authenticate(username, password)
            if uid:
                st.session_state["user_id"] = uid
                st.session_state["username"] = username
                st.rerun()
            else:
                st.error("用户名或密码错误")

def main_page():
    st.title(f"🌿 欢迎，{st.session_state['username']}")
    menu = st.sidebar.radio("功能导航", ["突变体库", "添加批次", "任务管理", "查看计划", "提醒设置"])

    if menu == "突变体库":
        st.subheader("我的突变体库")
        with st.form("add_mutant"):
            name = st.text_input("突变体名称")
            days = st.number_input("开花周期（天）", 1, 200, 28)
            if st.form_submit_button("添加到库"):
                if name:
                    add_mutant(st.session_state["user_id"], name, days)
                    st.success(f"已添加 {name}")
                    st.rerun()
        mutants = get_mutants(st.session_state["user_id"])
        if not mutants:
            st.info("暂无突变体")
        for m in mutants:
            c1, c2, c3 = st.columns([3, 2, 1])
            c1.write(m[1])
            c2.write(f"周期: {m[2]}天")
            if c3.button("删除", key=f"del_{m[0]}"):
                delete_mutant(m[0], st.session_state["user_id"]); st.rerun()

    elif menu == "添加批次":
        st.subheader("添加杂交批次")
        mutants = get_mutants(st.session_state["user_id"])
        if not mutants:
            st.warning("请先添加突变体"); return
        mutant_dict = {f"{m[1]} (周期{m[2]}天)": m[0] for m in mutants}
        sel = st.selectbox("选择突变体", list(mutant_dict.keys()))
        target = st.date_input("目标开花日期", min_value=date.today())
        if st.button("计算并保存批次"):
            mid = mutant_dict[sel]
            if add_batch(st.session_state["user_id"], mid, target):
                w = [m[2] for m in mutants if m[0] == mid][0]
                sow = target - timedelta(days=w)
                st.success(f"✅ {sel.split(' (')[0]} 需在 {sow} 前播种")

    elif menu == "任务管理":
        st.subheader("任务管理（喷Dex / 浇水 / 除蚜虫 / 拍照）")
        mutants = get_mutants(st.session_state["user_id"])
        mutant_options = {"（不关联突变体）": None}
        mutant_options.update({m[1]: m[0] for m in mutants})

        is_recurring = st.checkbox("设置为循环任务")

        with st.form("add_task"):
            task_type = st.selectbox("任务类型", TASK_TYPES)
            mutant_sel = st.selectbox("关联突变体（可选）", list(mutant_options.keys()))
            title = st.text_input("说明（可选，比如“第2盆”）")
            start = st.date_input("起始日期")
            interval = st.number_input("循环间隔（天）", 1, 60, 3, disabled=not is_recurring)
            end = st.date_input("循环结束日期（可选）", value=None, disabled=not is_recurring)
            if st.form_submit_button("添加任务"):
                add_task(st.session_state["user_id"], mutant_options[mutant_sel],
                         task_type, title, start, is_recurring,
                         int(interval) if is_recurring else None, end)
                st.success("已添加任务"); st.rerun()

        st.divider()
        tasks = get_tasks(st.session_state["user_id"])
        if not tasks:
            st.info("暂无任务")
        for t in tasks:
            c1, c2, c3 = st.columns([3, 3, 1])
            c1.write(f"**{t['task_type']}** {t['title'] or ''} {t['name'] or ''}")
            if t["is_recurring"]:
                end_txt = f"，至 {t['end_date']}" if t['end_date'] else ""
                c2.write(f"{t['start_date']} 起，每{t['interval_days']}天{end_txt}")
            else:
                c2.write(f"{t['start_date']}")
            if c3.button("删除", key=f"delt_{t['id']}"):
                delete_task(t["id"], st.session_state["user_id"]); st.rerun()

    elif menu == "查看计划":
        st.subheader("全部计划")
        plans = get_all_plans(st.session_state["user_id"])
        if not plans:
            st.info("暂无计划"); return
        df = pd.DataFrame([{k: p[k] for k in ["日期", "任务类型", "详情"]} for p in plans])

        def color_row(row):
            bg = COLOR_MAP.get(row["任务类型"], "#ffffff")
            return [f"background-color: {bg}"] * len(row)

        st.dataframe(df.style.apply(color_row, axis=1), use_container_width=True, hide_index=True)
        csv = df.to_csv(index=False).encode("utf-8-sig")
        st.download_button("导出CSV", csv, "plan.csv", "text/csv")

    else:
        st.subheader("提醒设置")
        email, raw_val = get_user_info(st.session_state["user_id"])
        
        # 解析此前保存的设置
        if raw_val >= 10:
            default_advance = raw_val - 10
            default_on_day = True
        else:
            default_advance = raw_val
            default_on_day = False
            
        new_email = st.text_input("接收提醒的邮箱", value=email)
        
        col1, col2 = st.columns([1, 1])
        with col1:
            new_advance = st.number_input("提前几天提醒（0 表示不提前）", 0, 14, value=default_advance)
        with col2:
            new_on_day = st.checkbox("是否在当天也提醒", value=default_on_day)
            
        if st.button("保存设置"):
            # 如果勾选当天，就把天数加 10 存进去作为标记
            saved_val = new_advance
            if new_on_day:
                saved_val = new_advance + 10
                
            update_user_info(st.session_state["user_id"], new_email, saved_val)
            st.success("已更新提醒设置")

if __name__ == "__main__":
    if "user_id" not in st.session_state:
        login_page()
    else:
        st.sidebar.write(f"👤 {st.session_state['username']}")
        if st.sidebar.button("登出"):
            del st.session_state["user_id"]; del st.session_state["username"]; st.rerun()
        main_page()
