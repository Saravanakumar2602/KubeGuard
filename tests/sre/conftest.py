"""Configure Python path for SRE test execution."""

import os
import sys

current_dir = os.path.dirname(os.path.abspath(__file__))
root_dir = os.path.abspath(os.path.join(current_dir, "../.."))

for src_dir in ["prediction-service/src", "collector-service/src", "feature-service/src"]:
    full_path = os.path.join(root_dir, src_dir)
    if full_path not in sys.path:
        sys.path.insert(0, full_path)
