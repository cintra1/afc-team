"""Deterministic tactical engine for Agentic Football (AFC).

Why rule-based: the agent loop calls each player every ~2 s with a 5 s timeout.
An LLM call (Nova Micro etc.) costs 0.5-3 s, so its decision is already stale
when it lands, and a bad parse wastes the tick. This engine answers in
milliseconds, never fails to parse, and all 5 agents compute the SAME
team-wide assignment from the same state, so they coordinate without talking.

Conventions
-----------
Everything is computed in a normalized frame where WE always attack +x and our
goal is at x = -55. For the AWAY team the frame is rotated 180 degrees
(x -> -x, y -> -y), which keeps "left/right" consistent for the attacker.
Outgoing coordinates are converted back.

Tune the CFG dict after watching the friendlies (11h block).
"""

from __future__ import annotations

import math
import os

# ---------------------------------------------------------------------------
# Tunables
# ---------------------------------------------------------------------------

CFG = {
    "field_x": 55.0,
    "field_y": 35.0,
    "goal_half_width": 6.0,      # unknown in the docs: adjust after watching
    "match_seconds": 300.0,      # 5-minute matches
    "shoot_range": 24.0,         # distance to goal centre to shoot
    "long_shot_range": 32.0,     # shoot from here if under pressure / chasing game
    "min_shot_x": 25.0,          # never shoot from behind this x (angle too tight)
    "pressure_radius": 5.0,      # opponent this close = carrier under pressure
    "lane_block": 2.5,           # opponent this close to a pass line blocks it
    "sprint_stamina": 0.30,      # below this, never sprint
    "press_stamina": 0.25,
    "maint_duration": 2,         # ticks for maintained commands (PRESS/INTERCEPT/MARK)
    "shot_height": "B",          # "B" low or "T" high corner
    "shot_power": 1.0,
    "dribble_step": 12.0,        # how far ahead each dribble MOVE_TO aims (~2 s of running)
    # Which side the SHOOT aim "L" refers to in our normalized frame.
    # Verify in a friendly: shoot "TL" with the GK centred and see where it goes.
    "aim_left_is_pos_y": True,
    # Secret prefix for coach messages. The opponent hears every coach
    # message too, so only messages starting with this token are obeyed.
    "coach_token": os.environ.get("COACH_TOKEN", "#afc").lower(),
}

ROLES = {0: "GK", 1: "DEF", 2: "MID", 3: "FWD_L", 4: "FWD_R"}


# ---------------------------------------------------------------------------
# Small geometry helpers
# ---------------------------------------------------------------------------

def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _d(ax, ay, bx, by):
    return math.hypot(ax - bx, ay - by)


def _seg_dist(px, py, ax, ay, bx, by):
    """Distance from point P to segment AB."""
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 < 1e-9:
        return _d(px, py, ax, ay)
    t = _clamp(((px - ax) * dx + (py - ay) * dy) / L2, 0.0, 1.0)
    return _d(px, py, ax + t * dx, ay + t * dy)


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# World model
# ---------------------------------------------------------------------------

class P:
    __slots__ = ("idx", "x", "y", "vx", "vy", "stamina", "mine")

    def __init__(self, idx, x, y, vx, vy, stamina, mine):
        self.idx, self.x, self.y = idx, x, y
        self.vx, self.vy = vx, vy
        self.stamina, self.mine = stamina, mine


def _idx_of(p: dict) -> int:
    if "agentId" in p:
        try:
            return int(str(p["agentId"]).rsplit("_", 1)[-1])
        except ValueError:
            return -1
    return int(_num(p.get("playerId"), -1))


def _is_mine(p: dict, team_id: int) -> bool:
    code = p.get("teamCode")
    if isinstance(code, str):
        return code.strip().lower() == ("home" if team_id == 0 else "away")
    return p.get("teamId") == team_id


def _stamina(v) -> float:
    s = _num(v, 1.0)
    return s / 100.0 if s > 1.5 else s   # docs say 0-100, payload shows 0-1


