# validator.py
# Check with normal code if the narration say something wrong about the state.
# We don't trust the LLM, so we check it.
#
# rules:
#   R1: text say "X dies" (or slain, killed...) but X still have HP
#   R2: X was already dead before this turn, but in the text X attacks
#   R3: "<n> damage" but n is not a damage of this turn
#   R4: "<n> HP" or "HP ... <a>/<b>" with a number that is not in the state
#   R5: text talk about an attack, but nobody attacked in this turn
#
# Limit: it only find these kind of mistakes, not all mistakes.

import re

DEATH_WORDS = r"(dies|died|dead|slain|killed|defeated|destroyed|perishes)"
KILL_WORDS = r"(slays|slew|kills|killed|defeats|defeated|destroys)"
ACT_WORDS = r"(attacks|strikes|hits|lunges|swings|bites|claws)"
ATTACK_WORDS = r"\b(damage|struck|strikes|strike|wounded|wounds)\b"

DAMAGE_NUM = re.compile(r"\b(\d+)\s*(?:points? of\s*)?damage", re.I)
HP_NUM = re.compile(r"\b(\d+)\s*(?:hp|hit points|health)\b", re.I)
HP_FRACTION = re.compile(r"\b(\d+)\s*/\s*(\d+)\b")


def sentences(text):
    return [s.strip().lower() for s in re.split(r"[.!?]+", text) if s.strip()]


def check(narration, state, events):
    # return a list of problems. empty list = ok
    problems = []
    hp_now = {}
    for name, m in state["monsters"].items():
        hp_now[name] = m["hp"]
    for name, p in state["players"].items():
        hp_now[name] = p["hp"]
    died_now = {e["who"] for e in events if e["type"] == "death"}
    dead_before = {n for n, hp in hp_now.items() if hp <= 0} - died_now

    for sent in sentences(narration):
        for name, hp in hp_now.items():
            if not re.search(rf"\b{name}\b", sent):
                continue
            # R1. the death word must be near the name, like
            # "the goblin dies" or "p1 slays the goblin"
            near = (rf"\b{name}\b(\W+\w+){{0,3}}?\W+{DEATH_WORDS}\b|"
                    rf"\b{KILL_WORDS}\b(\W+\w+){{0,2}}?\W+{name}\b")
            if hp > 0 and re.search(near, sent) and not re.search(r"\b(nearly|almost)\b", sent):
                problems.append(f"says {name} died but {name} has {hp} HP")
            # R2
            if name in dead_before and re.search(rf"\b{name}\b\s+\w*\s*{ACT_WORDS}", sent):
                problems.append(f"{name} is already dead but acts")

    damages = {e["amount"] for e in events if e["type"] == "damage"}
    heals = {e["amount"] for e in events if e["type"] == "heal"}
    max_hps = {20} | {m["max_hp"] for m in state["monsters"].values()}
    hps = set(hp_now.values())

    # R3. damage numbers must be the damage of this turn
    for n in DAMAGE_NUM.findall(narration):
        if int(n) not in damages:
            problems.append(f"says {n} damage, but damage this turn is {sorted(damages) or 'none'}")

    # R4. hp numbers must be a real hp now, a heal amount, or a max hp
    for n in HP_NUM.findall(narration):
        if int(n) not in hps | heals | max_hps:
            problems.append(f"says {n} HP, but nobody has {n} HP")
    for a, b in HP_FRACTION.findall(narration):
        if int(a) not in hps or int(b) not in max_hps:
            problems.append(f"says {a}/{b} HP, but that is not in the state")

    # R5. no attack this turn, but the text describe one
    if not damages and re.search(ATTACK_WORDS, narration.lower()):
        problems.append("describes an attack, but there was no attack this turn")
    return problems
