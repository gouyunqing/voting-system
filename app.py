"""
投票系统 - Flask 后端
功能：用户登录、投票（加星/降星）、投票结果展示、自动计算加减星
"""
import os
import sqlite3
from datetime import datetime
from functools import wraps
from flask import Flask, request, jsonify, render_template, session, redirect, url_for

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-to-a-random-string-in-production")

DB_PATH = os.path.join(os.path.dirname(__file__), "voting.db")

# ========== 配置 ==========
VOTES_PER_USER_UP = 5
VOTES_PER_USER_DOWN = 5
CANDIDATES_PER_DAY = 20
START_DATE = datetime(2026, 3, 23, 10, 0, 0)
THRESHOLD_PERCENT = 0.30  # 30% 触发加减星
STAR_CHANGE = 0.5         # 每次加减 0.5 星

USERS_QUERY = """SELECT id, username, display_name, sort_order,
    has_core, has_assist, current_core_star, current_assist_star
    FROM users ORDER BY sort_order DESC"""


# ========== 数据库 ==========
def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def init_db():
    conn = get_db()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            display_name TEXT,
            sort_order INTEGER DEFAULT 0,
            has_core INTEGER DEFAULT 1,
            has_assist INTEGER DEFAULT 1,
            current_core_star REAL,
            current_assist_star REAL
        );

        CREATE TABLE IF NOT EXISTS votes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            voter_id INTEGER NOT NULL,
            candidate_id INTEGER NOT NULL,
            vote_day INTEGER NOT NULL,
            star_type TEXT NOT NULL CHECK(star_type IN ('core', 'assist')),
            vote_direction TEXT NOT NULL CHECK(vote_direction IN ('up', 'down')),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (voter_id) REFERENCES users(id),
            FOREIGN KEY (candidate_id) REFERENCES users(id),
            UNIQUE(voter_id, candidate_id, vote_day, star_type)
        );

        CREATE INDEX IF NOT EXISTS idx_votes_voter_day ON votes(voter_id, vote_day);
        CREATE INDEX IF NOT EXISTS idx_votes_candidate_day ON votes(candidate_id, vote_day);
    """)
    conn.commit()
    conn.close()


# ========== 工具函数 ==========
def get_current_day():
    now = datetime.now()
    if now < START_DATE:
        return 0
    delta = now - START_DATE
    return delta.days + 1


def get_today_candidates(day=None):
    if day is None:
        day = get_current_day()
    if day <= 0:
        return []
    conn = get_db()
    all_users = conn.execute(USERS_QUERY).fetchall()
    conn.close()
    total = len(all_users)
    start_idx = (day - 1) * CANDIDATES_PER_DAY
    end_idx = day * CANDIDATES_PER_DAY
    if start_idx >= total:
        return []
    return all_users[start_idx:end_idx]


def get_day_voter_count(day):
    """获取某天实际参与投票的人数"""
    conn = get_db()
    count = conn.execute(
        "SELECT COUNT(DISTINCT voter_id) FROM votes WHERE vote_day=?", (day,)
    ).fetchone()[0]
    conn.close()
    return count


def compute_star_changes(day):
    """
    计算某天的加减星结果
    规则：某人某星的加星票 >= 当天实际投票人数 * 30% → +0.5
          某人某星的减星票 >= 当天实际投票人数 * 30% → -0.5
    """
    day_voters = get_day_voter_count(day)
    threshold = day_voters * THRESHOLD_PERCENT

    conn = get_db()
    candidates = get_today_candidates(day)
    results = []

    for c in candidates:
        votes = conn.execute("""
            SELECT star_type, vote_direction, COUNT(*) as cnt
            FROM votes WHERE candidate_id=? AND vote_day=?
            GROUP BY star_type, vote_direction
        """, (c["id"], day)).fetchall()

        vote_map = {"core_up": 0, "core_down": 0, "assist_up": 0, "assist_down": 0}
        for v in votes:
            vote_map[f"{v['star_type']}_{v['vote_direction']}"] = v["cnt"]

        core_change = 0.0
        assist_change = 0.0

        if c["has_core"]:
            if vote_map["core_up"] >= threshold:
                core_change += STAR_CHANGE
            if vote_map["core_down"] >= threshold:
                core_change -= STAR_CHANGE

        if c["has_assist"]:
            if vote_map["assist_up"] >= threshold:
                assist_change += STAR_CHANGE
            if vote_map["assist_down"] >= threshold:
                assist_change -= STAR_CHANGE

        new_core = None
        if c["current_core_star"] is not None:
            new_core = c["current_core_star"] + core_change

        new_assist = None
        if c["current_assist_star"] is not None:
            new_assist = c["current_assist_star"] + assist_change

        results.append({
            "id": c["id"],
            "display_name": c["display_name"] or c["username"],
            "has_core": bool(c["has_core"]),
            "has_assist": bool(c["has_assist"]),
            "current_core_star": c["current_core_star"],
            "current_assist_star": c["current_assist_star"],
            "votes": vote_map,
            "core_up": vote_map["core_up"],
            "core_down": vote_map["core_down"],
            "assist_up": vote_map["assist_up"],
            "assist_down": vote_map["assist_down"],
            "core_change": core_change,
            "assist_change": assist_change,
            "new_core_star": new_core,
            "new_assist_star": new_assist,
            "core_triggered_up": c["has_core"] and vote_map["core_up"] >= threshold,
            "core_triggered_down": c["has_core"] and vote_map["core_down"] >= threshold,
            "assist_triggered_up": c["has_assist"] and vote_map["assist_up"] >= threshold,
            "assist_triggered_down": c["has_assist"] and vote_map["assist_down"] >= threshold,
        })

    conn.close()
    return results, day_voters, threshold


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            if request.is_json:
                return jsonify({"error": "未登录"}), 401
            return redirect(url_for("login_page"))
        return f(*args, **kwargs)
    return decorated


# ========== 页面路由 ==========
@app.route("/")
def index():
    if "user_id" in session:
        return redirect(url_for("vote_page"))
    return redirect(url_for("login_page"))

@app.route("/login")
def login_page():
    return render_template("login.html")

@app.route("/vote")
@login_required
def vote_page():
    return render_template("vote.html")

@app.route("/results")
def results_page():
    return render_template("results.html")


# ========== API 路由 ==========
@app.route("/api/login", methods=["POST"])
def api_login():
    data = request.get_json()
    username = data.get("username", "").strip()
    if not username:
        return jsonify({"error": "请输入用户名"}), 400

    conn = get_db()
    user = conn.execute("SELECT id, username, display_name FROM users WHERE username = ?", (username,)).fetchone()
    conn.close()

    if not user:
        return jsonify({"error": "用户名不存在"}), 404

    session["user_id"] = user["id"]
    session["username"] = user["username"]
    session["display_name"] = user["display_name"] or user["username"]
    return jsonify({
        "ok": True,
        "user": {"id": user["id"], "username": user["username"],
                 "display_name": user["display_name"] or user["username"]}
    })


@app.route("/api/logout", methods=["POST"])
def api_logout():
    session.clear()
    return jsonify({"ok": True})


@app.route("/api/me")
@login_required
def api_me():
    conn = get_db()
    day = get_current_day()
    user_id = session["user_id"]

    up_used = conn.execute(
        "SELECT COUNT(*) as cnt FROM votes WHERE voter_id=? AND vote_direction='up'",
        (user_id,)).fetchone()["cnt"]
    down_used = conn.execute(
        "SELECT COUNT(*) as cnt FROM votes WHERE voter_id=? AND vote_direction='down'",
        (user_id,)).fetchone()["cnt"]
    conn.close()

    return jsonify({
        "user": {"id": session["user_id"], "username": session["username"],
                 "display_name": session["display_name"]},
        "day": day,
        "votes_up_remaining": max(0, VOTES_PER_USER_UP - up_used),
        "votes_down_remaining": max(0, VOTES_PER_USER_DOWN - down_used),
    })


@app.route("/api/candidates")
@login_required
def api_candidates():
    day = get_current_day()
    if day <= 0:
        return jsonify({"candidates": [], "day": 0, "message": "投票尚未开始"})

    candidates = get_today_candidates(day)
    user_id = session["user_id"]
    conn = get_db()

    result = []
    for c in candidates:
        votes = conn.execute("""
            SELECT star_type, vote_direction, COUNT(*) as cnt
            FROM votes WHERE candidate_id=? AND vote_day=?
            GROUP BY star_type, vote_direction
        """, (c["id"], day)).fetchall()

        vote_summary = {"core_up": 0, "core_down": 0, "assist_up": 0, "assist_down": 0}
        for v in votes:
            vote_summary[f"{v['star_type']}_{v['vote_direction']}"] = v["cnt"]

        my_votes = conn.execute("""
            SELECT star_type, vote_direction FROM votes
            WHERE voter_id=? AND candidate_id=? AND vote_day=?
        """, (user_id, c["id"], day)).fetchall()
        my_vote_list = [{"star_type": mv["star_type"], "direction": mv["vote_direction"]} for mv in my_votes]

        result.append({
            "id": c["id"],
            "username": c["username"],
            "display_name": c["display_name"] or c["username"],
            "has_core": bool(c["has_core"]),
            "has_assist": bool(c["has_assist"]),
            "current_core_star": c["current_core_star"],
            "current_assist_star": c["current_assist_star"],
            "votes": vote_summary,
            "my_votes": my_vote_list,
        })

    conn.close()
    return jsonify({"candidates": result, "day": day})


@app.route("/api/vote", methods=["POST"])
@login_required
def api_vote():
    data = request.get_json()
    candidate_id = data.get("candidate_id")
    star_type = data.get("star_type")
    direction = data.get("direction")

    if star_type not in ("core", "assist"):
        return jsonify({"error": "无效的星级类型"}), 400
    if direction not in ("up", "down"):
        return jsonify({"error": "无效的投票方向"}), 400

    day = get_current_day()
    if day <= 0:
        return jsonify({"error": "投票尚未开始"}), 400

    user_id = session["user_id"]
    if candidate_id == user_id:
        return jsonify({"error": "不能给自己投票"}), 400

    today_candidates = get_today_candidates(day)
    target = None
    for c in today_candidates:
        if c["id"] == candidate_id:
            target = c
            break
    if not target:
        return jsonify({"error": "该候选人今天不在投票名单中"}), 400

    if star_type == "core" and not target["has_core"]:
        return jsonify({"error": "该候选人没有核心星"}), 400
    if star_type == "assist" and not target["has_assist"]:
        return jsonify({"error": "该候选人没有辅助星"}), 400

    conn = get_db()
    try:
        # 检查剩余票数
        used = conn.execute(
            "SELECT COUNT(*) as cnt FROM votes WHERE voter_id=? AND vote_direction=?",
            (user_id, direction)).fetchone()["cnt"]

        limit = VOTES_PER_USER_UP if direction == "up" else VOTES_PER_USER_DOWN
        if used >= limit:
            label = "加星" if direction == "up" else "降星"
            conn.close()
            return jsonify({"error": f"你今天的{label}票已用完"}), 400

        # 用 INSERT OR IGNORE + UNIQUE 约束防止并发重复投票
        cursor = conn.execute("""
            INSERT OR IGNORE INTO votes (voter_id, candidate_id, vote_day, star_type, vote_direction)
            VALUES (?, ?, ?, ?, ?)
        """, (user_id, candidate_id, day, star_type, direction))
        conn.commit()

        if cursor.rowcount == 0:
            conn.close()
            return jsonify({"error": "你今天已经对该候选人的这个星级投过票了"}), 400
    except Exception as e:
        conn.close()
        return jsonify({"error": f"投票失败: {str(e)}"}), 500

    conn.close()
    return jsonify({"ok": True})


@app.route("/api/unvote", methods=["POST"])
@login_required
def api_unvote():
    data = request.get_json()
    candidate_id = data.get("candidate_id")
    star_type = data.get("star_type")

    day = get_current_day()
    user_id = session["user_id"]

    conn = get_db()
    conn.execute("""
        DELETE FROM votes
        WHERE voter_id=? AND candidate_id=? AND vote_day=? AND star_type=?
    """, (user_id, candidate_id, day, star_type))
    conn.commit()
    conn.close()

    return jsonify({"ok": True})


@app.route("/api/results")
def api_results():
    day_param = request.args.get("day", type=int)
    current_day = get_current_day()

    if day_param is None or day_param < 1:
        day_param = current_day
    if day_param > current_day:
        day_param = current_day

    results, day_voters, threshold = compute_star_changes(day_param)

    # 汇总统计
    total_up_votes = sum(r["core_up"] + r["assist_up"] for r in results)
    total_down_votes = sum(r["core_down"] + r["assist_down"] for r in results)

    return jsonify({
        "day": day_param,
        "current_day": current_day,
        "day_voters": day_voters,
        "threshold": threshold,
        "threshold_percent": THRESHOLD_PERCENT,
        "total_up_votes": total_up_votes,
        "total_down_votes": total_down_votes,
        "candidates": results
    })


# ========== 导入用户数据 ==========
@app.cli.command("import-users")
def import_users_cmd():
    """从 users.xlsx 导入用户数据：flask import-users"""
    import json
    import openpyxl

    init_db()

    filepath = os.path.join(os.path.dirname(__file__), "users.xlsx")
    if not os.path.exists(filepath):
        print(f"找不到 {filepath}，请将 Excel 文件放在项目根目录并命名为 users.xlsx")
        return

    wb = openpyxl.load_workbook(filepath)
    ws = wb.active

    conn = get_db()
    conn.execute("DELETE FROM votes")
    conn.execute("DELETE FROM users")

    # 准备 user/ 文件夹
    user_dir = os.path.join(os.path.dirname(__file__), "user")
    os.makedirs(user_dir, exist_ok=True)

    rows = list(ws.iter_rows(min_row=2, values_only=True))
    total = len(rows)
    file_count = 0

    for idx, row in enumerate(rows):
        username = str(row[0]).strip() if row[0] else None
        if not username:
            continue

        display_name = username
        core_star = row[7] if len(row) > 7 else None
        assist_star = row[8] if len(row) > 8 else None

        has_core = 1 if core_star is not None else 0
        has_assist = 1 if assist_star is not None else 0

        try:
            core_star = float(core_star) if core_star is not None else None
        except (ValueError, TypeError):
            core_star = None
            has_core = 0

        try:
            assist_star = float(assist_star) if assist_star is not None else None
        except (ValueError, TypeError):
            assist_star = None
            has_assist = 0

        sort_order = total - idx
        conn.execute(
            """INSERT OR IGNORE INTO users
            (username, display_name, sort_order, has_core, has_assist, current_core_star, current_assist_star)
            VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (username, display_name, sort_order, has_core, has_assist, core_star, assist_star)
        )

        # 为每个用户创建 {username}.txt 文件
        user_data = {
            "username": username,
            "display_name": display_name,
            "sort_order": sort_order,
            "has_core": bool(has_core),
            "has_assist": bool(has_assist),
            "current_core_star": core_star,
            "current_assist_star": assist_star,
            "votes": {
                "votes_per_day_up": VOTES_PER_USER_UP,
                "votes_per_day_down": VOTES_PER_USER_DOWN,
                "threshold_percent": THRESHOLD_PERCENT,
                "star_change": STAR_CHANGE
            }
        }
        user_file = os.path.join(user_dir, f"{username}.txt")
        with open(user_file, "w", encoding="utf-8") as f:
            json.dump(user_data, f, ensure_ascii=False, indent=2)
        file_count += 1

    conn.commit()
    count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    core_count = conn.execute("SELECT COUNT(*) FROM users WHERE has_core=1").fetchone()[0]
    assist_count = conn.execute("SELECT COUNT(*) FROM users WHERE has_assist=1").fetchone()[0]
    conn.close()
    print(f"成功导入 {count} 个用户")
    print(f"  有核心星: {core_count} 人")
    print(f"  有辅助星: {assist_count} 人")
    print(f"  创建用户文件: {file_count} 个 (位于 user/ 目录)")
    print(f"  每天放出 {CANDIDATES_PER_DAY} 人，共需 {(count + CANDIDATES_PER_DAY - 1) // CANDIDATES_PER_DAY} 天")
    print(f"  加减星阈值: 当天实际投票人数 × {THRESHOLD_PERCENT*100:.0f}%（动态计算）")


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=5000, debug=True)
