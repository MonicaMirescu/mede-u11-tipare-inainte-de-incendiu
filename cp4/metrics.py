"""Metrici descriptive; duplicatele temporale sunt explicite, fără jitter."""
import numpy as np
from scipy.spatial.distance import cdist
from sklearn.metrics import silhouette_score

from cp3.io import require


class SilhouetteSpace:
    def __init__(self, values):
        self.values = np.asarray(values, dtype=float)
        require(self.values.ndim == 2 and np.isfinite(self.values).all(), "Spațiu silhouette invalid")
        self.unique, self.first, self.inverse = np.unique(self.values, axis=0, return_index=True, return_inverse=True)
        self.distance = cdist(self.values, self.values)
        self.unique_distance = cdist(self.unique, self.unique)

    def evaluate(self, labels, k):
        labels = np.asarray(labels, dtype=int)
        require(len(labels) == len(self.values) and labels.ndim == 1 and ((labels >= 0) & (labels < k)).all(), "Etichete silhouette invalide")
        counts = np.bincount(labels, minlength=k)
        realized = int(np.count_nonzero(counts))
        valid = 2 <= realized < len(labels)
        unique_labels = labels[self.first]
        conflicts = len(np.unique(self.inverse[unique_labels[self.inverse] != labels]))
        unique_valid = conflicts == 0 and 2 <= len(np.unique(unique_labels)) < len(unique_labels)
        singleton = bool((counts[counts > 0] == 1).any())
        return {
            "silhouette": float(silhouette_score(self.distance, labels, metric="precomputed")) if valid else np.nan,
            "silhouette_unique": float(silhouette_score(self.unique_distance, unique_labels, metric="precomputed")) if unique_valid else np.nan,
            "silhouette_status": ("defined_with_singleton" if singleton else "defined") if valid else "undefined_label_count",
            "unique_metric_status": "ambiguous_duplicate_labels" if conflicts else ("defined" if unique_valid else "undefined_label_count"),
            "duplicate_label_conflicts": conflicts,
            "n_observations": len(labels), "n_unique_coordinates": len(self.unique),
            "realized_clusters": realized, "empty_clusters": int(np.sum(counts == 0)),
            "singleton_clusters": int(np.sum(counts == 1)), "min_cluster_n": int(counts.min()),
            "cluster_sizes": counts.tolist(),
        }


def choose_k(rows):
    """Primește exclusiv rezultatele validation; egalități numerice → k mai mic."""
    eligible = [r for r in rows if r["selection_eligible"] and np.isfinite(r["validation_silhouette"])]
    require(bool(eligible), "Niciun k eligibil pe validation; nu se folosește testul ca soluție de rezervă")
    maximum = max(r["validation_silhouette"] for r in eligible)
    return min(r["k"] for r in eligible if maximum-r["validation_silhouette"] <= 1e-12)


def anomaly_overlap(left, right):
    left, right = np.asarray(left, dtype=bool), np.asarray(right, dtype=bool)
    require(left.shape == right.shape and left.ndim == 1, "Anomalii nealiniate")
    both, union = int(np.sum(left & right)), int(np.sum(left | right))
    return {"n_left": int(left.sum()), "n_right": int(right.sum()), "n_both": both, "n_union": union,
            "jaccard": both/union if union else np.nan, "agreement_pct": float(np.mean(left == right)*100),
            "overlap_status": "defined" if union else "no_anomalies_in_either"}
