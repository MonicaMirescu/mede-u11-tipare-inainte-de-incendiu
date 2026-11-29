"""K-means selectat pe validation și Isolation Forest calibrat numai pe train."""
import json

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.cluster import KMeans
from sklearn.ensemble import IsolationForest
from sklearn.metrics import adjusted_rand_score, normalized_mutual_info_score
from threadpoolctl import threadpool_limits

from cp3.config import FEATURES, GROUPS
from cp3.io import require
from .config import SPLITS, case_specs, case_key
from .inputs import array_hash
from .metrics import SilhouetteSpace, choose_k, anomaly_overlap


def kmeans_model(k, settings):
    return KMeans(n_clusters=k, init="k-means++", n_init=settings.kmeans_n_init,
                  max_iter=settings.kmeans_max_iter, tol=settings.kmeans_tol,
                  random_state=settings.kmeans_seed, algorithm="lloyd")


def isolation_model(settings):
    return IsolationForest(n_estimators=settings.isolation_estimators, max_samples="auto",
                           max_features=1.0, bootstrap=False, contamination=settings.contamination,
                           random_state=settings.isolation_seed, n_jobs=1)


def _flatten(prefix, metrics):
    return {prefix+"_"+n: json.dumps(v) if isinstance(v, list) else v for n, v in metrics.items()}


def centroid_distances(values, centers, labels):
    """Raportare float64, inclusiv când coordonatele/centroizii UMAP sunt float32."""
    return np.linalg.norm(np.asarray(values, dtype=float)-np.asarray(centers, dtype=float)[labels], axis=1)


def fit_case(values, splits, settings):
    """Intrările păstrează geometria CP3; nicio rescalare a coordonatelor reduse."""
    values, splits = np.asarray(values), np.asarray(splits)
    require(values.ndim == 2 and np.isfinite(values).all() and len(values) == len(splits), "Intrări CP4 invalide")
    require(set(splits) == set(SPLITS), "Split-uri CP4 incomplete")
    masks = {s: splits == s for s in SPLITS}
    train = values[masks["train"]]
    spaces = {s: SilhouetteSpace(values[masks[s]]) for s in ["train", "validation"]}
    models, candidates, grid = {}, {}, []
    for k in settings.k_values:
        row = {"k": k, "selection_eligible": False, "validation_silhouette": np.nan,
               "selected": False, "test_silhouette": np.nan,
               "test_silhouette_status": "not_evaluated_unselected_k"}
        if len(np.unique(train, axis=0)) < k:
            row.update(fit_status="not_fitted_insufficient_unique_train", selection_reason="too_few_unique_train_coordinates")
            grid.append(row)
            continue
        model = kmeans_model(k, settings).fit(train)
        models[k] = model
        counts = {}
        for split in ["train", "validation"]:
            labels = model.predict(values[masks[split]])
            metric = spaces[split].evaluate(labels, k)
            row.update(_flatten(split, metric))
            counts[split] = metric["cluster_sizes"]
        eligible = all(min(counts[s]) >= 2 for s in counts) and np.isfinite(row["validation_silhouette"])
        row.update(selection_eligible=bool(eligible), fit_status="fitted",
                   selection_reason="eligible" if eligible else "empty_or_singleton_cluster_train_or_validation")
        candidates[str(k)] = {"centers": model.cluster_centers_.tolist(), "inertia_train": float(model.inertia_),
                              "iterations": int(model.n_iter_), "fit_n_samples": len(train),
                              "parameters": model.get_params()}
        grid.append(row)
    # Selectorul nu primește coordonatele sau scorurile de test.
    selection = [{n: row[n] for n in ["k", "selection_eligible", "validation_silhouette"]} for row in grid]
    selected_k = choose_k(selection)
    chosen = models[selected_k]
    labels = chosen.predict(values)
    test_metrics = SilhouetteSpace(values[masks["test"]]).evaluate(labels[masks["test"]], selected_k)
    for row in grid:
        if row["k"] == selected_k:
            row.update(selected=True, **_flatten("test", test_metrics))
    detector = isolation_model(settings).fit(train)
    sample_score = detector.score_samples(values)
    decision = sample_score-detector.offset_
    require(np.array_equal(decision < 0, detector.predict(values) == -1), "Convenție de semn IF inconsistentă")
    require(np.isclose(detector.offset_, np.percentile(sample_score[masks["train"]], settings.contamination*100), atol=1e-14, rtol=0), "Pragul IF nu provine din train")
    audit = {"selected_k": selected_k, "fit_split": "train", "fit_n_samples": len(train),
             "fit_coordinates_sha256": array_hash(train), "coordinate_dtype": str(values.dtype),
             "kmeans_candidates": candidates, "selection_metric": "validation_silhouette_weighted_by_day",
             "isolation": {"parameters": detector.get_params(), "offset_score_samples": float(detector.offset_),
                           "threshold_anomaly_score": float(-detector.offset_), "max_samples_actual": int(detector.max_samples_),
                           "fit_n_samples": len(train)}}
    return grid, labels, sample_score, decision, audit


def standardized(frame, audit):
    names = audit["features"]
    return (frame[names].to_numpy(dtype=float)-np.asarray(audit["scaler"]["mean"]))/np.asarray(audit["scaler"]["scale"])


