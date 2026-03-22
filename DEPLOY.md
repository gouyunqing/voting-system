# 星级投票系统 - 完整部署指南

## 一、项目结构

```
voting-system/
├── app.py              # 主程序
├── requirements.txt    # Python 依赖
├── users.xlsx          # 用户名单（你需要提供）
├── voting.db           # SQLite 数据库（自动创建）
└── templates/
    ├── login.html      # 登录页
    ├── vote.html       # 投票页
    └── results.html    # 结果页
```

## 二、准备 users.xlsx

Excel 格式要求（只需一个工作表）：

| A 列（用户名）  | B 列（显示名称）|
|:---------------|:--------------|
| zhangsan       | 张三           |
| lisi           | 李四           |
| wangwu         | 王五           |
| ...            | ...            |

- 第 1 行是表头（会被跳过）
- A 列：登录用用户名（必须唯一）
- B 列：展示名称（可选，留空则显示用户名）
- **排列顺序决定放出顺序**：最后一行的人最先被放出（从下往上，每天 20 人）

## 三、购买阿里云服务器

### 3.1 注册与购买

1. 打开 https://www.aliyun.com ，注册/登录账号
2. 搜索 **"云服务器 ECS"**，点击 **立即购买**
3. 推荐配置（临时投票够用了）：
   - **付费模式**：按量付费（用完就释放，最省钱）或 包月
   - **地域**：选离你最近的（如 华东1-杭州）
   - **实例规格**：ecs.t6-c1m1.large（1核2G）即可
   - **镜像**：Ubuntu 22.04 64位
   - **系统盘**：20G SSD
   - **带宽**：按使用流量计费，或固定 5Mbps
4. 设置 **root 密码**（记住它！）
5. 确认购买

### 3.2 开放端口（安全组）

1. 在 ECS 控制台找到你的实例
2. 点击 **安全组** → **配置规则** → **添加规则**
3. 添加以下规则：
   - 协议：TCP，端口范围：**80**，来源：0.0.0.0/0
   - 协议：TCP，端口范围：**22**，来源：0.0.0.0/0（SSH用）

## 四、域名（可选）

如果暂时不买域名，可以直接用服务器的 **公网 IP** 访问。

如果要买域名：
1. 在阿里云搜索 **"域名注册"**
2. 搜一个喜欢的域名，购买（.cn 约 29 元/年，.com 约 69 元/年）
3. 域名需要实名认证（约 1-2 天）
4. 在 **云解析 DNS** 中添加 A 记录，指向你的服务器公网 IP
5. **注意**：国内服务器绑域名需要备案，流程较长。**建议临时项目直接用 IP**

## 五、部署上线

### 5.1 连接服务器

**macOS/Linux：**
```bash
ssh root@你的服务器公网IP
```

**Windows：**
下载 [PuTTY](https://www.putty.org/) 或用 Windows Terminal：
```bash
ssh root@你的服务器公网IP
```

输入密码后即可进入服务器。

### 5.2 安装环境

```bash
# 更新系统
apt update && apt upgrade -y

# 安装 Python 和 pip
apt install -y python3 python3-pip python3-venv nginx

# 创建项目目录
mkdir -p /opt/voting-system
cd /opt/voting-system

# 创建虚拟环境
python3 -m venv venv
source venv/bin/activate
```

### 5.3 上传项目文件

在你**本地电脑**上执行（另开一个终端）：

```bash
# 上传整个项目文件夹
scp -r ./voting-system/* root@你的服务器IP:/opt/voting-system/
```

或者你也可以用 FTP 工具（如 FileZilla）上传。

### 5.4 安装依赖并导入用户

```bash
cd /opt/voting-system
source venv/bin/activate

# 安装依赖
pip install -r requirements.txt

# 确保 users.xlsx 已上传到 /opt/voting-system/ 目录下
# 导入用户
flask import-users
# 应该看到：成功导入 XX 个用户
```

### 5.5 配置 Gunicorn（生产级服务器）

```bash
# 创建 systemd 服务文件
cat > /etc/systemd/system/voting.service << 'EOF'
[Unit]
Description=Voting System
After=network.target

[Service]
User=root
WorkingDirectory=/opt/voting-system
Environment="PATH=/opt/voting-system/venv/bin"
Environment="SECRET_KEY=这里换成一个随机字符串比如abc123xyz"
ExecStart=/opt/voting-system/venv/bin/gunicorn -w 4 -b 127.0.0.1:5000 app:app
Restart=always

[Install]
WantedBy=multi-user.target
EOF

# 启动服务
systemctl daemon-reload
systemctl start voting
systemctl enable voting

# 检查是否正常运行
systemctl status voting
```

### 5.6 配置 Nginx（反向代理）

```bash
cat > /etc/nginx/sites-available/voting << 'EOF'
server {
    listen 80;
    server_name _;  # 如果有域名，把 _ 换成你的域名

    location / {
        proxy_pass http://127.0.0.1:5000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }
}
EOF

# 启用站点
ln -sf /etc/nginx/sites-available/voting /etc/nginx/sites-enabled/
rm -f /etc/nginx/sites-enabled/default

# 测试并重启 nginx
nginx -t
systemctl restart nginx
```

### 5.7 完成！

在浏览器打开 **http://你的服务器公网IP** 即可访问。

## 六、日常维护命令

```bash
# 查看应用日志
journalctl -u voting -f

# 重启应用（改了代码后）
systemctl restart voting

# 重新导入用户（会清空投票数据！）
cd /opt/voting-system && source venv/bin/activate
flask import-users

# 查看数据库（调试用）
apt install -y sqlite3
sqlite3 /opt/voting-system/voting.db
> SELECT * FROM users LIMIT 10;
> SELECT COUNT(*) FROM votes;
> .quit
```

## 七、预估费用

| 项目 | 费用 |
|:-----|:-----|
| ECS 1核2G（按量）| 约 ¥0.15/小时 ≈ ¥3.6/天 |
| ECS 1核2G（包月）| 约 ¥40-60/月 |
| 带宽（按流量）| 约 ¥0.8/GB |
| 域名（可选）| ¥29-69/年 |
| **临时用一周总计** | **约 ¥25-50** |

## 八、投票规则说明

- 每天早上 10:00，自动从 Excel 表格**最后一行开始**放出 20 人
- 第 1 天：倒数第 1~20 名；第 2 天：倒数第 21~40 名...以此类推
- 每位登录用户每天有 **5 票加星** + **5 票降星**
- 每位候选人有两个可投的星：**核心星** 和 **辅助星**
- 对同一候选人同一星级，一天只能投一次（加星或降星二选一）
- 投票后可以撤销重投
