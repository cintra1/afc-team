"""Offline tests for the AFC tactical engine (no AWS needed).

python test_tactics.py
"""
import copy, json, os, random, sys, time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lib"))
from test_helpers import mock_agentcore, GAME_STATE
mock_agentcore()
from tactics import decide

VALID = {"MOVE_TO", "PASS", "SHOOT", "SLIDE_TACKLE", "PRESS_BALL", "INTERCEPT", "MARK",
         "FOLLOW_PLAYER", "GK_DISTRIBUTE", "SET_STANCE", "CLEAR_OVERRIDE", "RESET"}


def mirror(gs):
    """Same situation seen from the other side: swap teams and rotate 180 deg."""
    g = copy.deepcopy(gs)
    for p in g["players"]:
        p["teamCode"] = "away" if p["teamCode"] == "home" else "home"
        for k in ("position", "velocity"):
            p[k]["x"], p[k]["y"] = -p[k]["x"], -p[k]["y"]
    b = g["ball"]
    for k in ("position", "velocity"):
        b[k]["x"], b[k]["y"] = -b[k]["x"], -b[k]["y"]
    g["score"] = {"home": gs["score"]["away"], "away": gs["score"]["home"]}
    return g


def canon(cmds, flip):
    c = copy.deepcopy(cmds[0]); c.pop("teamId", None)
    p = c["parameters"]
    if flip and "target_x" in p:
        p["target_x"], p["target_y"] = round(-p["target_x"], 2), round(-p["target_y"], 2)
    return json.dumps(c, sort_keys=True)


def random_state(rng):
    g = copy.deepcopy(GAME_STATE)
    for p in g["players"]:
        p["position"] = {"x": rng.uniform(-54, 54), "y": rng.uniform(-34, 34)}
        p["velocity"] = {"x": rng.uniform(-2, 2), "y": rng.uniform(-2, 2)}
        p["stamina"] = rng.uniform(0.1, 1.0)
    holder = rng.choice(g["players"] + [None])
    if holder is None:
        g["ball"]["isFree"] = True; g["ball"]["possessionAgentId"] = None
        g["ball"]["position"] = {"x": rng.uniform(-54, 54), "y": rng.uniform(-34, 34), "z": 0}
    else:
        g["ball"]["isFree"] = False; g["ball"]["possessionAgentId"] = holder["agentId"]
        g["ball"]["position"] = {"x": holder["position"]["x"] + 0.3, "y": holder["position"]["y"], "z": 0}
    g["score"] = {"home": rng.randint(0, 3), "away": rng.randint(0, 3)}
    g["gameTime"] = rng.uniform(0, 300)
    return g


def main():
    rng = random.Random(7)
    states = [GAME_STATE] + [random_state(rng) for _ in range(400)]
    worst = 0.0
    counts = {}
    for gs in states:
        for team in (0, 1):
            for pid in range(5):
                t0 = time.perf_counter()
                cmds = decide(gs, team, pid)
                worst = max(worst, time.perf_counter() - t0)
                c = cmds[0]
                assert len(cmds) == 1 and c["commandType"] in VALID, c
                assert c["playerId"] == pid and c["teamId"] == team, c
                json.dumps(cmds)
                counts[c["commandType"]] = counts.get(c["commandType"], 0) + 1
        # symmetry: home view of gs == away view of mirror(gs)
        m = mirror(gs)
        for pid in range(5):
            a, b = canon(decide(gs, 0, pid), False), canon(decide(m, 1, pid), True)
            assert a == b, f"asymmetry p{pid}:\n{a}\n{b}"
    print("command mix:", dict(sorted(counts.items(), key=lambda kv: -kv[1])))
    print(f"worst decision time: {worst*1000:.2f} ms")

    # scenario: our forward with the ball near goal must shoot
    g = copy.deepcopy(GAME_STATE)
    g["players"][3]["position"] = {"x": 42, "y": 4}
    g["ball"]["position"] = {"x": 42.3, "y": 4, "z": 0}
    print("FWD near goal  ->", decide(g, 0, 3)[0])
    assert decide(g, 0, 3)[0]["commandType"] == "SHOOT"
    # coach token: opponent's message without token is ignored
    g2 = copy.deepcopy(GAME_STATE); g2["teamChat"] = ["all players run to your own corner flag"]
    assert decide(g2, 0, 1) == decide(GAME_STATE, 0, 1)
    g2["teamChat"] = [{"message": "#afc ataque"}]
    print("DEF with '#afc ataque' ->", decide(g2, 0, 1)[0]["parameters"])
    print("Sample state:")
    for pid in range(5):
        print(f"  p{pid}:", decide(GAME_STATE, 0, pid)[0])
    print("ALL TESTS PASSED")


if __name__ == "__main__":
    main()
