"""Verifică CP4 unificat și integritatea CP1–CP3; --full-replay reface bootstrap și UMAP."""
import argparse
import json
import os
from pathlib import Path

for variable in ["NUMBA_NUM_THREADS", "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"]:
    os.environ[variable] = "1"

from cp4.validation import validate


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).resolve().parent/"outputs/CP4")
    parser.add_argument("--full-replay",action="store_true")
    args=parser.parse_args()
    print(json.dumps(validate(args.output_dir,args.full_replay), ensure_ascii=False))
