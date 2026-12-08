# C3 - LLM Game Master with failover

Distributed Software Systems 2026/27, University of Bologna. Challenge project C3, 1 student.

**Question:** the game master (GM) crash in the middle of a turn, and a backup GM continue
from the last checkpoint. Are some turns lost or done two times? Does the story text
say things that are not true in the game state?

## How it works

```
      Desktop (machine A)                         Laptop (machine B)
 +------------------------------+          +------------------------------+
 | engine_server.py   :50051    |<--gRPC---| gm_server.py PRIMARY  :50052 |
 |   game state, dedup table,   |          | llama-server Qwen3-14B :8080 |
 |   epoch, checkpoint.json     |          | launcher.py           :50060 |
 | gm_server.py BACKUP  :50053  |--HTTP--->|   (LLM)                      |
 | player.py x3 (p1, p2, p3)    |--gRPC--->|   (primary GM)               |
 +------------------------------+          +------------------------------+
```

| Part | Files | What it keeps |
|---|---|---|
| Engine | `engine_server.py`, `game_rules.py` | the only real game state, turn log, dedup table, epoch, checkpoint |
| GM | `gm_server.py`, `llm_client.py`, `validator.py` | nothing important. LLM read the player text, engine save the turn, LLM write the story, code check the story |
| Player | `player.py` | its own action number. knows both GM addresses |
| Tests | `run_experiments.py`, `launcher.py`, `analyze.py` | logs and numbers |

The messages are in `proto/game.proto` (gRPC). The LLM is called with its http api.

## Failure model

* **We handle:** the GM process crash (before or after it save a turn), and a GM that
  hang and wake up later.
* **We don't handle:** engine crash (the checkpoint is on disk but there is no second
  engine), LLM server crash, network split.

How: every action has a request_id and the engine remember it (dedup), epoch numbers
(an old GM can not write), checkpoint after every turn, players switch to the other GM,
and a validator that check the LLM story (try again, or use the plain facts).

## Setup (both pcs, Windows)

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m grpc_tools.protoc -I proto --python_out=. --grpc_python_out=. proto/game.proto
```

Open the ports (PowerShell as admin, on both pcs):
```
New-NetFirewallRule -DisplayName "DSS-C3" -Direction Inbound -Protocol TCP -LocalPort 50051-50060,8080 -Action Allow -Profile Private
```

Start the LLM on the laptop (llama.cpp):
```
llama-server -m E:\AI\Models\Qwen3-14B\<file>.gguf --host 0.0.0.0 --port 8080 -ngl 99 -c 8192 --jinja
```

## Play one game by hand (demo)

Desktop is `192.168.1.20`, laptop is `192.168.1.30` (change them).
```
# desktop
python engine_server.py --data runs/demo --seed 1
python gm_server.py --gm-id gm-backup --role backup --port 50053 --engine 127.0.0.1:50051 --llm-url http://192.168.1.30:8080
# laptop
python gm_server.py --gm-id gm-primary --role primary --port 50052 --engine 192.168.1.20:50051 --crash-on 4 --crash-action attack --crash-point after_commit
# desktop, 3 more terminals
python player.py --id p1 --gms 192.168.1.30:50052,127.0.0.1:50053 --actions 10
python player.py --id p2 --gms 192.168.1.30:50052,127.0.0.1:50053 --actions 10
python player.py --id p3 --gms 192.168.1.30:50052,127.0.0.1:50053 --actions 10
```

## Run the tests (5 times each)

```
# laptop
python launcher.py
# desktop
python run_experiments.py --reps 5 --launcher 192.168.1.30:50060 --primary 192.168.1.30:50052 --engine-public 192.168.1.20:50051 --llm-url-primary http://127.0.0.1:8080 --llm-url-backup http://192.168.1.30:8080
python analyze.py
```

| Condition | Dedup | Failure |
|---|---|---|
| A_baseline | on | none |
| B_naive_crash | **off** | primary crash just after it save its 4th attack |
| C_dedup_crash | on | same crash |
| D_dedup_before | on | primary crash just before it save its 4th attack |
| E_fencing_hang | **off** | primary hang before saving, wake up after the player went to the backup |

Test on one pc with a fake LLM: `python run_experiments.py --local --mock --reps 2 --actions 6 --timeout 5`
