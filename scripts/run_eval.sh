#!/bin/bash
cd /Users/gyanasai/Desktop/Capstone
> data/eval/eval_100_results.jsonl
exec /opt/anaconda3/bin/python -u scripts/eval_100_scenarios.py --start 0 --end 100 --concurrency 2
