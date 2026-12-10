# gm_server.py
# The game master (GM). Primary run on the laptop, backup run on the desktop.
#
# One turn:
#   1. ask engine: was this request already done? (Lookup)
#   2. LLM turn the player text into a command
#   3. engine check the command and save the turn (ApplyAction)
#   4. LLM write the story text, validator check it, engine save it
#   5. answer the player
#
# The GM don't keep anything important. state and story are in the engine,
# so the backup can just continue from the engine checkpoint.
# The backup wait. When it get the first request, it means the players
# gave up on the primary, so the backup take over (new epoch).
#
# For the experiment we can break the GM on purpose:
#   --crash-on N --crash-point before_commit | after_commit | hang
#   --crash-action attack   (only count attack turns)
#
# run (laptop):
#   python gm_server.py --gm-id gm-primary --role primary --port 50052
#       --engine <desktop-ip>:50051 --llm-url http://127.0.0.1:8080

import argparse
import json
import os
import threading
import time
from concurrent import futures

import grpc

import game_pb2 as pb
import game_pb2_grpc as rpc
import validator
from llm_client import HttpLLM, MockLLM


class GameMasterService(rpc.GameMasterServicer):
    def __init__(self, args, llm):
        self.args = args
        self.llm = llm
        self.lock = threading.Lock()  # only one turn at the same time
        self.engine = rpc.EngineStub(grpc.insecure_channel(args.engine))
        self.active = False
        self.epoch = 0
        self.history = []             # last story texts, so the LLM know the story
        self.count = 0                # counter for --crash-on
        if args.role == "primary":
            self.take_over()

    def log(self, msg):
        print(f"[{self.args.gm_id}] {msg}", flush=True)

    def take_over(self):
        # become the active GM: get a new epoch and load the last checkpoint
        reply = self.engine.RegisterGM(pb.RegisterRequest(gm_id=self.args.gm_id), timeout=10)
        self.epoch = reply.epoch
        self.history = list(reply.recent_narrations)
        self.active = True
        self.log(f"ACTIVE with epoch {self.epoch}, continue from turn {reply.turn}")

    def maybe_fail(self, point):
        a = self.args
        if a.crash_on > 0 and a.crash_on == self.count and a.crash_point == point:
            if point == "hang":
                self.log(f"INJECTED HANG for {a.hang_seconds}s")
                time.sleep(a.hang_seconds)
            else:
                self.log(f"INJECTED CRASH at {point} (request #{self.count})")
                os._exit(1)  # stop the process right now, no cleanup, no answer

    def narrate(self, result, request_id):
        state = json.loads(result.state_json)
        events = json.loads(result.events_json)
        text = self.llm.narrate(self.history, result.message)
        first = validator.check(text, state, events)
        final = first
        regenerated = False
        fallback = False
        if first:
            # the text is wrong. try one more time and tell the LLM the problem
            self.log(f"validator rejected text: {first}")
            regenerated = True
            text = self.llm.narrate(self.history, result.message, feedback="; ".join(first))
            final = validator.check(text, state, events)
            if final:
                # still wrong, so we just use the facts from the engine
                self.log(f"still wrong {final}, use the facts text")
                text = result.message
                fallback = True
                final = []
        self.engine.RecordNarration(pb.NarrationRecord(
            epoch=self.epoch, turn=result.turn, request_id=request_id, text=text,
            gm_id=self.args.gm_id, contradictions_first=len(first),
            contradictions_final=len(final), regenerated=regenerated, fallback=fallback),
            timeout=10)
        self.history = (self.history + [text])[-5:]
        return text

    def SubmitAction(self, request, context):
        with self.lock:
            if not context.is_active():
                self.log(f"{request.request_id}: the player is gone, skip this old request")
                context.abort(grpc.StatusCode.CANCELLED, "the player is gone")
            try:
                return self.handle(request)
            except grpc.RpcError as e:
                if e.code() == grpc.StatusCode.FAILED_PRECONDITION:
                    # engine said our epoch is old, another GM is active now
                    self.active = False
                    self.log(f"I was fenced ({e.details()}), stop being active")
                    context.abort(grpc.StatusCode.UNAVAILABLE, "GM was replaced, try the other GM")
                context.abort(grpc.StatusCode.UNAVAILABLE, f"engine error: {e.code()}")

    def handle(self, request):
        if not self.active:
            self.take_over()
        rid = request.request_id

        # 1. already done before? then only send the old answer again
        look = self.engine.Lookup(pb.LookupRequest(request_id=rid), timeout=10)
        if look.found:
            self.log(f"{rid} was already done as turn {look.result.turn}, send it again")
            narration = look.narration or self.narrate(look.result, rid)
            return pb.ActionReply(status="OK", turn=look.result.turn, narration=narration,
                                  duplicate=True, served_by=self.args.gm_id)

        # 2. LLM make the command
        command = self.llm.parse(request.text)
        if command is None:
            return pb.ActionReply(status="INVALID", narration="The GM did not understand.",
                                  served_by=self.args.gm_id)

        # count turns for --crash-on (after_commit only count turns that really happened)
        match = self.args.crash_action in ("any", command.get("action"))
        if match and self.args.crash_point != "after_commit":
            self.count += 1

        # 3. engine decide and save
        self.maybe_fail("before_commit")
        self.maybe_fail("hang")
        result = self.engine.ApplyAction(pb.ApplyRequest(
            epoch=self.epoch, request_id=rid, player_id=request.player_id,
            command_json=json.dumps(command)), timeout=10)
        if match and self.args.crash_point == "after_commit" and result.ok:
            self.count += 1
        self.maybe_fail("after_commit")  # turn is saved but player get no answer
        if not result.ok:
            return pb.ActionReply(status="REJECTED", narration=result.message,
                                  served_by=self.args.gm_id)

        # 4. story text, then answer
        narration = self.narrate(result, rid)
        self.log(f"turn {result.turn} ({rid}): {narration}")
        return pb.ActionReply(status="OK", turn=result.turn, narration=narration,
                              duplicate=result.duplicate, served_by=self.args.gm_id)

    def Ping(self, request, context):
        return pb.PingReply(gm_id=self.args.gm_id, active=self.active, epoch=self.epoch)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gm-id", default="gm-primary")
    ap.add_argument("--role", choices=["primary", "backup"], default="primary")
    ap.add_argument("--port", type=int, default=50052)
    ap.add_argument("--engine", default="127.0.0.1:50051")
    ap.add_argument("--llm", choices=["http", "mock"], default="http")
    ap.add_argument("--llm-url", default="http://127.0.0.1:8080")
    ap.add_argument("--model", default="qwen3-14b")
    ap.add_argument("--llm-key", default=os.environ.get("LLM_API_KEY", ""))
    ap.add_argument("--llm-seed", type=int, default=42)
    ap.add_argument("--mock-lie-rate", type=float, default=0.0)
    ap.add_argument("--crash-on", type=int, default=0, help="0 = never crash")
    ap.add_argument("--crash-point", choices=["before_commit", "after_commit", "hang"],
                    default="after_commit")
    ap.add_argument("--crash-action", default="any", help="for example attack")
    ap.add_argument("--hang-seconds", type=float, default=60)
    args = ap.parse_args()

    if args.llm == "mock":
        llm = MockLLM(lie_rate=args.mock_lie_rate, seed=args.llm_seed)
    else:
        llm = HttpLLM(args.llm_url, args.model, seed=args.llm_seed, api_key=args.llm_key or None)

    service = GameMasterService(args, llm)
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=16))
    rpc.add_GameMasterServicer_to_server(service, server)
    server.add_insecure_port(f"0.0.0.0:{args.port}")
    server.start()
    service.log(f"listening on {args.port} as {args.role}")
    server.wait_for_termination()


if __name__ == "__main__":
    main()
