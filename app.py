import streamlit as st
import hashlib
import os
from datetime import date, datetime, timedelta
import psycopg2
from psycopg2.extras import RealDictCursor
import pandas as pd
import io
import re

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

# 莫兰迪色系（用于区分不同基因型）
MORANDI_COLORS = [
    "#E0E5E9", "#D2D8D8", "#B5C4C8", "#D8CFC4", "#E5DFDA",
    "#D2C9C4", "#C4C9C8", "#D8C9CC", "#E5D5C4", "#C8D2C4"
]
LOCATIONS = ["228生长架", "230生长架", "230气候箱", "组培间", "温室"]

def get_conn():
    return psycopg2.connect(DB_URL, cursor_factory=RealDictCursor)

def init_db():
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS plant_records (
            id SERIAL PRIMARY KEY,
            user_id INTEGER REFERENCES users(id),
            genotype TEXT NOT NULL,
            seed_id TEXT,
            planting_date DATE NOT NULL,
            pot_count INTEGER NOT NULL,
            germination_days INTEGER NOT NULL DEFAULT 2,
            location TEXT NOT NULL DEFAULT '未指定',
            is_plate_grown BOOLEAN DEFAULT FALSE,
            plate_germination_date DATE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """)
    try:
        cur.execute("ALTER TABLE plant_records ADD COLUMN is_plate_grown BOOLEAN DEFAULT FALSE;")
        cur.execute("ALTER TABLE plant_records ADD COLUMN plate_germination_date DATE;")
        cur.execute("ALTER TABLE plant_records ADD COLUMN seed_id TEXT;")
    except:
        pass 
    conn.commit()
    conn.close()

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

# ---------- 个人植物一览 CRUD ----------
def auto_clean_old_records(user_id):
    """自动删除萌发超过90天的植物记录"""
    conn = get_conn()
    cur = conn.cursor()
    # 删除平板萌发超过90天的
    cur.execute("""
        DELETE FROM plant_records 
        WHERE user_id = %s AND is_plate_grown = TRUE 
        AND plate_germination_date + interval '90 days' < CURRENT_DATE
    """, (user_id,))
    # 删除土培萌发超过90天的
    cur.execute("""
        DELETE FROM plant_records 
        WHERE user_id = %s AND is_plate_grown = FALSE 
        AND planting_date + (germination_days || ' days')::interval + interval '90 days' < CURRENT_DATE
    """, (user_id,))
    conn.commit()
    conn.close()

def get_plant_records(user_id):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
        SELECT id, genotype, seed_id, planting_date, pot_count, germination_days, location, is_plate_grown, plate_germination_date
        FROM plant_records WHERE user_id = %s ORDER BY planting_date DESC
    """, (user_id,))
    rows = cur.fetchall()
    conn.close()
    return rows

def add_plant_record(user_id, genotype, seed_id, planting_date, pot_count, germination_days, location, is_plate_grown, plate_germination_date):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO plant_records (user_id, genotype, seed_id, planting_date, pot_count, germination_days, location, is_plate_grown, plate_germination_date)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
    """, (user_id, genotype, seed_id, planting_date, pot_count, germination_days, location, is_plate_grown, plate_germination_date))
    conn.commit()
    conn.close()

def delete_plant_records(record_ids, user_id):
    """批量删除"""
    if not record_ids:
        return
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("DELETE FROM plant_records WHERE id = ANY(%s) AND user_id = %s", (record_ids, user_id))
    conn.commit()
    conn.close()

def import_plant_records(user_id, df):
    conn = get_conn()
    cur = conn.cursor()
    success_count = 0
    for _, row in df.iterrows():
        try:
            genotype = str(row.get('基因型', row.get('Genotype', '未知'))).strip()
            if not genotype or genotype == 'nan': continue
            
            seed_id = str(row.get('From package', row.get('种子编号', row.get('Package', '')))).strip()
            if seed_id == 'nan': seed_id = ""
            
            date_val = row.get('种植日期', row.get('日期', date.today()))
            if pd.isna(date_val):
                planting_date = date.today()
            else:
                try:
                    planting_date = pd.to_datetime(date_val).date()
                except:
                    planting_date = date.today()
            
            pot_val = row.get('盆数', row.get('数量', 1))
            pot_count = int(pot_val) if not pd.isna(pot_val) else 1
            
            germ_val = row.get('萌发天数', 2)
            germination_days = int(germ_val) if not pd.isna(germ_val) else 2
            
            loc = str(row.get('位置', row.get('种植位置', '未指定'))).strip()
            if loc not in LOCATIONS:
                loc = '未指定'

            remark = str(row.get('备注', row.get('Remark', '')))
            is_plate = False
            plate_date = None
            
            if '平板' in remark or '萌发' in remark:
                match = re.search(r'(\d{4}[./-]\d{1,2}[./-]\d{1,2})', remark)
                if match:
                    date_str = match.group(1).replace('.', '-').replace('/', '-')
                    try:
                        plate_date = pd.to_datetime(date_str).date()
                        is_plate = True
                    except: pass
                else:
                    match = re.search(r'(\d{1,2}[./-]\d{1,2})', remark)
                    if match:
                        date_str = f"{date.today().year}-" + match.group(1).replace('.', '-').replace('/', '-')
                        try:
                            plate_date = pd.to_datetime(date_str).date()
                            is_plate = True
                        except: pass

            cur.execute("""
                INSERT INTO plant_records (user_id, genotype, seed_id, planting_date, pot_count, germination_days, location, is_plate_grown, plate_germination_date)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (user_id, genotype, seed_id, planting_date, pot_count, germination_days, loc, is_plate, plate_date))
            success_count += 1
        except Exception as e:
            continue
    conn.commit()
    conn.close()
    return success_count

