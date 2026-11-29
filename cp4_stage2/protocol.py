"""Protocol declarat înainte de calcul; testul nu selectează configurații."""
from cp3.config import GROUPS as CP3_GROUPS, SEEDS
from cp4.config import PROJECT, Settings

GROUPS = {**CP3_GROUPS, "MODIS_NOAA": CP3_GROUPS["MODIS"] + CP3_GROUPS["NOAA"]}
WINDOWS = ("1zi", "7zile")
METHODS = ("PCA", "UMAP")
BLOCK_DAYS = 14
BOOTSTRAP_SEEDS = tuple(range(41001, 41031))
SETTINGS = Settings()
FIGURES = ("clustere_anomalii_test.png", "comparatie_sursa_fuziune.png", "stabilitate_CP4.png")


def metadata(identifier):
    parts = identifier.split("__")
    return dict(case=identifier, window=parts[0], group=parts[1], representation=parts[2],
                umap_seed=int(parts[3]) if len(parts) == 4 else None)


def describe(values):
    import numpy as np
    values = np.asarray(values, dtype=float)
    finite = values[np.isfinite(values)]
    result = dict(n_runs=len(values), n_defined=len(finite), n_undefined=len(values)-len(finite))
    for name in ["mean", "sd", "median", "p025", "p975", "min", "max"]:
        result[name] = float("nan")
    if len(finite):
        result.update(mean=float(finite.mean()), median=float(np.median(finite)),
                      sd=float(finite.std(ddof=1)) if len(finite)>1 else float("nan"),
                      p025=float(np.percentile(finite, 2.5)), p975=float(np.percentile(finite, 97.5)),
                      min=float(finite.min()), max=float(finite.max()))
    return result