class World:
    def __init__(self, gs: dict, team_id: int, my_idx: int):
        self.team_id = team_id
        self.s = 1.0 if team_id == 0 else -1.0
        s = self.s
        ball = gs.get("ball") or {}
        bp = ball.get("position") or {}
        bv = ball.get("velocity") or {}
        self.bx, self.by = _num(bp.get("x")) * s, _num(bp.get("y")) * s
        self.bz = _num(bp.get("z"))
        self.bvx, self.bvy = _num(bv.get("x")) * s, _num(bv.get("y")) * s

        self.mates: dict[int, P] = {}
        self.opps: dict[int, P] = {}
        for p in gs.get("players") or []:
            pos = p.get("position") or {}
            vel = p.get("velocity") or {}
            mine = _is_mine(p, team_id)
            pl = P(_idx_of(p), _num(pos.get("x")) * s, _num(pos.get("y")) * s,
                   _num(vel.get("x")) * s, _num(vel.get("y")) * s,
                   _stamina(p.get("stamina")), mine)
            (self.mates if mine else self.opps)[pl.idx] = pl
        self.me = self.mates.get(my_idx)
        self.my_idx = my_idx

        # Possession. possessionAgentId ("agentId_N") exists once per team, so
        # disambiguate by whoever of the two is closer to the ball.
        self.holder: P | None = None
        if ball.get("isFree") is not True:
            hid = ball.get("possessionAgentId")
            cand = []
            if isinstance(hid, str):
                try:
                    n = int(hid.rsplit("_", 1)[-1])
                    cand = [pl for pl in (self.mates.get(n), self.opps.get(n)) if pl]
                except ValueError:
                    cand = []
            elif ball.get("possessionPlayerId") is not None:
                n = int(_num(ball.get("possessionPlayerId"), -1))
                t = ball.get("possessionTeamId")
                if t is None or t == team_id:
                    cand.append(self.mates.get(n))
                if t is None or t != team_id:
                    cand.append(self.opps.get(n))
                cand = [c for c in cand if c]
            if cand:
                self.holder = min(cand, key=lambda q: _d(q.x, q.y, self.bx, self.by))
        self.we_have = self.holder is not None and self.holder.mine
        self.they_have = self.holder is not None and not self.holder.mine
        self.free = self.holder is None

        score = gs.get("score") or {}
        home, away = int(_num(score.get("home"))), int(_num(score.get("away")))
        self.diff = (home - away) if team_id == 0 else (away - home)
        self.remaining = max(0.0, CFG["match_seconds"] - _num(gs.get("gameTime")))
        self.play_mode = str(gs.get("playMode") or "")
        self.mode = self._mode(gs.get("teamChat") or [])

    # -- tactical mode --------------------------------------------------------
    def _mode(self, chat) -> str:
        coach = _coach_mode(chat)
        if coach:
            return coach
        d, r = self.diff, self.remaining
        if d <= -2 or (d < 0 and r < 100):
            return "attack"
        if (d >= 2 and r < 150) or (d > 0 and r < 60):
            return "protect"
        return "normal"

    # -- queries ---------------------------------------------------------------
    def ball_ahead(self, t=0.6):
        return self.bx + self.bvx * t, self.by + self.bvy * t

    def nearest_opp(self, x, y, skip_gk=False):
        best, bd = None, 1e9
        for o in self.opps.values():
            if skip_gk and o.idx == 0:
                continue
            dd = _d(o.x, o.y, x, y)
            if dd < bd:
                best, bd = o, dd
        return best, bd

    def openness(self, x, y, cap=12.0):
        _, dd = self.nearest_opp(x, y)
        return min(dd, cap)

    def lane_clear(self, ax, ay, bx, by, margin=None):
        m = CFG["lane_block"] if margin is None else margin
        return all(_seg_dist(o.x, o.y, ax, ay, bx, by) > m for o in self.opps.values())

    def chaser_ranking(self):
        """Outfield mates ordered by how fast they reach the ball. Deterministic."""
        tx, ty = self.ball_ahead()
        def cost(p):
            c = _d(p.x, p.y, tx, ty)
            if p.stamina < CFG["press_stamina"]:
                c += 6.0
            return (c, p.idx)
        return sorted((p for p in self.mates.values() if p.idx != 0), key=cost)


