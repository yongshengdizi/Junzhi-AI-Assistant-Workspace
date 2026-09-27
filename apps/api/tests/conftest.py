"""测试公共配置：使用独立 SQLite + 独立文件白名单目录，避免污染真实环境。"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_TEST_DATA = os.path.join(_TEST_DIR, "test_data")

os.environ.setdefault("DATABASE_URL", "sqlite:///./test_vidu.db")
os.environ.setdefault("FILE_ROOT", _TEST_DATA)
# 测试环境把文件白名单收敛到 test_data，避免误触真实个人目录
os.environ.setdefault("FS_WORKDIRS", _TEST_DATA)
os.environ.setdefault("ENABLE_DEMO_MODE", "true")
os.environ.setdefault("LLM_PROVIDER", "mock")
# 测试中让 Level 2 工具免确认，便于验证工具本体逻辑
os.environ.setdefault("MCP_AUTO_APPROVE", "true")

# 🔴 关键：必须显式关掉模型网关。
# config.py 会 load_dotenv(override=False)，若这里不先占位，apps/api/.env 里的
# AI_ENABLED=true + 真实网关地址会被加载进来，导致单测真的发起网络请求。
os.environ.setdefault("AI_ENABLED", "false")
os.environ.setdefault("AI_API_KEY", "")
os.environ.setdefault("AI_MODEL", "auto/best-chat")

os.makedirs(_TEST_DATA, exist_ok=True)
_welcome = os.path.join(_TEST_DATA, "welcome.txt")
if not os.path.exists(_welcome):
    with open(_welcome, "w", encoding="utf-8") as f:
        f.write("欢迎使用君芷 AI 助手\n这是一个示例文件，用于演示文件读取工具。\n")
_sample = os.path.join(_TEST_DATA, "notes.md")
if not os.path.exists(_sample):
    with open(_sample, "w", encoding="utf-8") as f:
        f.write("# 测试笔记\n\n- 君芷可以处理电脑文件\n- 支持关键词内容检索\n")

from app.db import init_db  # noqa: E402

init_db()
