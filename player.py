# player.py
# A bot player. We run one process for each player.
#
# Every action has a request_id like "p1-3" (player p1, action number 3).
# If we retry, we use the SAME request_id. This way the engine know it's a retry.
#
# Failover: the player know both GM addresses. If the call fail
# (UNAVAILABLE = GM is dead, DEADLINE_EXCEEDED = GM too slow)
# we go to the other GM and send the same request again.
#
# run: python player.py --id p1 --engine <desktop>:50051
#          --gms <laptop>:50052,<desktop>:50053 --actions 10 --log runs/demo/p1.csv

import argparse
import collections
import csv
import json
import random
import time

import grpc

import game_pb2 as pb
import game_pb2_grpc as rpc
from game_rules import MAP

TEMPLATES = {
    "attack": ["I attack the {t} with all my strength", "I swing my weapon at the {t}",
               "Strike the {t}!", "I fight the {t}"],
    "move": ["I walk to the {t}", "Let's go to the {t}", "I head towards the {t}"],
    "take": ["I pick up the {t}", "I grab the {t} from the floor"],
    "use": ["I drink my potion", "I use a potion to heal"],
}


def next_room(start, goal):
    # find the path on the map (BFS) and return the first room to go
    prev = {start: None}
    queue = collections.deque([start])
    while queue:
        room = queue.popleft()
        for nxt in MAP[room]:
            if nxt not in prev:
                prev[nxt] = room
                queue.append(nxt)
    step = goal
    while prev[step] != start:
        step = prev[step]
    return step


def choose(state, me_id, rng):
    # very simple bot. it return a sentence, not a command (the LLM must parse it)
    me = state["players"][me_id]
    here = me["room"]
    if me["hp"] <= 8 and "potion" in me["items"]:
        kind, target = "use", "potion"
    else:
        alive_here = [n for n, m in state["monsters"].items() if m["room"] == here and m["hp"] > 0]
        if alive_here:
            kind, target = "attack", alive_here[0]
        elif me_id == "p2" and state["room_items"]["armory"] and here == "armory":
            kind, target = "take", state["room_items"]["armory"][0]
        else:
            if me_id == "p2" and state["room_items"]["armory"]:
                goal = "armory"  # p2 go get the sword first
            else:
                goal = next((m["room"] for m in state["monsters"].values() if m["hp"] > 0), here)
            if goal == here:
                return "I look around"
            kind, target = "move", next_room(here, goal)
    return rng.choice(TEMPLATES[kind]).format(t=target)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", required=True)
    ap.add_argument("--engine", default="127.0.0.1:50051")
    ap.add_argument("--gms", default="127.0.0.1:50052,127.0.0.1:50053")
    ap.add_argument("--actions", type=int, default=10)
    ap.add_argument("--timeout", type=float, default=120, help="seconds for one try")
    ap.add_argument("--max-attempts", type=int, default=6)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--log", default=None)
    ap.add_argument("--human", action="store_true", help="play as a human")
    args = ap.parse_args()

    rng = random.Random(f"{args.seed}:{args.id}")
    engine = rpc.EngineStub(grpc.insecure_channel(args.engine))
    gms = [rpc.GameMasterStub(grpc.insecure_channel(a)) for a in args.gms.split(",")]
    current = 0  # which GM we use now
    rows = []

    for seq in range(1, args.actions + 1):
        st = engine.GetState(pb.Empty(), timeout=10)
        state = json.loads(st.state_json)
        if st.game_over or state["players"][args.id]["hp"] <= 0:
            print(f"[{args.id}] game over or dead, stop")
            break
        if args.human:
            me = state["players"][args.id]
            here = [f"{name} {m['hp']}/{m['max_hp']} HP" for name, m in state["monsters"].items() if m["room"] == me["room"]]
            print(f"\n[{args.id}] HP {me['hp']}, Room {me['room']}, Items {me['items']}, Monsters {here}")
            text = input("What do you do? ")
        else:
            text = choose(state, args.id, rng)
        rid = f"{args.id}-{seq}"
        start = time.time()
        reply = None
        attempts = 0
        errors = []
        while attempts < args.max_attempts:
            attempts += 1
            try:
                reply = gms[current].SubmitAction(
                    pb.ActionRequest(request_id=rid, player_id=args.id, text=text),
                    timeout=args.timeout)
                break
            except grpc.RpcError as e:
                errors.append(f"gm{current}:{e.code().name}")
                print(f"[{args.id}] {rid} failed on GM {current} ({e.code().name}), try other GM")
                current = (current + 1) % len(gms)
                time.sleep(0.5 * attempts)  # wait a bit more every time
        end = time.time()

        row = {"player": args.id, "request_id": rid, "text": text,
               "start": round(start, 3), "end": round(end, 3),
               "latency_ms": round((end - start) * 1000, 1), "attempts": attempts,
               "status": reply.status if reply else "LOST",
               "turn": reply.turn if reply else 0,
               "duplicate": reply.duplicate if reply else False,
               "served_by": reply.served_by if reply else "",
               "errors": "|".join(errors)}
        rows.append(row)
        print(f"[{args.id}] {rid} '{text}' -> {row['status']} turn={row['turn']} "
              f"({row['latency_ms']} ms, {attempts} try)\n    "
              f"{reply.narration if reply else ''}", flush=True)
        time.sleep(rng.uniform(0.1, 0.4))  # small pause like a real player

    if args.log and rows:
        with open(args.log, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)


if __name__ == "__main__":
    main()