def _coach_mode(chat) -> str | None:
    """Only obey messages that start with the secret token, e.g. '#afc ataque'."""
    texts = []
    for item in chat if isinstance(chat, list) else [chat]:
        if isinstance(item, str):
            texts.append(item)
        elif isinstance(item, dict):
            for k in ("message", "text", "content", "instruction", "msg"):
                if isinstance(item.get(k), str):
                    texts.append(item[k])
                    break
    tok = CFG["coach_token"]
    for t in reversed(texts):
        t = t.strip().lower()
        if not t.startswith(tok):
            continue
        body = t[len(tok):]
        if any(w in body for w in ("atk", "ataq", "attack", "tudo")):
            return "attack"
        if any(w in body for w in ("def", "segur", "protect", "fecha")):
            return "protect"
        if "press" in body:
            return "press"
        if "normal" in body:
            return None
        return None
    return None


# ---------------------------------------------------------------------------
# Command builders (convert back from normalized frame)
# ---------------------------------------------------------------------------

class Out:
    def __init__(self, w: World):
        self.w = w

    def _c(self, t, params, duration=0):
        return [{"commandType": t, "playerId": self.w.my_idx, "teamId": self.w.team_id,
                 "parameters": params, "duration": duration}]

    def move(self, x, y, sprint=False):
        s = self.w.s
        x = _clamp(x, -CFG["field_x"] + 1, CFG["field_x"] - 1)
        y = _clamp(y, -CFG["field_y"] + 1, CFG["field_y"] - 1)
        me = self.w.me
        if me and me.stamina < CFG["sprint_stamina"]:
            sprint = False
        return self._c("MOVE_TO", {"target_x": round(x * s, 2), "target_y": round(y * s, 2),
                                   "sprint": bool(sprint)})

    def pass_to(self, idx, kind):
        return self._c("PASS", {"target_player_id": int(idx), "type": kind})

    def shoot(self, aim, power):
        return self._c("SHOOT", {"aim_location": aim, "power": round(power, 2)})

    def gk_dist(self, idx, method):
        return self._c("GK_DISTRIBUTE", {"target_player_id": int(idx), "method": method})

    def press(self, intensity):
        return self._c("PRESS_BALL", {"intensity": round(intensity, 2)}, CFG["maint_duration"])

    def intercept(self, aggressive=True):
        return self._c("INTERCEPT", {"aggressive": bool(aggressive)}, CFG["maint_duration"])

    def mark(self, idx, tight=True):
        return self._c("MARK", {"target_player_id": int(idx),
                                "tightness": "TIGHT" if tight else "LOOSE"}, CFG["maint_duration"])

    def slide(self, idx):
        return self._c("SLIDE_TACKLE", {"target_player_id": int(idx), "sprint": True,
                                        "distance": 3.0})

    def stance(self, st):
        return self._c("SET_STANCE", {"stance": st})


# ---------------------------------------------------------------------------
# On-ball decisions
# ---------------------------------------------------------------------------

GOAL_X = 55.0


def _aim(w: World, me: P) -> str:
    """Aim at the corner the keeper is NOT covering (far post when centred)."""
    gk = w.opps.get(0)
    gy = gk.y if gk else 0.0
    if abs(gy) > 0.8:
        target_pos_y = gy < 0
    else:
        target_pos_y = me.y < 0          # far post
    left = target_pos_y if CFG["aim_left_is_pos_y"] else not target_pos_y
    return CFG["shot_height"] + ("L" if left else "R")


