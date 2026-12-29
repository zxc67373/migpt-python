# migpt-python

小爱音箱 × 大模型 的轻量桥接服务（Python 版）。

轮询小爱音箱的对话记录 → 命中唤醒词时调用大模型 → 再通过小米 MIoT 协议让音箱把回答念出来，附带一个网页管理面板。

## 为什么还要写一个 Python 版？

[migpt-next](https://github.com/idootop/migpt-next) 是很完整的 Node.js / Next.js / Docker 项目，功能全但偏重：需要 Node 运行时、Docker、一堆前端依赖，镜像和内存占用都不小。

本项目只保留核心链路，目标是一台普通 Linux 服务器上 `Python venv + systemd` 就能跑：

- 单进程 Python（FastAPI + asyncio），常驻内存约 70MB
- 不依赖 Docker、Node.js
- 全部配置走 `.env`，代码与数据目录分离，可整体迁移
- 直接用 Python 实现 MIoT RC4 协议（适配 L05B 等新机型）

## 功能

- 每 3 秒轮询小爱对话记录，按时间戳去重，自动处理增量
- 命中唤醒词（默认 `请`、`你`，可配）后调用大模型（任何 OpenAI 兼容接口，示例为 DeepSeek）
- 回复前缀可通过 `MIGPT_AI_PREFIX` 自定义
- 系统提示词自动附带「不超过100字」限制（可关/可改）
- TTS 三级回退：MIoT `play-text` → `execute-text-directive` → MiNA TTS
- 长文本按句切分播放（每句 ≤120 字，句间延时按字数动态计算）
- 管理面板：对话记录、阶段状态（收到/钩子/AI/TTS）、TTS 日志、手动播放、调试信息
- `passToken` 可在面板内热更新；登录后小米轮换的新 token 会自动写回 `.env`
- 会话健康检查（默认每 2 分钟），失败自动重试登录（10 分钟起指数退避到 1 小时）

## 工作流程

```
小爱音箱对话记录（每 3s 轮询）
        │ 去重 / 只取小爱已用 TTS 或 LLM 单独回答过的消息
        ▼
   命中唤醒词？ ── 否 ──▶ 忽略
        │ 是
        ▼
   大模型 API（OpenAI 兼容）→ 加前缀
        │
        ▼
   TTS：MIoT play-text → directive → MiNA TTS（长文本分句）
        │
        ▼
   阶段日志 / 对话落盘 → 管理面板展示
```

## 快速开始

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

cp .env.example .env
# 编辑 .env：小米账号、passToken / 密码、音箱名称、大模型 API Key

.venv/bin/python run.py
```

默认监听 `127.0.0.1:8005`，浏览器打开 `http://127.0.0.1:8005/` 即是管理面板。

### 获取小米 passToken

- `MIGPT_USER_ID` 是小米账号的数字 ID；
- 有 `MIGPT_PASS_TOKEN`（形如 `V1:...`）时优先使用；没有时可以留空并填 `MIGPT_PASSWORD`，首次登录后会自动把轮换后的 passToken 写回 `.env`；
- token 过期时可以在面板顶部直接粘贴新的 passToken，无需重启。

## systemd 部署

```bash
cp deploy/migpt-py.service /etc/systemd/system/migpt-py.service
# 按实际目录修改 unit 里的 WorkingDirectory / ExecStart
systemctl daemon-reload
systemctl enable --now migpt-py
systemctl status migpt-py
journalctl -u migpt-py -f
```

## nginx 子路径（可选）

```nginx
location = /migpt { return 301 /migpt/; }
location /migpt/ {
    proxy_pass http://127.0.0.1:8005/;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-Prefix /migpt;
}
```

面板内所有请求都用相对路径，根路径或任意子路径都能正常工作，不需要 `sub_filter`。
如果面板暴露在公网，请务必设置 `MIGPT_ADMIN_TOKEN` 或套一层访问认证。

## 配置项

全部配置见 `.env.example`（`MIGPT_` 前缀）：

| 键 | 说明 | 默认 |
|---|---|---|
| `MIGPT_USER_ID` | 小米账号数字 ID | — |
| `MIGPT_PASSWORD` | 小米账号密码（可选，passToken 优先） | 空 |
| `MIGPT_PASS_TOKEN` | 小米 passToken | 空 |
| `MIGPT_SPEAKER_DID` | 音箱在米家里的名称（支持模糊匹配） | `小爱音箱Play` |
| `MIGPT_OPENAI_BASE_URL` | 大模型 OpenAI 兼容地址 | `https://api.deepseek.com` |
| `MIGPT_OPENAI_API_KEY` | 大模型 API Key | — |
| `MIGPT_OPENAI_MODEL` | 模型名 | `deepseek-chat` |
| `MIGPT_AI_PREFIX` | 回复前缀（留空则不加） | `让我来告诉你吧。` |
| `MIGPT_SYSTEM_PROMPT` | 系统提示词 | 见 `.env.example` |
| `MIGPT_CALL_AI_KEYWORDS` | 触发 AI 的前缀，逗号分隔 | `请,你` |
| `MIGPT_HISTORY_MAX_LENGTH` | 对话上下文最多保留条数 | `10` |
| `MIGPT_HOST` / `MIGPT_PORT` | 监听地址 / 端口 | `127.0.0.1` / `8005` |
| `MIGPT_ADMIN_TOKEN` | 设置后写操作需请求头 `X-Admin-Token` | 空 |
| `MIGPT_DRY_RUN` | `true` 时只记录不真正发声 | `false` |
| `MIGPT_POLL_INTERVAL_SECONDS` | 对话轮询间隔 | `3` |
| `MIGPT_SESSION_CHECK_SECONDS` | 会话健康检查间隔 | `120` |
| `MIGPT_TTS_MAX_CHUNK` / `_MIN_CHUNK` / `_CHAR_DELAY_MS` | 分句与句间延时 | `120` / `8` / `220` |

## 管理面板与接口

| 路径 | 说明 |
|---|---|
| `GET /` | 管理面板（对话记录、阶段日志、TTS 日志、手动播放、token 更新） |
| `GET /api/healthz` | 存活检查 |
| `GET /api/history` | 对话 + 阶段日志 + 会话状态 |
| `GET /api/debug` | 设备/会话/音量调试信息 |
| `POST /api/say` | 用 TTS 播放一段文字（写操作） |
| `POST /api/say-miot` | 单发 MIoT play-text / directive（写操作） |
| `POST /api/token` | 热更新 passToken（写操作） |

写操作在设置 `MIGPT_ADMIN_TOKEN` 后需要 `X-Admin-Token` 请求头。

## 目录与数据

```
data/                       # 运行时数据（.gitignore）
  .history.jsonl            # 阶段日志
  .dialogues.jsonl          # 对话记录
  .mi.token                 # 小米登录缓存（0600）
logs/migpt.log              # 按天轮转，保留 14 天
```

## 开发与测试

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest -q

# 冒烟（不出声）
.venv/bin/python scripts/smoke.py login
.venv/bin/python scripts/smoke.py conversations
.venv/bin/python scripts/smoke.py volume
.venv/bin/python scripts/smoke.py ai "请问今天星期几"

# 发声测试（需显式加 --yes）
.venv/bin/python scripts/smoke.py tts "你好，这是测试。" --yes
```

> 同一小米账号不要同时运行多个实例，否则 MIoT 会返回 `client withdraw`。

## 从 migpt-next（Node/Docker 版）迁移

如果之前用 Docker 版跑过，旧数据在容器 `/app/data`，可以拷出来继续用：

```bash
docker stop <容器名>
mkdir -p data
docker cp <容器名>:/app/data/. ./data/
```

然后按 `.env.example` 填写配置，启动本服务即可。

## 已知限制

- 使用的是小米账号的非官方接口 / MIoT 协议，属于逆向实现，小米调整接口后可能需要适配
- 目前主要在 L05B（小爱音箱 Play）上验证；其他机型可以尝试，TTS 回退链会自动降级
- 默认就能发声的 MIoT play-text 需要固件支持，不支持的设备会走后续回退


## Contributors / 致谢

- [@zxc67373](https://github.com/zxc67373)：作者 / 维护者
- **Claude (Anthropic)**：AI 协作（架构、代码、测试、文档）
- **DeepSeek**：项目默认对话大模型（DeepSeek API）

详见 [CONTRIBUTORS.md](CONTRIBUTORS.md)。

## 免责声明

本项目为非盈利开源项目，仅用于个人学习与自用，与小米集团无任何关联。请遵守相关账号与服务的使用条款。
