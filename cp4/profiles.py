"""Profiluri în variabilele originale și asocieri calendaristice descriptive."""
import numpy as np
import pandas as pd

from cp2_analysis import FEATURES as DEFINITIONS
from cp3.config import FEATURES
from cp3.io import require
from .analysis import standardized


def build_profiles(inputs, memberships):
    rows, calendar = [], []
    for identifier, members in memberships.groupby("case", sort=False):
        window = members.window.iloc[0]
        frame = inputs["frames"][window]
        require(np.array_equal(members.date.astype(str), frame.date.dt.strftime("%Y-%m-%d")), "Profil pe alte date")
        values = frame[FEATURES].to_numpy(dtype=float)
        z = standardized(frame, inputs["records"]["cases"][f"{window}__TOATE"])
        labels, splits = members.cluster.to_numpy(), members.split.to_numpy()
        months = frame.date.dt.month.to_numpy()
        metadata = members.iloc[0][["case", "window", "group", "representation", "umap_seed"]].to_dict()
        for split in ["train", "validation", "test"]:
            for cluster in range(int(members.selected_k.iloc[0])):
                mask = (splits == split) & (labels == cluster)
                n = int(mask.sum())
                for j, name in enumerate(FEATURES):
                    subset = values[mask, j]
                    source, label, unit = DEFINITIONS.get(name, ("NOAA", name.upper().replace("_INDEX", ""), "adimensional"))
                    if window == "7zile" and name in ["precipitation_total_mm", "solar_radiation_total_mjm2"]:
                        unit = "mm/7 zile" if name.startswith("precipitation") else "MJ/m²/7 zile"
                    rows.append({**metadata, "split": split, "cluster": cluster, "n": n, "variable": name,
                        "source": source, "label": label, "unit": unit,
                        "mean": float(subset.mean()) if n else np.nan, "median": float(np.median(subset)) if n else np.nan,
                        "std": float(subset.std(ddof=1)) if n > 1 else np.nan,
                        "mean_z_train_reference": float(z[mask, j].mean()) if n else np.nan})
                for month in range(1, 13):
                    count = int(np.sum(mask & (months == month)))
                    calendar.append({**metadata, "split": split, "cluster": cluster, "n_cluster": n,
                        "month": month, "season": ["DJF", "MAM", "JJA", "SON"][(month % 12)//3],
                        "n_days": count, "within_cluster_pct": count/n*100 if n else np.nan})
    return pd.DataFrame(rows), pd.DataFrame(calendar)
