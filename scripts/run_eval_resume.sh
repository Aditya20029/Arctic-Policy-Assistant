#!/bin/bash
cd /Users/gyanasai/Desktop/Capstone
exec /opt/anaconda3/bin/python -u scripts/eval_100_scenarios.py --start 29 --end 100 --concurrency 2 --resume
