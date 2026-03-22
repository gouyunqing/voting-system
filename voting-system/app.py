"""
投票系统 - Flask 后端
功能：用户登录、投票（加星/降星）、投票结果展示
"""
import os
import json
import sqlite3
from datetime import datetime, timedelta
from functools import wraps
from flask import Flask, request, jsonify, render_template, session, redirect, url_for

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-to-a-random-string-in-production")

DB_PATH = os.path.join(os.path.dirname(__file__), "voting.db")

# ========== 配置 ==========
VOTES_PER_USER_UP = 5      # 每人加星票数
VOTES_PER_USER_DOWN = 5    # 每人降星票数
CANDIDATES_PER_DAY = 20    # 每天放出候选人数
# 投票开始时间 (UTC+8)
START_DATE = datetime(2026, 3, 23, 10, 0, 0)
# 每天投票开始的小时
DAILY_HOUR = 10


# ========== 数据库初始化 ==========
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    conn = get_db()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            display_name TEXT,
            sort_order INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS candidates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            core_star INTEGER DEFAULT 0,
            assist_star INTEGER DEFAULT 0,
            FOREIGN KEY (user_id) REFERENCES users(id)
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
            FOREIGN KEY (candidate_id) REFERENCES users(id)
        );

        CREATE INDEX IF NOT EXISTS idx_votes_voter_day ON votes(voter_id, vote_day);
        CREATE INDEX IF NOT EXISTS idx_votes_candidate_day ON votes(candidate_id, vote_day);
    """)
    conn.commit()
    conn.close()


# ========== 工具函数 ==========
def get_current_day():
    """计算当前是投票的第几天（从1开始），如果还没开始返回0"""
    now = datetime.now()
    if now < START_DATE:
        return 0
    delta = now - START_DATE
    # 每天10点刷新，计算经过了多少个完整的24小时周期
    day = delta.days + 1
    return day


def get_today_candidates(day=None):
    """获取今天应该展示的候选人列表"""
    if day is None:
        day = get_current_day()
    if day <= 0:
        return []

    conn = get_db()
    # 获取所有用户，按 sort_order 从大到小排（从下往上放出）
    all_users = conn.execute(
        "SELECT id, username, display_name, sort_order FROM users ORDER BY sort_order DESC"
    ).fetchall()
    conn.close()

    total = len(all_users)
    # 第 day 天放出第 (day-1)*20 到 day*20 的候选人
    start_idx = (day - 1) * CANDIDATES_PER_DAY
    end_idx = day * CANDIDATES_PER_DAY

    if start_idx >= total:
        # 所有人已经放出，返回空
        return []

    return all_users[start_idx:end_idx]


def get_all_released_candidates(day=None):
    """获取截至今天所有已放出的候选人"""
    if day is None:
        day = get_current_day()
    if day <= 0:
        return []

    conn = get_db()
    all_users = conn.execute(
        "SELECT id, username, display_name, sort_order FROM users ORDER BY sort_order DESC"
    ).fetchall()
    conn.close()

    end_idx = day * CANDIDATES_PER_DAY
    return all_users[:end_idx]


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            if request.is_json or request.headers.get("X-Requested-With") == "XMLHttpRequest":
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
        "user": {
            "id": user["id"],
            "username": user["username"],
            "display_name": user["display_name"] or user["username"]
        }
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

    # 查询今日已用票数
    up_used = conn.execute(
        "SELECT COUNT(*) as cnt FROM votes WHERE voter_id=? AND vote_day=? AND vote_direction='up'",
        (user_id, day)
    ).fetchone()["cnt"]
    down_used = conn.execute(
        "SELECT COUNT(*) as cnt FROM votes WHERE voter_id=? AND vote_day=? AND vote_direction='down'",
        (user_id, day)
    ).fetchone()["cnt"]
    conn.close()

    return jsonify({
        "user": {
            "id": session["user_id"],
            "username": session["username"],
            "display_name": session["display_name"]
        },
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
        # 查询该候选人今日得票
        votes = conn.execute("""
            SELECT star_type, vote_direction, COUNT(*) as cnt
            FROM votes WHERE candidate_id=? AND vote_day=?
            GROUP BY star_type, vote_direction
        """, (c["id"], day)).fetchall()

        vote_summary = {"core_up": 0, "core_down": 0, "assist_up": 0, "assist_down": 0}
        for v in votes:
            key = f"{v['star_type']}_{v['vote_direction']}"
            vote_summary[key] = v["cnt"]

        # 查询当前用户对该候选人今日的投票情况
        my_votes = conn.execute("""
            SELECT star_type, vote_direction FROM votes
            WHERE voter_id=? AND candidate_id=? AND vote_day=?
        """, (user_id, c["id"], day)).fetchall()
        my_vote_list = [{"star_type": mv["star_type"], "direction": mv["vote_direction"]} for mv in my_votes]

        result.append({
            "id": c["id"],
            "username": c["username"],
            "display_name": c["display_name"] or c["username"],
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
    star_type = data.get("star_type")  # 'core' or 'assist'
    direction = data.get("direction")  # 'up' or 'down'

    if star_type not in ("core", "assist"):
        return jsonify({"error": "无效的星级类型"}), 400
    if direction not in ("up", "down"):
        return jsonify({"error": "无效的投票方向"}), 400

    day = get_current_day()
    if day <= 0:
        return jsonify({"error": "投票尚未开始"}), 400

    user_id = session["user_id"]

    # 不能给自己投票
    if candidate_id == user_id:
        return jsonify({"error": "不能给自己投票"}), 400

    # 检查候选人是否在今天的名单中
    today_ids = [c["id"] for c in get_today_candidates(day)]
    if candidate_id not in today_ids:
        return jsonify({"error": "该候选人今天不在投票名单中"}), 400

    conn = get_db()

    # 检查是否已对该候选人该星级投过票
    existing = conn.execute("""
        SELECT id FROM votes
        WHERE voter_id=? AND candidate_id=? AND vote_day=? AND star_type=?
    """, (user_id, candidate_id, day, star_type)).fetchone()
    if existing:
        conn.close()
        return jsonify({"error": "你今天已经对该候选人的这个星级投过票了"}), 400

    # 检查剩余票数
    used = conn.execute(
        "SELECT COUNT(*) as cnt FROM votes WHERE voter_id=? AND vote_day=? AND vote_direction=?",
        (user_id, day, direction)
    ).fetchone()["cnt"]

    limit = VOTES_PER_USER_UP if direction == "up" else VOTES_PER_USER_DOWN
    if used >= limit:
        label = "加星" if direction == "up" else "降星"
        conn.close()
        return jsonify({"error": f"你今天的{label}票已用完"}), 400

    # 执行投票
    conn.execute("""
        INSERT INTO votes (voter_id, candidate_id, vote_day, star_type, vote_direction)
        VALUES (?, ?, ?, ?, ?)
    """, (user_id, candidate_id, day, star_type, direction))
    conn.commit()
    conn.close()

    return jsonify({"ok": True})


@app.route("/api/unvote", methods=["POST"])
@login_required
def api_unvote():
    """撤销投票"""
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
    """获取投票结果（按天）"""
    day_param = request.args.get("day", type=int)
    current_day = get_current_day()

    if day_param is None or day_param < 1:
        day_param = current_day
    if day_param > current_day:
        day_param = current_day

    conn = get_db()

    # 获取该天的候选人
    candidates = get_today_candidates(day_param)
    result = []
    for c in candidates:
        votes = conn.execute("""
            SELECT star_type, vote_direction, COUNT(*) as cnt
            FROM votes WHERE candidate_id=? AND vote_day=?
            GROUP BY star_type, vote_direction
        """, (c["id"], day_param)).fetchall()

        vote_summary = {"core_up": 0, "core_down": 0, "assist_up": 0, "assist_down": 0}
        for v in votes:
            key = f"{v['star_type']}_{v['vote_direction']}"
            vote_summary[key] = v["cnt"]

        result.append({
            "id": c["id"],
            "display_name": c["display_name"] or c["username"],
            "votes": vote_summary,
            "core_net": vote_summary["core_up"] - vote_summary["core_down"],
            "assist_net": vote_summary["assist_up"] - vote_summary["assist_down"],
        })

    conn.close()
    return jsonify({
        "day": day_param,
        "current_day": current_day,
        "candidates": result
    })


@app.route("/api/results/all")
def api_results_all():
    """获取所有天的汇总结果"""
    current_day = get_current_day()
    conn = get_db()

    days_data = []
    for d in range(1, current_day + 1):
        candidates = get_today_candidates(d)
        day_results = []
        for c in candidates:
            votes = conn.execute("""
                SELECT star_type, vote_direction, COUNT(*) as cnt
                FROM votes WHERE candidate_id=? AND vote_day=?
                GROUP BY star_type, vote_direction
            """, (c["id"], d)).fetchall()

            vote_summary = {"core_up": 0, "core_down": 0, "assist_up": 0, "assist_down": 0}
            for v in votes:
                key = f"{v['star_type']}_{v['vote_direction']}"
                vote_summary[key] = v["cnt"]

            day_results.append({
                "display_name": c["display_name"] or c["username"],
                "votes": vote_summary,
                "core_net": vote_summary["core_up"] - vote_summary["core_down"],
                "assist_net": vote_summary["assist_up"] - vote_summary["assist_down"],
            })
        days_data.append({"day": d, "candidates": day_results})

    conn.close()
    return jsonify({"current_day": current_day, "days": days_data})


# ========== 导入用户数据 ==========
@app.cli.command("import-users")
def import_users_cmd():
    """从 users.xlsx 导入用户数据：flask import-users"""
    import openpyxl

    filepath = os.path.join(os.path.dirname(__file__), "users.xlsx")
    if not os.path.exists(filepath):
        print(f"找不到 {filepath}，请将 Excel 文件放在项目根目录并命名为 users.xlsx")
        return

    wb = openpyxl.load_workbook(filepath)
    ws = wb.active

    conn = get_db()
    # 清空旧数据
    conn.execute("DELETE FROM votes")
    conn.execute("DELETE FROM candidates")
    conn.execute("DELETE FROM users")

    rows = list(ws.iter_rows(min_row=2, values_only=True))
    total = len(rows)

    for idx, row in enumerate(rows):
        username = str(row[0]).strip() if row[0] else None
        display_name = str(row[1]).strip() if len(row) > 1 and row[1] else username

        if not username:
            continue

        # sort_order: 最后一行的 sort_order 最小（从下往上放出 = sort_order DESC）
        sort_order = total - idx
        conn.execute(
            "INSERT OR IGNORE INTO users (username, display_name, sort_order) VALUES (?, ?, ?)",
            (username, display_name, sort_order)
        )

    conn.commit()
    count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    conn.close()
    print(f"成功导入 {count} 个用户")


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=5000, debug=True)