def _best_pass(w: World, me: P, allow_gk=False):
    best, best_score = None, -1e9
    for t in w.mates.values():
        if t.idx == me.idx or (t.idx == 0 and not allow_gk):
            continue
        length = _d(me.x, me.y, t.x, t.y)
        if length < 4 or length > 45:
            continue
        progress = t.x - me.x
        open_t = w.openness(t.x, t.y)
        ground_ok = w.lane_clear(me.x, me.y, t.x, t.y)
        score = 0.55 * progress + 1.0 * open_t - 0.08 * length
        if _d(t.x, t.y, GOAL_X, 0) < CFG["shoot_range"]:
            score += 8.0
        if not ground_ok:
            score -= 7.0
        if open_t < 3.0:
            score -= 10.0
        # pass type
        ahead_x, ahead_y = t.x + 7.0, t.y * 0.8
        if ground_ok and length <= 25:
            kind = "GROUND"
        elif progress > 8 and w.openness(ahead_x, ahead_y) > 6 and \
                w.lane_clear(me.x, me.y, ahead_x, ahead_y):
            kind = "THROUGH"
            score += 2.0
        else:
            kind = "AERIAL"
            score -= 2.0
        if score > best_score:
            best, best_score = (t, kind), score
    return best, best_score


def _dribble_target(w: World, me: P):
    """Pick a direction toward goal that keeps the most distance from opponents."""
    base = math.atan2(0 - me.y, GOAL_X - me.x)
    best, best_score = None, -1e9
    for deg in (-70, -45, -25, 0, 25, 45, 70):
        a = base + math.radians(deg)
        x = me.x + CFG["dribble_step"] * math.cos(a)
        y = me.y + CFG["dribble_step"] * math.sin(a)
        if abs(y) > CFG["field_y"] - 3 or x > CFG["field_x"] - 2:
            continue
        clear = w.openness(x, y, cap=10.0)
        lane = min((_seg_dist(o.x, o.y, me.x, me.y, x, y) for o in w.opps.values()), default=10)
        score = 1.0 * clear + 0.6 * min(lane, 6) + 0.35 * (x - me.x) - 0.04 * abs(deg)
        if score > best_score:
            best, best_score = (x, y), score
    return best or (me.x + 6, me.y * 0.8), best_score


def on_ball(w: World, me: P, out: Out):
    d_goal = _d(me.x, me.y, GOAL_X, 0)
    _, pressure = w.nearest_opp(me.x, me.y)
    pressed = pressure < CFG["pressure_radius"]
    shoot_range = CFG["shoot_range"] + (5 if w.mode == "attack" else 0)
    near_end = w.remaining < 8 and w.diff <= 0

    # 1) Shoot
    if me.x >= CFG["min_shot_x"] or near_end:
        power = CFG["shot_power"]
        if d_goal <= shoot_range:
            return out.shoot(_aim(w, me), power)
        if d_goal <= CFG["long_shot_range"] and (pressed or w.mode == "attack"):
            return out.shoot(_aim(w, me), power)
    if near_end and d_goal < 50:
        return out.shoot(_aim(w, me), 1.0)

    # 2) Pass or dribble
    (target, score) = _best_pass(w, me)
    (dx, dy), dscore = _dribble_target(w, me)
    if pressed:
        if target and score > -2:
            return out.pass_to(target[0].idx, target[1])
        if me.x > 10 and d_goal <= CFG["long_shot_range"] + 6:
            return out.shoot(_aim(w, me), 1.0)
        # escape
        return out.move(dx, dy, sprint=True)
    if w.mode == "protect" and target and score > 0:
        return out.pass_to(target[0].idx, target[1])   # keep the ball moving
    if target and score > dscore + 3.0:
        return out.pass_to(target[0].idx, target[1])
    return out.move(dx, dy, sprint=me.stamina > 0.45)


# ---------------------------------------------------------------------------
# Off-ball positioning
# ---------------------------------------------------------------------------

