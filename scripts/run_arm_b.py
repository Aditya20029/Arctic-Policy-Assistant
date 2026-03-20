"""Run Arm B (web-enabled) of the A/B comparison and save raw results."""

import json
import sys
import time
import requests

N = int(sys.argv[1]) if len(sys.argv) > 1 else 25
BASE_URL = "http://127.0.0.1:8000"

with open("scripts/eval_100_scenarios.json") as f:
    scenarios = json.load(f)

HARD_INDICES = [
    0,
    1,
    2,
    4,
    5,
    6,
    8,
    10,
    12,
    15,
    18,
    20,
    22,
    25,
    28,
    30,
    33,
    35,
    38,
    40,
    42,
    45,
    48,
    50,
    55,
]
indices = HARD_INDICES[:N]

results = []
for i, idx in enumerate(indices):
    scenario = scenarios[idx]["scenario"]
    print(f"[B web][{i + 1}/{N}] idx={idx}: {scenario[:70]}...", flush=True)
    t0 = time.time()
    try:
        resp = requests.post(
            f"{BASE_URL}/scenario/analyze",
            json={"scenario_text": scenario, "use_web": True, "include_evidence": True},
            timeout=420,
        )
        elapsed = time.time() - t0
        if resp.status_code != 200:
            print(f"  ERROR {resp.status_code} ({elapsed:.0f}s)", flush=True)
            results.append(
                {"idx": idx, "status": "error", "elapsed": round(elapsed, 1)}
            )
            continue
        data = resp.json()
        results.append({"idx": idx, "data": data, "elapsed": round(elapsed, 1)})
        print(f"  OK {elapsed:.0f}s", flush=True)
    except Exception as e:
        elapsed = time.time() - t0
        print(f"  EXCEPTION: {e} ({elapsed:.0f}s)", flush=True)
        results.append(
            {
                "idx": idx,
                "status": "error",
                "elapsed": round(elapsed, 1),
                "error": str(e),
            }
        )

with open("data/eval/web_ab_arm_b_raw.json", "w") as f:
    json.dump(results, f)
print(
    f"\nDone. {len(results)} results saved to data/eval/web_ab_arm_b_raw.json",
    flush=True,
)
