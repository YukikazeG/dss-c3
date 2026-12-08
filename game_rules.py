# game_rules.py
# The rules of the game. No network here, only normal functions.
# Same input always give the same output, so a turn can be replayed.
#
# Map:
#   entrance - hall - crypt
#               |
#             armory
#
# Commands (the LLM makes them, this file checks them):
#   {"action": "move",   "target": "hall"}
#   {"action": "attack", "target": "goblin"}
#   {"action": "take",   "target": "sword"}
#   {"action": "use",    "target": "potion"}
#   {"action": "look"}

import copy
import json
import random

MAX_HP = 20
POTION_HEAL = 8
ACTIONS = {"move", "attack", "take", "use", "look"}

MAP = {
    "entrance": ["hall"],
    "hall": ["entrance", "crypt", "armory"],
    "armory": ["hall"],
    "crypt": ["hall"],
}


def new_game(player_ids):
    # only dicts and lists, so we can save it as json
    return {
        "players": {
            pid: {"hp": MAX_HP, "room": "entrance", "items": ["potion"], "bonus": 0}
            for pid in player_ids
        },
        "monsters": {
            "rat":      {"hp": 4,  "max_hp": 4,  "attack": 1, "room": "entrance"},
            "goblin":   {"hp": 10, "max_hp": 10, "attack": 2, "room": "hall"},
            "skeleton": {"hp": 14, "max_hp": 14, "attack": 3, "room": "crypt"},
        },
        "room_items": {"entrance": [], "hall": [], "armory": ["sword", "potion"], "crypt": []},
    }


def is_game_over(state):
    monsters_dead = all(m["hp"] <= 0 for m in state["monsters"].values())
    players_dead = all(p["hp"] <= 0 for p in state["players"].values())
    return monsters_dead or players_dead


def dice(seed, turn):
    # the dice depend only on seed and turn number,
    # so the same turn always roll the same numbers
    return random.Random(f"{seed}:{turn}")


def check_command(command):
    # check the shape of the command. return an error text, or None if ok
    if not isinstance(command, dict):
        return "command is not an object"
    action = command.get("action")
    if action not in ACTIONS:
        return f"unknown action {action!r}"
    if action != "look" and not isinstance(command.get("target"), str):
        return "missing target"
    return None


def apply(state, player_id, command, turn, seed):
    # run one command for one player.
    # return (ok, new_state, message, events)
    # we never change the old state. if ok is False the state stay the same.
    err = check_command(command)
    if err:
        return False, state, f"Invalid command: {err}.", []
    s = copy.deepcopy(state)
    me = s["players"].get(player_id)
    if me is None:
        return False, state, f"Unknown player {player_id}.", []
    if me["hp"] <= 0:
        return False, state, f"{player_id} is dead and cannot act.", []

    action = command["action"]
    target = (command.get("target") or "").lower().strip()
    rng = dice(seed, turn)
    events = []

    if action == "look":
        here = me["room"]
        alive = [n for n, m in s["monsters"].items() if m["room"] == here and m["hp"] > 0]
        msg = (f"{player_id} looks around the {here}. Monsters: {', '.join(alive) or 'none'}. "
               f"Items: {', '.join(s['room_items'][here]) or 'none'}.")
        events.append({"type": "look", "who": player_id, "room": here})
        return True, s, msg, events

    if action == "move":
        if target not in MAP:
            return False, state, f"There is no room called {target}.", []
        if target not in MAP[me["room"]]:
            return False, state, f"{player_id} cannot reach the {target} from the {me['room']}.", []
        me["room"] = target
        events.append({"type": "move", "who": player_id, "to": target})
        return True, s, f"{player_id} moves to the {target}.", events

    if action == "take":
        items = s["room_items"][me["room"]]
        if target not in items:
            return False, state, f"There is no {target} in the {me['room']}.", []
        items.remove(target)
        me["items"].append(target)
        if target == "sword":
            me["bonus"] = 2
        events.append({"type": "take", "who": player_id, "item": target})
        return True, s, f"{player_id} takes the {target}.", events

    if action == "use":
        if target != "potion" or "potion" not in me["items"]:
            return False, state, f"{player_id} has no {target} to use.", []
        me["items"].remove("potion")
        healed = min(POTION_HEAL, MAX_HP - me["hp"])
        me["hp"] += healed
        events.append({"type": "heal", "who": player_id, "amount": healed, "hp": me["hp"]})
        return True, s, f"{player_id} drinks a potion and heals {healed} HP (now {me['hp']} HP).", events

    # attack
    mon = s["monsters"].get(target)
    if mon is None or mon["room"] != me["room"]:
        return False, state, f"There is no {target} here.", []
    if mon["hp"] <= 0:
        return False, state, f"The {target} is already dead.", []
    dmg = rng.randint(1, 6) + me["bonus"]
    mon["hp"] = max(0, mon["hp"] - dmg)
    events.append({"type": "damage", "source": player_id, "target": target,
                   "amount": dmg, "hp": mon["hp"]})
    msg = f"{player_id} hits the {target} for {dmg} damage ({target} HP {mon['hp']}/{mon['max_hp']})."
    if mon["hp"] == 0:
        events.append({"type": "death", "who": target})
        msg += f" The {target} dies."
    else:
        # monster is still alive, it hits back
        back = mon["attack"] + rng.randint(0, 1)
        me["hp"] = max(0, me["hp"] - back)
        events.append({"type": "damage", "source": target, "target": player_id,
                       "amount": back, "hp": me["hp"]})
        msg += f" The {target} hits {player_id} for {back} damage ({player_id} HP {me['hp']}/{MAX_HP})."
        if me["hp"] == 0:
            events.append({"type": "death", "who": player_id})
            msg += f" {player_id} dies."
    return True, s, msg, events


def dumps(obj):
    return json.dumps(obj, sort_keys=True)