def _open_spot(w: World, ax, ay, radius=8.0, step=4.0):
    best, best_score = (ax, ay), -1e9
    n = int(radius // step)
    for i in range(-n, n + 1):
        for j in range(-n, n + 1):
            x, y = ax + i * step, ay + j * step
            if abs(x) > CFG["field_x"] - 3 or abs(y) > CFG["field_y"] - 3:
                continue
            score = w.openness(x, y) - 0.15 * _d(x, y, ax, ay)
            if not w.lane_clear(w.bx, w.by, x, y):
                score -= 5.0
            if score > best_score:
                best, best_score = (x, y), score
    return best


def _goal_side(px, py, frac):
    """Point between (px,py) and our goal centre, `frac` of the way to goal."""
    gx, gy = -CFG["field_x"], 0.0
    return px + (gx - px) * frac, py + (gy - py) * frac


def gk_logic(w: World, me: P, out: Out):
    if w.holder is me:
        # distribute: most open forward-ish teammate
        best, bs = None, -1e9
        for t in w.mates.values():
            if t.idx == 0:
                continue
            sc = w.openness(t.x, t.y) + 0.2 * (t.x - me.x)
            if not w.lane_clear(me.x, me.y, t.x, t.y):
                sc -= 6
            if sc > bs:
                best, bs = t, sc
        if best is None:
            return out.gk_dist(1, "THROW")
        far = _d(me.x, me.y, best.x, best.y) > 25
        return out.gk_dist(best.idx, "KICK" if far else "THROW")

    gx = -CFG["field_x"]
    d_ball = _d(me.x, me.y, w.bx, w.by)
    # come out for a loose ball in our box if we win the race
    if w.free and w.bx < gx + 16 and abs(w.by) < 18:
        _, opp_d = w.nearest_opp(w.bx, w.by)
        if d_ball < opp_d:
            return out.intercept(True)
    # 1v1: close the angle
    if w.they_have and w.holder and _d(w.holder.x, w.holder.y, gx, 0) < 12 and d_ball < 9:
        return out.press(1.0)
    # standard positioning on the ball-goal line
    dist_goal_ball = _d(w.bx, w.by, gx, 0)
    depth = 2.0 if dist_goal_ball > 40 else 2.0 + (40 - dist_goal_ball) * 0.08
    if w.mode == "attack" and w.bx > 10:
        depth = 8.0                                   # mild sweeper when chasing
    ang = math.atan2(w.by, w.bx - gx)
    tx = gx + depth * max(math.cos(ang), 0.3)
    ty = _clamp(depth * math.sin(ang) + w.by * 0.08, -CFG["goal_half_width"], CFG["goal_half_width"])
    return out.move(tx, ty, sprint=d_ball < 20 and _d(me.x, me.y, tx, ty) > 3)


def chaser_logic(w: World, me: P, out: Out):
    if w.they_have and w.holder:
        h = w.holder
        dh = _d(me.x, me.y, h.x, h.y)
        # last-ditch tackle in our third (no penalty kicks in this ruleset)
        if h.x < -35 and dh < 3.0 and abs(h.y) < 15:
            return out.slide(h.idx)
        inten = 1.0 if me.stamina > 0.35 else 0.6
        return out.press(inten)
    return out.intercept(True)


def def_logic(w: World, me: P, out: Out):
    if w.we_have:
        push = 12 if w.mode == "attack" else (-8 if w.mode == "protect" else 0)
        return out.move(_clamp(w.bx - 20 + push, -40, 5 + push), w.by * 0.3, sprint=False)
    # biggest threat: opponent outfield player closest to our goal
    threats = [o for o in w.opps.values() if o.idx != 0]
    if threats:
        t = min(threats, key=lambda o: _d(o.x, o.y, -CFG["field_x"], 0))
        if t.x < 5 and t is not w.holder:
            tx, ty = _goal_side(t.x, t.y, 0.18)
            tx = max(tx, -CFG["field_x"] + 5)
            return out.move(tx, ty, sprint=_d(me.x, me.y, tx, ty) > 6)
    line = -12 if w.mode == "press" else (-36 if w.mode == "protect" else -26)
    tx = _clamp(w.bx - 20, -44, line)
    return out.move(tx, w.by * 0.45, sprint=_d(me.x, me.y, tx, w.by * 0.45) > 10)


def mid_logic(w: World, me: P, out: Out):
    if w.we_have:
        side = -11 if w.by > 0 else 11
        ax = _clamp(w.bx - 4, -25, 35)
        x, y = _open_spot(w, ax, w.by + side)
        return out.move(x, y, sprint=me.stamina > 0.55 and _d(me.x, me.y, x, y) > 8)
    # screen: between ball and our goal
    frac = 0.22 if w.mode != "protect" else 0.32
    tx, ty = _goal_side(w.bx, w.by, frac)
    tx = _clamp(tx, -42, 20)
    return out.move(tx, ty, sprint=_d(me.x, me.y, tx, ty) > 8 and me.stamina > 0.4)


def fwd_logic(w: World, me: P, out: Out, ranking):
    lane_y = 11.0 if me.idx == 3 else -11.0
    if w.we_have:
        ax = _clamp(max(w.bx + 14, 18), -10, 44)
        if w.mode == "protect":
            ax = _clamp(w.bx + 8, -10, 30)
        x, y = _open_spot(w, ax, lane_y)
        return out.move(x, y, sprint=me.stamina > 0.5 and _d(me.x, me.y, x, y) > 6)
    # pressing trap: ball in the opponent's defensive third -> both forwards hunt
    if w.they_have and w.bx > 22 and me.stamina > 0.45 and w.mode != "protect":
        nearest_fwd = min((p for p in w.mates.values() if p.idx in (3, 4)),
                          key=lambda p: _d(p.x, p.y, w.bx, w.by))
        if nearest_fwd is me or w.mode in ("press", "attack"):
            return out.press(0.9)
        # cut the passing lane to their closest outlet
        outlets = [o for o in w.opps.values() if o is not w.holder]
        if outlets:
            o = min(outlets, key=lambda q: _d(q.x, q.y, w.bx, w.by))
            return out.move((o.x + w.bx) / 2, (o.y + w.by) / 2, sprint=True)
    # otherwise stay high as a counter-attack outlet
    if w.mode == "protect":
        hx = -12.0
    elif w.mode == "attack":
        hx = 15.0
    else:
        hx = 6.0 if me.idx == ranking_second_fwd(w) else 12.0
    hx = max(hx, min(w.bx - 8, 25))
    return out.move(hx, lane_y * 0.9 + w.by * 0.2, sprint=False)


def ranking_second_fwd(w: World):
    fwds = sorted((p for p in w.mates.values() if p.idx in (3, 4)),
                  key=lambda p: (_d(p.x, p.y, w.bx, w.by), p.idx))
    return fwds[0].idx if fwds else 3


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def decide(game_state: dict, team_id: int, my_idx: int) -> list[dict]:
    w = World(game_state or {}, team_id, my_idx)
    out = Out(w)
    me = w.me
    if me is None:
        return out.stance(0)

    if w.holder is me:
        return gk_logic(w, me, out) if my_idx == 0 else on_ball(w, me, out)

    if my_idx == 0:
        return gk_logic(w, me, out)

    if w.we_have:
        role = ROLES.get(my_idx, "MID")
    else:
        ranking = w.chaser_ranking()
        # exactly one chaser (two in "press" mode or when the ball is in our box)
        n_chasers = 2 if (w.mode == "press" or (w.bx < -38 and w.they_have)) else 1
        if me in ranking[:n_chasers]:
            return chaser_logic(w, me, out)
        role = ROLES.get(my_idx, "MID")

    if role == "DEF":
        return def_logic(w, me, out)
    if role == "MID":
        return mid_logic(w, me, out)
    return fwd_logic(w, me, out, None)
