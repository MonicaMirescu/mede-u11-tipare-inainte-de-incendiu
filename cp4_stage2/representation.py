"""Singura reprezentare nouă: MODIS+NOAA, cu exact protocolul CP3."""
import json
from pathlib import Path

import numpy as np
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from cp3.experiment import fit_umap, key
from cp3.io import require, save_json
from cp4.inputs import array_hash
from .protocol import GROUPS, WINDOWS, SEEDS


def build_ablation(inputs, progress=print):
    dates, splits = inputs["arrays"]["dates"], inputs["arrays"]["splits"]
    indices = {s: np.flatnonzero(splits == s) for s in ["train", "validation", "test"]}
    arrays = {"dates": dates, "splits": splits}
    audits = {}
    with threadpool_limits(limits=1):
        for window in WINDOWS:
            features = GROUPS["MODIS_NOAA"]
            raw = inputs["frames"][window][features].to_numpy(dtype=float)
            scaler = StandardScaler().fit(raw[indices["train"]])
            require(np.all(scaler.var_>0), "Predictor constant în train MODIS_NOAA")
            z = scaler.transform(raw)
            parts = {s: z[i] for s,i in indices.items()}
            pca = PCA(n_components=len(features), svd_solver="full").fit(parts["train"])
            arrays[key(window, "MODIS_NOAA", "PCA")] = pca.transform(z)[:,:2]
            audit = dict(features=features, n_features=5, n_components=2, fit_split="train", n_train=len(indices["train"]),
                         fit_dates_sha256=inputs["records"]["protocol"]["train_dates_sha256"],
                         scaler=dict(mean=scaler.mean_.tolist(), var=scaler.var_.tolist(), scale=scaler.scale_.tolist(),
                                     n_samples_seen=int(scaler.n_samples_seen_)),
                         pca=dict(components=pca.components_.tolist(), mean=pca.mean_.tolist(),
                                  explained_variance=pca.explained_variance_.tolist(),
                                  explained_variance_ratio=pca.explained_variance_ratio_.tolist(), solver="full"), umap={})
            for seed in SEEDS:
                progress(f"Ablație nouă {window} MODIS_NOAA: UMAP seed={seed}, fit numai train", flush=True)
                embedded, info = fit_umap(parts["train"], parts, 2, seed, indices)
                arrays[key(window, "MODIS_NOAA", "UMAP", seed)] = embedded
                info["embedding_sha256"] = array_hash(embedded)
                audit["umap"][str(seed)] = info
            audits[f"{window}__MODIS_NOAA"] = audit
    return arrays, audits
