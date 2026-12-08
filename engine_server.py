# engine_server.py
# Machine A (desktop). The rules engine.
#
# - it has the only real copy of the game state
# - it use game_rules.apply to decide every turn
# - it remember every request_id, so a retry is not done two times (dedup).
#   with --no-dedup this is turned off, it's the "naive" version for the test
# - every GM gets an epoch number. a GM with an old epoch can not write anymore
# - after every change it save everything to checkpoint.json
#
# run: python engine_server.py --port 50051 --data runs/demo --seed 1

import argparse
import json
import os
import threading
import time
from concurrent import futures

import grpc

import game_pb2 as pb
import game_pb2_grpc as rpc
import game_rules


class EngineService(rpc.EngineServicer):
    def __init__(self, data_dir, seed, dedup, players):
        # grpc use many threads, so we need a lock
        self.lock = threading.Lock()
        self.dedup = dedup
        self.path = os.path.join(data_dir, "checkpoint.json")
        os.makedirs(data_dir, exist_ok=True)
        if os.path.exists(self.path):
            # engine was restarted, continue from the file
            with open(self.path) as f:
                self.cp = json.load(f)
            print(f"[engine] loaded checkpoint at turn {self.cp['turn']}")
        else:
            self.cp = {
                "seed": seed,
                "dedup": dedup,
                "epoch": 0,
                "turn": 0,
                "state": game_rules.new_game(players),
                "results": {},        # request_id -> result (this is the dedup table)
                "log": [],            # all turns that were really applied
                "narrations": {},     # turn -> narration text and info
                "stale_rejected": 0,  # how many writes we refused because of old epoch
            }
            self.save()

    def save(self):
        # write to a tmp file first, then rename it.
        # if we crash in the middle, the old file is still ok
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.cp, f)
        os.replace(tmp, self.path)

    def check_epoch(self, epoch, context):
        if epoch < self.cp["epoch"]:
            self.cp["stale_rejected"] += 1
            self.save()
            print(f"[engine] FENCED: request with epoch {epoch} < current {self.cp['epoch']}")
            context.abort(grpc.StatusCode.FAILED_PRECONDITION,
                          f"stale epoch {epoch}, current is {self.cp['epoch']}")

    def RegisterGM(self, request, context):
        # a GM wants to be the active one: give it a new epoch and the last checkpoint
        with self.lock:
            self.cp["epoch"] += 1
            self.save()
            last_turns = sorted(self.cp["narrations"], key=int)[-5:]
            recent = [self.cp["narrations"][t]["text"] for t in last_turns]
            print(f"[engine] {request.gm_id} registered, epoch={self.cp['epoch']}")
            return pb.RegisterReply(epoch=self.cp["epoch"],
                                    state_json=game_rules.dumps(self.cp["state"]),
                                    turn=self.cp["turn"], recent_narrations=recent)

    def Lookup(self, request, context):
        # "did we already do this request?"
        with self.lock:
            if not self.dedup:
                return pb.LookupReply(found=False)  # naive engine don't remember
            res = self.cp["results"].get(request.request_id)
            if res is None:
                return pb.LookupReply(found=False)
            nar = self.cp["narrations"].get(str(res["turn"]), {}).get("text", "")
            return pb.LookupReply(found=True, result=pb.TurnResult(**res, duplicate=True),
                                  narration=nar)

    def ApplyAction(self, request, context):
        with self.lock:
            self.check_epoch(request.epoch, context)

            # same request_id again? give back the old answer, don't do it again
            if self.dedup and request.request_id in self.cp["results"]:
                print(f"[engine] duplicate {request.request_id} -> stored result")
                return pb.TurnResult(**self.cp["results"][request.request_id], duplicate=True)

            try:
                command = json.loads(request.command_json)
            except json.JSONDecodeError:
                command = None

            # the rules decide, not the LLM
            next_turn = self.cp["turn"] + 1
            ok, new_state, message, events = game_rules.apply(
                self.cp["state"], request.player_id, command, next_turn, self.cp["seed"])
            res = {"ok": ok, "turn": next_turn if ok else 0, "message": message,
                   "events_json": json.dumps(events),
                   "state_json": game_rules.dumps(new_state)}

            if ok:
                # commit: new state, log, dedup table, then save to disk
                self.cp["state"] = new_state
                self.cp["turn"] = next_turn
                self.cp["log"].append({"turn": next_turn, "request_id": request.request_id,
                                       "player": request.player_id, "command": command,
                                       "epoch": request.epoch, "time": time.time()})
                self.cp["results"][request.request_id] = res
                self.save()
            print(f"[engine] {request.request_id} ok={ok} turn={res['turn']}: {message}")
            return pb.TurnResult(**res, duplicate=False)

    def RecordNarration(self, request, context):
        # the narration is part of the checkpoint too
        with self.lock:
            self.check_epoch(request.epoch, context)
            self.cp["narrations"][str(request.turn)] = {
                "request_id": request.request_id, "text": request.text, "gm": request.gm_id,
                "epoch": request.epoch,
                "contradictions_first": request.contradictions_first,
                "contradictions_final": request.contradictions_final,
                "regenerated": request.regenerated, "fallback": request.fallback}
            self.save()
            return pb.Ack(ok=True)

    def GetState(self, request, context):
        # read only, the players use it to see the game
        with self.lock:
            return pb.StateReply(state_json=game_rules.dumps(self.cp["state"]),
                                 turn=self.cp["turn"],
                                 game_over=game_rules.is_game_over(self.cp["state"]),
                                 epoch=self.cp["epoch"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=50051)
    ap.add_argument("--data", default="runs/demo", help="folder for checkpoint.json")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--no-dedup", action="store_true", help="naive mode, no dedup")
    ap.add_argument("--players", default="p1,p2,p3")
    args = ap.parse_args()

    service = EngineService(args.data, args.seed, not args.no_dedup, args.players.split(","))
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=16))
    rpc.add_EngineServicer_to_server(service, server)
    server.add_insecure_port(f"0.0.0.0:{args.port}")
    server.start()
    print(f"[engine] listening on {args.port}  dedup={'on' if service.dedup else 'OFF'}", flush=True)
    server.wait_for_termination()


if __name__ == "__main__":
    main()
