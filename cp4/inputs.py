"""Citire și verificare fără ajustarea sau regenerarea reprezentărilor CP3."""
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from cp3.config import FEATURES, GROUPS, SEEDS, UMAP_PARAMETERS, dimensions, split_labels
from cp3.io import read_csv, require, sha256
from .config import PROJECT, REFERENCE, COUNTS, case_key


def array_hash(values):
    return hashlib.sha256(np.ascontiguousarray(values).tobytes()).hexdigest()


def protected_snapshot(project=PROJECT):
    project = Path(project)
    # Referință versionată: funcționează și într-o copie publicabilă fără .git.
    # Numai documentația, inventarul și controalele autorizate pot evolua.
    reference = json.loads((project/"metadata/cp4_validated_reference.json").read_text(encoding="utf-8"))
    files = reference["cp1_cp3_inventory"]
    allowed = {"README.md", ".gitignore", "prepare_publication.py", "outputs/CP2/manifest_CP2.json",
               "outputs/CP2/publicatie_CP2.json", "outputs/CP3/manifest_CP3.json"}
    require(reference["reference_cp3"] == REFERENCE and len(files) == 64 and len(set(files)) == 64, "Referință CP3 invalidă")
    require(set(reference["controlled_documentation_updates"]) == allowed, "Excepții de proveniență neautorizate")
    require(set(reference["unchanged_cp1_cp3_sha256_lf"]) == set(files)-allowed, "Protecție CP1–CP3 incompletă")
    for name, digest in reference["unchanged_cp1_cp3_sha256_lf"].items():
        require(sha256(project/name, text=Path(name).suffix not in {".png", ".npz"}) == digest, "Fișier CP1–CP3 modificat: "+name)
    return {n: sha256(project/n,text=Path(n).suffix.lower() not in {".png",".npz"}) for n in files}


def check_protected(mapping, project=PROJECT):
    for name, digest in mapping.items():
        require((Path(project)/name).is_file() and sha256(Path(project)/name,text=Path(name).suffix.lower() not in {".png",".npz"}) == digest, f"Fișier protejat modificat: {name}")


def check_arrays(arrays, frames, records):
    expected = {"dates", "splits"}
    selected = {}
    for window, frame in frames.items():
        require(len(frame) == 1827 and frame.date.is_monotonic_increasing and frame.date.is_unique, "Calendar CSV CP3 invalid")
        require(frame.used_in_experiments.isin([0, 1]).all(), "Indicator de eligibilitate invalid")
        selected[window] = frame.loc[frame.used_in_experiments.eq(1)].reset_index(drop=True)
        part = selected[window]
        require(len(part) == 1726 and np.isfinite(part[FEATURES].to_numpy()).all(), "Calendar/predictori comuni incompleți")
        require(np.array_equal(part.date.dt.strftime("%Y-%m-%d"), arrays["dates"]), "Coordonatele CP3 au alte date sau altă ordine")
        require(np.array_equal(part.split, arrays["splits"]), "Split-uri nealiniate cu proiecțiile")
        require(np.array_equal(split_labels(part.date), part.split), "Split-uri incompatibile cu calendarul CP3")
        for group, features in GROUPS.items():
            audit = records["cases"][f"{window}__{group}"]
            require(audit["features"] == list(features) and audit["fit_split"] == "train" and audit["n_train"] == COUNTS["train"], "Audit train CP3 neconcordant")
            require(audit["n_components"] == dimensions(group), "Dimensiuni CP3 schimbate")
            for method, seeds in [("PCA", [None]), ("UMAP", SEEDS)]:
                for seed in seeds:
                    key = case_key(window, group, method, seed)
                    expected.add(key)
                    require(key in arrays and arrays[key].shape == (1726, dimensions(group)), f"Proiecție lipsă sau formă invalidă: {key}")
                    require(np.issubdtype(arrays[key].dtype, np.floating) and np.isfinite(arrays[key]).all(), "Coordonate nefinite")
                    if method == "UMAP":
                        info = audit["umap"][str(seed)]
                        require(info["fit_n_samples"] == COUNTS["train"] and info["transform_splits"] == ["validation", "test"], "UMAP fără protocol train/holdout")
                        for name, value in UMAP_PARAMETERS.items():
                            if name in info["parameters"]:
                                require(info["parameters"][name] == value, "Parametri UMAP schimbați")
                        require(info["parameters"]["random_state"] == seed and info["parameters"]["transform_seed"] == seed, "Seed UMAP inconsistent")
                        if seed == 11:
                            require(array_hash(arrays[key]) == info["fixed_seed_replay"]["embedding_sha256"], "Coordonate UMAP principale modificate")
    require(set(arrays) == expected, "Inventar NPZ CP3 incorect")
    require(len(set(arrays["dates"])) == 1726 and np.array_equal(np.sort(arrays["dates"]), arrays["dates"]), "Date duplicate/neordonate")
    require({s: int(np.sum(arrays["splits"] == s)) for s in COUNTS} == COUNTS, "Număr observații per split schimbat")
    protocol = records["protocol"]
    require(protocol["n_common_days"] == 1726 and protocol["n_by_split"] == COUNTS and protocol["seeds"] == SEEDS, "Protocol CP3 schimbat")
    dates = arrays["dates"][arrays["splits"] == "train"]
    digest = hashlib.sha256("\n".join(dates).encode()).hexdigest()
    require(digest == protocol["train_dates_sha256"], "Calendar train modificat")
    return selected


def load_inputs(root=PROJECT/"outputs/CP3"):
    root = Path(root)
    manifest = json.loads((root/"manifest_CP3.json").read_text(encoding="utf-8"))
    for field, base in [("cp2_sha256_lf", PROJECT), ("source_sha256_lf", PROJECT), ("output_sha256", root)]:
        for name, digest in manifest[field].items():
            require(sha256(base/name, text=Path(name).suffix not in {".png", ".npz"}) == digest, f"Integritate CP3: {name}")
    status = json.loads((root/"validare_CP3.json").read_text(encoding="utf-8"))
    require(status["status"] == "passed" and status["common_days"] == 1726, "CP3 nu are validare reușită")
    with np.load(root/"proiectii_CP3.npz", allow_pickle=False) as archive:
        arrays = {name: archive[name] for name in archive.files}
    records = json.loads((root/"experimente_CP3.json").read_text(encoding="utf-8"))
    frames = {}
    for window, file in [("1zi", "matrice_CP3_zilnica.csv"), ("7zile", "matrice_CP3_7zile.csv")]:
        frame = read_csv(root/file)
        frame["date"] = pd.to_datetime(frame.date, errors="raise")
        frames[window] = frame
    selected = check_arrays(arrays, frames, records)
    scores = read_csv(root/"rezultate_PCA_UMAP.csv")
    require(len(scores) == 216, "Inventar metrici CP3 incomplet")
    for row in scores.itertuples():
        require(row.n_observations == COUNTS[row.split] and row.fit_split == "train", "Metrici CP3 pe alt calendar")
    return {"arrays": arrays, "frames": selected, "records": records}
