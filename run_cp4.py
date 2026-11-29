"""Reproduce CP4 final din CP3 publicat: python -B run_cp4.py.

Intermediarii se reconstruiesc în memorie. Ieșirea standard este outputs/CP4/;
nu sunt necesare directoare intermediare, arhive brute sau acces la internet.
"""
import argparse
from pathlib import Path
from run_cp4_stage2 import run, PROJECT

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=PROJECT/"outputs/CP4")
    run(parser.parse_args().output_dir)
