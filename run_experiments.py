# run_experiments.py
# Run every test condition N times and keep all the logs.
#
# Run it on the desktop. It start the engine, the backup GM and 3 players here.
# The primary GM is started on the laptop with launcher.py
# (or here too with --local, for testing on one pc).
#
# Conditions:
#   A_baseline      dedup on,  no failure
#   B_naive_crash   dedup OFF, primary crash just AFTER it save an attack turn
#   C_dedup_crash   dedup on,  same crash
#   D_dedup_before  dedup on,  primary crash just BEFORE it save an attack turn
#   E_fencing_hang  dedup OFF, primary hang, player go to backup,
#                   then primary wake up and try to write with old epoch
#
# two pcs:
#   python run_experiments.py --reps 5 --launcher 192.168.1.30:50060
#       --primary 192.168.1.30:50052 --engine-public 192.168.1.20:50051
#       --llm-url-primary http://127.0.0.1:8080 --llm-url-backup http://192.168.1.30:8080
# one pc, fake LLM:
#   python run_experiments.py --local --mock --reps 2 --actions 6 --timeout 5

import argparse
import os
import shutil
import subprocess
import sys
import time

import grpc

import game_pb2 as pb
import game_pb2_grpc as rpc

HERE = os.path.dirname(os.path.abspath(__file__))
PY = [sys.executable, "-u"]

CRASH_AFTER = ["--crash-on", "4", "--crash-point", "after_commit", "--crash-action", "attack"]
CRASH_BEFORE = ["--crash-on", "4", "--crash-point", "before_commit", "--crash-action", "attack"]
HANG = ["--crash-on", "4", "--crash-point", "hang", "--crash-action", "attack"]

CONDITIONS = {
    "A_baseline":     {"dedup": True,  "fail": []},
    "B_naive_crash":  {"dedup": False, "fail": CRASH_AFTER},
    "C_dedup_crash":  {"dedup": True,  "fail": CRASH_AFTER},
    "D_dedup_before": {"dedup": True,  "fail": CRASH_BEFORE},
    "E_fencing_hang": {"dedup": False, "fail": HANG},
    # same as E, but run with the new gm_server.py (skip requests when the player is gone)
    "F_fencing_fixed": {"dedup": False, "fail": HANG},
}


def wait_for(check, what, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if check():
                return
        except grpc.RpcError:
            pass
        time.sleep(0.3)
    raise RuntimeError(f"waited too long for {what}")


def run_once(args, name, cond, rep):
    out = os.path.join(HERE, "runs", name, f"rep{rep}")
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    procs = []

    def start(cmd, log_name):
        log = open(os.path.join(out, log_name), "w")
        p = subprocess.Popen(PY + cmd, cwd=HERE, stdout=log, stderr=subprocess.STDOUT)
        procs.append(p)
        return p

    if args.mock:
        llm = ["--llm", "mock"]
    else:
        llm = ["--llm", "http", "--model", args.model]
    # the hang is a bit longer than the player timeout,
    # so the player already went to the backup when the primary wake up
    hang = ["--hang-seconds", str(args.timeout + 3)]

    # 1. engine. new state every run, the rep number is the dice seed
    eng = ["engine_server.py", "--data", out, "--seed", str(rep)]
    if not cond["dedup"]:
        eng.append("--no-dedup")
    start(eng, "engine.log")
    engine = rpc.EngineStub(grpc.insecure_channel("127.0.0.1:50051"))
    wait_for(lambda: engine.GetState(pb.Empty(), timeout=1), "engine")

    # 2. primary GM (laptop with launcher, or here)
    primary = ["--gm-id", "gm-primary", "--role", "primary", "--port", "50052",
               "--engine", args.engine_public, *llm, *hang, *cond["fail"]]
    if not args.mock:
        primary += ["--llm-url", args.llm_url_primary]
    launcher = None
    if args.local:
        start(["gm_server.py", *primary], "gm_primary.log")
    else:
        launcher = rpc.LauncherStub(grpc.insecure_channel(args.launcher))
        launcher.StartGM(pb.StartRequest(args=primary,
                                         log_file=f"runs/{name}/rep{rep}/gm_primary.log"), timeout=10)
    wait_for(lambda: engine.GetState(pb.Empty(), timeout=1).epoch >= 1, "primary GM")

    # 3. backup GM (desktop). it wait until a player come to it
    backup = ["gm_server.py", "--gm-id", "gm-backup", "--role", "backup", "--port", "50053",
              "--engine", "127.0.0.1:50051", *llm]
    if not args.mock:
        backup += ["--llm-url", args.llm_url_backup]
    start(backup, "gm_backup.log")
    backup_stub = rpc.GameMasterStub(grpc.insecure_channel("127.0.0.1:50053"))
    wait_for(lambda: backup_stub.Ping(pb.Empty(), timeout=1), "backup GM")

    # 4. three players, each one is its own process
    players = []
    for pid in ("p1", "p2", "p3"):
        players.append(start(["player.py", "--id", pid, "--engine", "127.0.0.1:50051",
                              "--gms", f"{args.primary},127.0.0.1:50053",
                              "--actions", str(args.actions), "--timeout", str(args.timeout),
                              "--seed", str(rep), "--log", os.path.join(out, f"{pid}.csv")],
                             f"{pid}.out"))
    for p in players:
        p.wait()
    if "hang" in cond["fail"]:
        time.sleep(8)  # give the primary time to wake up and try to write

    # 5. stop everything
    if launcher:
        launcher.StopGM(pb.Empty(), timeout=10)
    for p in procs:
        if p.poll() is None:
            p.kill()
            p.wait()
    print(f"  done: {out}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--conditions", default="A_baseline,B_naive_crash,C_dedup_crash,D_dedup_before,E_fencing_hang")
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--actions", type=int, default=10, help="actions for each player")
    ap.add_argument("--timeout", type=float, default=120, help="player timeout for one try (s)")
    ap.add_argument("--local", action="store_true", help="primary GM on this pc too")
    ap.add_argument("--mock", action="store_true", help="use the fake LLM")
    ap.add_argument("--launcher", default="127.0.0.1:50060")
    ap.add_argument("--primary", default="127.0.0.1:50052", help="primary GM address for players")
    ap.add_argument("--engine-public", default="127.0.0.1:50051", help="engine address for the primary GM")
    ap.add_argument("--model", default="qwen3-14b")
    ap.add_argument("--llm-url-primary", default="http://127.0.0.1:8080")
    ap.add_argument("--llm-url-backup", default="http://127.0.0.1:8080")
    args = ap.parse_args()

    for name in args.conditions.split(","):
        for rep in range(1, args.reps + 1):
            print(f"[runner] {name} rep {rep}/{args.reps}", flush=True)
            run_once(args, name, CONDITIONS[name], rep)
    print("[runner] all done, now run: python analyze.py")


if __name__ == "__main__":
    main()
