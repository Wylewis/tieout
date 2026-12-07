"""The question-answering agent: a model with the SEC tools, then a deterministic tie-out.

Needs the agent extra (`uv sync --extra agent`); the rest of TieOut does not.
"""

import os

# pydantic-ai prints a promotional banner on first use; a CLI answer should not carry it.
os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
