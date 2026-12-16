import os
import tempfile

# httpx 0.29 解析 NO_PROXY 里的 "[::1]" 会当成非法端口，测试前先归一化
for _key in ("NO_PROXY", "no_proxy"):
    os.environ[_key] = "127.0.0.1,localhost,::1"

os.environ.setdefault("MUSICDOCK_HOME", tempfile.mkdtemp(prefix="musicdock-test-home-"))
os.environ.setdefault("MUSICDOCK_MUSIC_DIR", tempfile.mkdtemp(prefix="musicdock-test-music-"))
