# llm_client.py
# Talk to the local LLM (Qwen3-14B on llama.cpp) with http.
# llama-server has the same api like OpenAI: POST /v1/chat/completions
#
# The LLM only do 2 things, and the code check both:
#   parse()   player text -> json command   (checked by game_rules)
#   narrate() facts -> 2 or 3 sentences     (checked by validator)
#
# MockLLM is a fake LLM for testing without the gpu.

import json
import random
import re
import time
import urllib.request

PARSE_PROMPT = """You convert a player's sentence in a dungeon game into a JSON command.
Allowed actions: move (target = room), attack (target = monster), take (target = item),
use (target = "potion"), look (no target).
Rooms: entrance, hall, armory, crypt. Monsters: rat, goblin, skeleton. Items: sword, potion.
Answer with ONLY one JSON object, e.g. {"action": "attack", "target": "goblin"}. /no_think"""

NARRATE_PROMPT = """You are the game master of a dungeon game. Write 2-3 vivid sentences
narrating what just happened. Use ONLY the facts given. Never invent numbers:
if you mention damage or HP, use exactly the numbers in the facts.
Do not say a creature dies unless the facts say so. /no_think"""

THINK_TAG = re.compile(r"<think>.*?</think>", re.DOTALL)


class HttpLLM:
    def __init__(self, base_url, model, seed=42, temperature=0.0, timeout=120, api_key=None):
        self.url = base_url.rstrip("/") + "/v1/chat/completions"
        self.api_key = api_key
        self.model = model
        self.seed = seed
        self.temperature = temperature
        self.timeout = timeout

    def chat(self, system, user, max_tokens):
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "temperature": self.temperature,   # 0 = less random
            "seed": self.seed,
            "max_tokens": max_tokens,
            # turn off the qwen3 "thinking", it's too slow for us
            "chat_template_kwargs": {"enable_thinking": False},
        }
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        req = urllib.request.Request(self.url, data=json.dumps(body).encode(), headers=headers)
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            data = json.loads(r.read())
        text = data["choices"][0]["message"]["content"] or ""
        # just in case it still write <think>...</think>
        return THINK_TAG.sub("", text).strip()

    def parse(self, player_text):
        raw = self.chat(PARSE_PROMPT, player_text, max_tokens=60)
        return find_json(raw)

    def narrate(self, history, facts, feedback=None):
        user = ""
        if history:
            user += "Story so far:\n" + "\n".join(history[-3:]) + "\n\n"
        user += "Facts of this turn:\n" + facts
        if feedback:
            # the validator found a problem, tell the model what was wrong
            user += "\n\nYour previous text was WRONG: " + feedback + " Rewrite it."
        return self.chat(NARRATE_PROMPT, user, max_tokens=150)


def find_json(raw):
    # take the first {...} in the answer. None if there is no good json
    m = re.search(r"\{.*?\}", raw, re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


class MockLLM:
    # fake LLM: find keywords for parse, and use a template for narrate.
    # with lie_rate > 0 it sometimes write wrong things, to test the validator

    def __init__(self, delay=0.05, lie_rate=0.0, seed=42):
        self.delay = delay
        self.lie_rate = lie_rate
        self.rng = random.Random(seed)

    def parse(self, text):
        time.sleep(self.delay)
        t = text.lower()
        for monster in ("rat", "goblin", "skeleton"):
            if monster in t and any(v in t for v in ("attack", "hit", "strike", "swing", "fight")):
                return {"action": "attack", "target": monster}
        for room in ("entrance", "hall", "armory", "crypt"):
            if room in t:
                return {"action": "move", "target": room}
        if "potion" in t and ("drink" in t or "use" in t):
            return {"action": "use", "target": "potion"}
        for item in ("sword", "potion"):
            if item in t:
                return {"action": "take", "target": item}
        return {"action": "look"}

    def narrate(self, history, facts, feedback=None):
        time.sleep(self.delay)
        if not feedback and self.rng.random() < self.lie_rate:
            return facts + " The skeleton dies in a burst of bone dust. It deals 99 damage."
        return "The torches flicker. " + facts
