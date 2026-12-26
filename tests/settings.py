"""Settings for tests: never touch the real Banco home."""

import os
import tempfile

os.environ["BANCO_HOME"] = tempfile.mkdtemp(prefix="banco-test-")
os.environ["BANCO_RETRY_SECONDS"] = "0"
os.environ["BANCO_RESUME_DELAY"] = "0"
os.environ["BANCO_CLAUDE_CLI"] = os.path.join(os.path.dirname(__file__), "fake_claude.py")

from config.settings import *  # noqa: E402, F403
