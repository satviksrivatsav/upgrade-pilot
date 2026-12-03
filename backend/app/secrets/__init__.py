"""Secrets scrubbing + safe environment (Task 22).

Nothing secret is written to disk artifacts, logs, LLM prompts, or subprocess
environments. `scrub` removes secrets from text; `safe_subprocess_env` scopes
child-process env, stripping secret-named keys. Builds on `app.llm.scrub`.
"""

from app.secrets.env import safe_subprocess_env
from app.secrets.scrub import scrub

__all__ = ["safe_subprocess_env", "scrub"]
