"""
Where things are, for the eval scripts in src/loop/evals/. Importing this also puts src/loop (the agent
modules) and src/loop/servers (the MCP servers) on sys.path, so the scripts can import them.
"""

import sys
from pathlib import Path

LOOP = Path(__file__).resolve().parents[1]  ## src/loop: the agent, and the git-ignored eval_data/ and *_results/
ROOT = LOOP.parents[1]                      ## The repo folder (llama.cpp build, logs/)

for _folder in (LOOP / "servers", LOOP):
    if str(_folder) not in sys.path:
        sys.path.insert(1, str(_folder))  ## After the script's own folder (sys.path[0])
