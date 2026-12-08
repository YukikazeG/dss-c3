# launcher.py
# Run this on the laptop. It let the desktop start and stop the primary GM,
# so we don't need to restart it by hand for every test run.
# It can only start gm_server.py. No password, so use it only at home network.
#
# run (laptop): python launcher.py --port 50060

import argparse
import os
import subprocess
import sys
from concurrent import futures

import grpc

import game_pb2 as pb
import game_pb2_grpc as rpc

HERE = os.path.dirname(os.path.abspath(__file__))


class LauncherService(rpc.LauncherServicer):
    def __init__(self):
        self.proc = None

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()
        self.proc = None

    def StartGM(self, request, context):
        self.stop()
        log_path = os.path.join(HERE, request.log_file or "gm_primary.log")
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        log = open(log_path, "w")
        cmd = [sys.executable, "-u", os.path.join(HERE, "gm_server.py"), *request.args]
        print("[launcher] start:", " ".join(cmd), flush=True)
        self.proc = subprocess.Popen(cmd, cwd=HERE, stdout=log, stderr=subprocess.STDOUT)
        return pb.Ack(ok=True)

    def StopGM(self, request, context):
        self.stop()
        return pb.Ack(ok=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=50060)
    args = ap.parse_args()
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
    rpc.add_LauncherServicer_to_server(LauncherService(), server)
    server.add_insecure_port(f"0.0.0.0:{args.port}")
    server.start()
    print(f"[launcher] listening on {args.port}", flush=True)
    server.wait_for_termination()


if __name__ == "__main__":
    main()
