"""
AFC Tactical: FWD1 agent (player 3).

Hybrid: the LLM decides each tick using a computed recommendation from
lib/tactics.py; code takes the decisive moments (shot in range, GK with the
ball, duels) and vetoes impossible commands. See lib/hybrid.py.
"""

import os, sys; sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lib")); sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "lib"))
from _bootstrap import setup_lib_path; setup_lib_path(__file__)

import json

from bedrock_agentcore.runtime import BedrockAgentCoreApp
os.environ.setdefault("MODEL_ID", "us.amazon.nova-lite-v1:0")  # better reasoning for attack
from hybrid import play
from prompts import system_prompt

app = BedrockAgentCoreApp()

MY_PLAYER_ID = 3
POSITION_LABEL = "FWD1"
SYSTEM_PROMPT = system_prompt("FWD_L", MY_PLAYER_ID)


def _parse(payload) -> dict:
    prompt = payload.get("prompt", payload) if isinstance(payload, dict) else payload
    if isinstance(prompt, str):
        try:
            prompt = json.loads(prompt)
        except ValueError:
            return {}
    return prompt if isinstance(prompt, dict) else {}


def handle(payload) -> list:
    data = _parse(payload)
    team_id = data.get("teamId", 0)
    pid = int((data.get("myPlayers") or [MY_PLAYER_ID])[0])
    try:
        cmds, meta = play(data, MY_PLAYER_ID, POSITION_LABEL, SYSTEM_PROMPT)
        meta["cmd"] = cmds[0]["commandType"]
        app.logger.info("DECISION " + json.dumps(meta))
        return cmds
    except Exception as e:  # never freeze on the pitch
        app.logger.error(f"{POSITION_LABEL} error: {e}")
        return [{"commandType": "INTERCEPT", "playerId": pid, "teamId": team_id,
                 "parameters": {"aggressive": True}, "duration": 2}]


@app.entrypoint
async def invoke(payload, context):
    yield json.dumps(handle(payload))


if __name__ == "__main__":
    app.run()