# ---------- 页面 ----------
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
    menu = st.sidebar.radio("功能导航", ["突变体库", "添加批次", "任务管理", "查看计划", "个人植物一览", "提醒设置"])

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
        st.markdown("### 日常任务列表")
        tasks = get_tasks(st.session_state["user_id"])
        if not tasks:
            st.info("暂无日常任务")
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

        # 【新增】杂交播种计划列表及删除
        st.divider()
        st.markdown("### 杂交播种计划列表")
        st.caption("这里展示通过“添加批次”生成的播种与开花计划，可在此删除。")
        batches = get_batches(st.session_state["user_id"])
        if not batches:
            st.info("暂无杂交播种计划")
        for b in batches:
            c1, c2, c3 = st.columns([3, 3, 1])
            c1.write(f"**{b[1]}** (周期 {b[2]} 天)")
            c2.write(f"目标开花: {b[3]} | 最晚播种: {b[4]}")
            if c3.button("删除", key=f"del_batch_{b[0]}"):
                delete_batch(b[0], st.session_state["user_id"]); st.rerun()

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

    # ================= 个人植物一览 =================
    elif menu == "个人植物一览":
        st.subheader("🌱 个人植物一览")
        
        # 【新增】自动清理机制与提示
        auto_clean_old_records(st.session_state["user_id"])
        st.info("💡 **温馨提示**：植物萌发满 **90 天** 后，系统会自动清理这些记录。你也可以随时在表格下方勾选进行批量删除。")

        with st.expander("📥 从腾讯文档快捷导入 (一键粘贴)"):
            st.write("请复制腾讯文档表格的所有内容（包括表头），直接粘贴到下方框中。")
            st.write("👉 **智能识别**：系统会自动读取“From package”或“种子编号”；如果“备注”里写了包含日期的“平板萌发”，会自动转化为平板生长模式。")
            pasted_data = st.text_area("在此按 Ctrl+V 粘贴表格内容：", height=150)
            if st.button("导入数据"):
                if pasted_data.strip():
                    try:
                        df_import = pd.read_csv(io.StringIO(pasted_data), sep='\t')
                        count = import_plant_records(st.session_state["user_id"], df_import)
                        st.success(f"成功导入 {count} 条记录！")
                        st.rerun()
                    except Exception as e:
                        st.error(f"导入失败，请检查数据格式。错误信息：{e}")


        st.divider()

        col_a, col_b = st.columns(2)
        with col_a:
            with st.form("add_plant_record_form"):
                st.markdown("**手动添加植物记录**")
                g_type = st.text_input("基因型 (如 Col-0, mut-1)")
                s_id = st.text_input("种子编号 (From package, 可选)")
                
                is_plate = st.checkbox("是否为平板萌发后移苗？")
                
                if is_plate:
                    plate_date = st.date_input("平板萌发日期")
                    p_date = st.date_input("移苗至土里日期")
                    p_germ = 2 # 占位
                else:
                    plate_date = None
                    p_date = st.date_input("直接播种日期")
                    p_germ = st.number_input("土培萌发天数 (默认2天)", 0, 30, 2)

                p_count = st.number_input("盆数", 1, 200, 1)
                p_loc = st.selectbox("种植位置", LOCATIONS)
                
                if st.form_submit_button("添加记录"):
                    if g_type:
                        add_plant_record(st.session_state["user_id"], g_type, s_id, p_date, p_count, p_germ, p_loc, is_plate, plate_date)
                        st.success("已添加")
                        st.rerun()
        
        with col_b:
            st.markdown("**统一修改某基因型的萌发天数 (仅针对土培)**")
            existing_records = get_plant_records(st.session_state["user_id"])
            if existing_records:
                soil_records = [r for r in existing_records if not r["is_plate_grown"]]
                if soil_records:
                    unique_genotypes = list(set([r["genotype"] for r in soil_records]))
                    target_g = st.selectbox("选择基因型", unique_genotypes)
                    new_germ = st.number_input("修改为 (天)", 0, 30, 2, key="bulk_germ")
                    if st.button("统一应用此天数"):
                        conn = get_conn()
                        cur = conn.cursor()
                        cur.execute("UPDATE plant_records SET germination_days = %s WHERE user_id = %s AND genotype = %s AND is_plate_grown = FALSE",
                                    (new_germ, st.session_state["user_id"], target_g))
                        conn.commit()
                        conn.close()
                        st.success("修改成功！")
                        st.rerun()
                else:
                    st.info("暂无土培播种的数据需要修改。")

        st.divider()

        # --- 表格展示与批量删除区域 ---
        records = get_plant_records(st.session_state["user_id"])
        if not records:
            st.info("暂无植物记录，请使用上方功能添加或导入。")
        else:
            display_data = []
            today = date.today()
            genotype_colors = {}
            color_idx = 0
            
            for r in records:
                genotype = r["genotype"]
                if genotype not in genotype_colors:
                    genotype_colors[genotype] = MORANDI_COLORS[color_idx % len(MORANDI_COLORS)]
                    color_idx += 1
                    
                p_date = r["planting_date"]
                is_plate = r["is_plate_grown"]
                plate_date = r["plate_germination_date"]
                
                if is_plate and plate_date:
                    plate_days = (p_date - plate_date).days
                    soil_days = (today - p_date).days
                    if soil_days < 0: soil_days = 0
                    grow_days_str = f"{plate_days} + {soil_days}"
                    germ_display = "-"
                    plate_date_str = plate_date.isoformat()
                else:
                    soil_days = (today - (p_date + timedelta(days=r["germination_days"]))).days
                    if soil_days < 0:
                        grow_days_str = "未萌发"
                    else:
                        grow_days_str = str(soil_days)
                    germ_display = str(r["germination_days"])
                    plate_date_str = "-"
                
                display_data.append({
                    "ID": r["id"],
                    "基因型": genotype,
                    "种子编号": r["seed_id"] or "-",
                    "平板萌发日期": plate_date_str,
                    "播种/移苗日期": p_date.isoformat(),
                    "盆数": r["pot_count"],
                    "土培萌发(天)": germ_display,
                    "生长天数(板+土)": grow_days_str,
                    "种植位置": r["location"]
                })
            
            df_view = pd.DataFrame(display_data)
            
            def color_genotype(val):
                if val in genotype_colors:
                    return f"background-color: {genotype_colors[val]}"
                return ""
            
            styled_df = df_view.style.map(color_genotype, subset=["基因型"])
            st.dataframe(styled_df, use_container_width=True, hide_index=True)
            
            # 【新增】批量删除区域
            with st.expander("🗑️ 删除植物记录 (批量或单个)"):
                all_ids = df_view["ID"].tolist()
                selected_ids = st.multiselect("勾选要删除的记录 ID", all_ids)
                if st.button("确认批量删除选中记录"):
                    if selected_ids:
                        delete_plant_records(selected_ids, st.session_state["user_id"])
                        st.success(f"已成功删除 {len(selected_ids)} 条记录！")
                        st.rerun()
                    else:
                        st.warning("请先至少勾选一个记录。")

    # =========================================================

    else:
        st.subheader("提醒设置")
        email, raw_val = get_user_info(st.session_state["user_id"])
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
            saved_val = new_advance
            if new_on_day:
                saved_val = new_advance + 10
            update_user_info(st.session_state["user_id"], new_email, saved_val)
            st.success("已更新提醒设置")

if __name__ == "__main__":
    init_db()
    if "user_id" not in st.session_state:
        login_page()
    else:
        st.sidebar.write(f"👤 {st.session_state['username']}")
        if st.sidebar.button("登出"):
            del st.session_state["user_id"]; del st.session_state["username"]; st.rerun()
        main_page()