def analyze(inputs, settings, progress=print):
    arrays, frames, records = inputs["arrays"], inputs["frames"], inputs["records"]
    dates, splits = arrays["dates"], arrays["splits"]
    grids, memberships, anomaly_rows, summaries, anomaly_summaries, audits, cached = [], [], [], [], [], {}, {}
    common_spaces = {(w, s): SilhouetteSpace(standardized(f, records["cases"][f"{w}__TOATE"])[splits == s])
                     for w, f in frames.items() for s in ["validation", "test"]}
    with threadpool_limits(limits=1):
        for window, group, method, seed in case_specs(settings.umap_seeds):
            identifier = case_key(window, group, method, seed)
            progress(f"CP4 {identifier}: K-means k={settings.k_values}, apoi Isolation Forest", flush=True)
            values = arrays[identifier]
            grid, labels, sample_score, decision, audit = fit_case(values, splits, settings)
            audits[identifier] = audit
            meta = dict(case=identifier, window=window, group=group, representation=method, umap_seed=seed)
            grids.extend([{**meta, **row} for row in grid])
            selected = next(row for row in grid if row["selected"])
            k = audit["selected_k"]
            centers = np.asarray(audit["kmeans_candidates"][str(k)]["centers"])
            distance = centroid_distances(values, centers, labels)
            memberships.append(pd.DataFrame({**meta, "date": dates, "split": splits, "selected_k": k,
                                             "cluster": labels, "distance_to_center": distance}))
            anomaly_rows.append(pd.DataFrame({**meta, "date": dates, "split": splits, "score_samples": sample_score,
                "anomaly_score": -sample_score, "decision_function": decision,
                "threshold_anomaly_score": -audit["isolation"]["offset_score_samples"], "is_anomaly": (decision < 0).astype(int)}))
            summary = {**meta, "selected_k": k, "dimensions": values.shape[1]}
            original = standardized(frames[window], records["cases"][f"{window}__{group}"])
            months = pd.to_datetime(dates).month.to_numpy()
            seasons = ((months % 12)//3).astype(int)
            for split in SPLITS:
                mask = splits == split
                n = int(mask.sum())
                anomalous = int(np.sum(decision[mask] < 0))
                anomaly_summaries.append({**meta, "split": split, "n": n, "n_anomalies": anomalous,
                    "anomaly_pct": anomalous/n*100, "threshold_anomaly_score": -audit["isolation"]["offset_score_samples"]})
                summary[f"{split}_cluster_sizes"] = json.dumps(np.bincount(labels[mask], minlength=k).tolist())
                summary[f"{split}_unique_original_rows"] = len(np.unique(original[mask], axis=0))
                summary[f"{split}_anomalies_n"] = anomalous
                summary[f"{split}_anomalies_pct"] = anomalous/n*100
                summary[f"{split}_month_nmi"] = normalized_mutual_info_score(months[mask], labels[mask])
                summary[f"{split}_season_nmi"] = normalized_mutual_info_score(seasons[mask], labels[mask])
                if split != "train":
                    summary[f"{split}_silhouette"] = selected[f"{split}_silhouette"]
                    summary[f"{split}_silhouette_unique"] = selected[f"{split}_silhouette_unique"]
                    original_metric = SilhouetteSpace(original[mask]).evaluate(labels[mask], k)
                    summary[f"{split}_silhouette_original_group"] = original_metric["silhouette"]
                    summary[f"{split}_original_duplicate_label_conflicts"] = original_metric["duplicate_label_conflicts"]
                    summary[f"{split}_silhouette_common14"] = common_spaces[(window, split)].evaluate(labels[mask], k)["silhouette"]
            summaries.append(summary)
            cached[identifier] = {"meta": meta, "labels": labels, "anomaly": decision < 0, "scores": -sample_score}
    tables = {
        "sensibilitate_k.csv": pd.DataFrame(grids), "configuratii_selectate.csv": pd.DataFrame(summaries),
        "apartenenta_clustere.csv": pd.concat(memberships, ignore_index=True),
        "scoruri_anomalii.csv": pd.concat(anomaly_rows, ignore_index=True),
        "rezumat_anomalii.csv": pd.DataFrame(anomaly_summaries),
    }
    tables["comparatii_configuratii.csv"] = compare_cases(cached, splits)
    return tables, audits


def compare_cases(cached, splits):
    pairs = []
    keys = list(cached)
    for i, left in enumerate(keys):
        a = cached[left]["meta"]
        for right in keys[i+1:]:
            b = cached[right]["meta"]
            kind = None
            if a["window"] == b["window"] and a["group"] == b["group"] and a["representation"] != b["representation"]:
                kind = "PCA_vs_UMAP"
            elif a["representation"] == b["representation"] and a["umap_seed"] == b["umap_seed"]:
                if a["window"] != b["window"] and a["group"] == b["group"]:
                    kind = "1zi_vs_7zile"
                elif a["window"] == b["window"]:
                    if b["group"] == "TOATE" and a["group"] in ["ERA5", "MODIS", "NOAA"]:
                        kind = a["group"]+"_vs_TOATE"
                    elif a["group"] == "ERA5" and b["group"] == "ERA5_NOAA":
                        kind = "ERA5_vs_ERA5_NOAA"
            if kind:
                for split in SPLITS:
                    mask = splits == split
                    la, lb = cached[left]["labels"][mask], cached[right]["labels"][mask]
                    pairs.append(dict(comparison=kind, left=left, right=right, split=split, n=int(mask.sum()),
                        adjusted_rand=adjusted_rand_score(la, lb), cluster_nmi=normalized_mutual_info_score(la, lb),
                        anomaly_spearman=float(spearmanr(cached[left]["scores"][mask], cached[right]["scores"][mask]).statistic),
                        **anomaly_overlap(cached[left]["anomaly"][mask], cached[right]["anomaly"][mask])))
    return pd.DataFrame(pairs)
