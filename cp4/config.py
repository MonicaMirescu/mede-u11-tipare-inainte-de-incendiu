"""Configurație prestabilită; niciun parametru nu este selectat pe test."""
from dataclasses import asdict, dataclass
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
REFERENCE = "c2fd6ec47e93107bca3483c455ec463f68594855"
SPLITS = ("train", "validation", "test")
COUNTS = {"train": 1041, "validation": 342, "test": 343}


@dataclass(frozen=True)
class Settings:
    k_values: tuple = (2, 3, 4, 5, 6)
    kmeans_seed: int = 11
    kmeans_n_init: int = 50
    kmeans_max_iter: int = 500
    kmeans_tol: float = 1e-4
    isolation_seed: int = 11
    isolation_estimators: int = 300
    contamination: float = 0.05
    umap_seeds: tuple = (11,)

    def dictionary(self):
        return asdict(self)


def case_specs(seeds=(11,)):
    from cp3.config import GROUPS
    for window in ["1zi", "7zile"]:
        for group in GROUPS:
            yield window, group, "PCA", None
            for seed in seeds:
                yield window, group, "UMAP", seed


def case_key(window, group, method, seed=None):
    return "__".join(map(str, [window, group, method] + ([] if seed is None else [seed])))


