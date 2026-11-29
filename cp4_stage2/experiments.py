"""Reutilizarea candidaților, bootstrap train și variația seed-urilor UMAP."""
import json
from itertools import combinations

import numpy as np
import pandas as pd
from scipy.spatial.distance import cdist
from sklearn.metrics import adjusted_rand_score, normalized_mutual_info_score
from threadpoolctl import threadpool_limits

from cp3.io import require
from cp3.experiment import key
from cp4.analysis import analyze, fit_case, kmeans_model, standardized
from cp4.inputs import array_hash
from cp4.metrics import SilhouetteSpace
from .blocks import all_draws
from .protocol import GROUPS, WINDOWS, METHODS, SETTINGS, SEEDS, BOOTSTRAP_SEEDS, metadata, describe


def predict(values, centers):
    return cdist(np.asarray(values, dtype=float), np.asarray(centers, dtype=float)).argmin(axis=1)


def metric_fields(metric):
    return {n: json.dumps(v) if isinstance(v,list) else v for n,v in metric.items()}


def references(inputs, progress=print, stage1=None):
    # Etapa 1 se reconstruiește în memorie; nu depinde de exporturi nepublicate.
    first, audits = analyze(inputs, SETTINGS, progress) if stage1 is None else stage1
    memberships = first["apartenenta_clustere.csv"]
    scores = first["scoruri_anomalii.csv"]
    arrays = inputs["arrays"]
    dates, splits = arrays["dates"], arrays["splits"]
    selected, grid, stored, models = [], [], {}, {}
    with threadpool_limits(limits=1):
        for w in WINDOWS:
            for g in GROUPS:
                for method in METHODS:
                    identifier = key(w,g,method,11 if method=="UMAP" else None)
                    values = arrays[identifier]
                    if g == "MODIS_NOAA":
                        progress(f"Referință nouă {identifier}: selecție k pe validation", flush=True)
                        _,labels,sample,decision,audit = fit_case(values,splits,SETTINGS)
                        audits[identifier] = audit
                    else:
                        audit = audits[identifier]
                        member = memberships[memberships.case.eq(identifier)]
                        score = scores[scores.case.eq(identifier)]
                        require(np.array_equal(member.date.to_numpy(),dates), "Date referință etapa 1 diferite")
                        require(np.array_equal(score.date.to_numpy(),dates), "Date scoruri etapa 1 diferite")
                        labels = member.cluster.to_numpy(dtype=int)
                        sample = score.score_samples.to_numpy()
                        decision = score.decision_function.to_numpy()
                    k = audit["selected_k"]
                    centers = np.asarray(audit["kmeans_candidates"][str(k)]["centers"])
                    require(np.array_equal(predict(values,centers),labels), "Predicții centroizi diferite de referință")
                    models[identifier] = dict(labels=labels, samples=sample, decision=decision, audit=audit)
                    stored["reference_labels__"+identifier] = labels
                    stored["reference_score_samples__"+identifier] = sample
                    raw = standardized(inputs["frames"][w],inputs["records"]["cases"][f"{w}__{g}"])
                    common = standardized(inputs["frames"][w],inputs["records"]["cases"][f"{w}__TOATE"])
                    row = {**metadata(identifier), "selected_k":k, "dimensions":values.shape[1]}
                    months = pd.to_datetime(dates).month.to_numpy()
                    seasons = (months%12)//3
                    for s in ["train","validation","test"]:
                        mask = splits==s
                        metric = SilhouetteSpace(values[mask]).evaluate(labels[mask],k)
                        for n in ["silhouette","silhouette_unique","realized_clusters","empty_clusters","singleton_clusters","cluster_sizes"]:
                            row[s+"_"+n] = json.dumps(metric[n]) if isinstance(metric[n],list) else metric[n]
                        row[s+"_anomalies_n"] = int(np.sum(decision[mask]<0))
                        row[s+"_anomalies_pct"] = float(np.mean(decision[mask]<0)*100)
                        row[s+"_season_nmi"] = normalized_mutual_info_score(seasons[mask],labels[mask])
                        row[s+"_unique_original_rows"] = len(np.unique(raw[mask],axis=0))
                        if s!="train":
                            row[s+"_silhouette_original_group"] = SilhouetteSpace(raw[mask]).evaluate(labels[mask],k)["silhouette"]
                            row[s+"_silhouette_common14"] = SilhouetteSpace(common[mask]).evaluate(labels[mask],k)["silhouette"]
                    selected.append(row)
                    spaces = {s:SilhouetteSpace(values[splits==s]) for s in ["train","validation","test"]}
                    for candidate_k in SETTINGS.k_values:
                        candidate = audit["kmeans_candidates"][str(candidate_k)]
                        item = {**metadata(identifier), "k":candidate_k, "selected":candidate_k==k,
                                "test_role":"descriptive_no_reselection"}
                        for s,space in spaces.items():
                            m = space.evaluate(predict(values[splits==s],candidate["centers"]),candidate_k)
                            item.update({s+"_"+n:v for n,v in metric_fields(m).items()})
                        item["selection_eligible"] = item["train_min_cluster_n"]>=2 and item["validation_min_cluster_n"]>=2 and np.isfinite(item["validation_silhouette"])
                        grid.append(item)
    return pd.DataFrame(selected),pd.DataFrame(grid),models,stored,audits


def bootstrap(inputs,models,progress=print):
    arrays = inputs["arrays"]
    dates,splits = arrays["dates"],arrays["splits"]
    mask = splits=="test"
    draws = all_draws(dates,splits)
    stored = {"bootstrap_train_indices":draws,"dates":dates,"splits":splits}
    rows = []
    with threadpool_limits(limits=1):
        for identifier,reference in models.items():
            meta = metadata(identifier)
            # Toate cele cinci k numai pentru TOATE; restul păstrează k selectat pe validation.
            ks = SETTINGS.k_values if meta["group"]=="TOATE" else [reference["audit"]["selected_k"]]
            values = arrays[identifier]
            space = SilhouetteSpace(values[mask])
            for k in ks:
                progress(f"Bootstrap {identifier} k={k}: 30 blocuri-resampling numai train",flush=True)
                original_centers = reference["audit"]["kmeans_candidates"][str(k)]["centers"]
                reference_labels = predict(values[mask],original_centers)
                labels_list,centers_list = [],[]
                for replication,(seed,indices) in enumerate(zip(BOOTSTRAP_SEEDS,draws)):
                    model = kmeans_model(k,SETTINGS).fit(values[indices])
                    labels = model.predict(values[mask])
                    metric = space.evaluate(labels,k)
                    labels_list.append(labels)
                    centers_list.append(model.cluster_centers_)
                    train_counts = np.bincount(model.labels_,minlength=k)
                    rows.append({**meta,"k":k,"selected_k":reference["audit"]["selected_k"],
                                 "replicate":replication,"bootstrap_seed":seed,"n_fit":len(indices),
                                 "indices_sha256":array_hash(indices),"ari_reference":adjusted_rand_score(reference_labels,labels),
                                 "train_realized_clusters":int(np.count_nonzero(train_counts)),
                                 "train_singleton_clusters":int(np.sum(train_counts==1)),
                                 "train_cluster_sizes":json.dumps(train_counts.tolist()),
                                 "degenerate":bool(np.count_nonzero(train_counts)<k or np.any(train_counts==1)
                                                   or metric["empty_clusters"] or metric["singleton_clusters"]),
                                 **metric_fields(metric)})
                stored[f"bootstrap_labels__{identifier}__k{k}"] = np.asarray(labels_list,dtype=np.int16)
                stored[f"bootstrap_centers__{identifier}__k{k}"] = np.stack(centers_list)
    return pd.DataFrame(rows),stored


def seeds(inputs,models,stored):
    arrays,splits = inputs["arrays"],inputs["arrays"]["splits"]
    rows = []
    with threadpool_limits(limits=1):
        for w in WINDOWS:
            for g in GROUPS:
                reference_id = key(w,g,"UMAP",11)
                reference = models[reference_id]
                k = reference["audit"]["selected_k"]
                all_labels = {}
                for seed in SEEDS:
                    identifier = key(w,g,"UMAP",seed)
                    values = arrays[identifier]
                    if seed==11:
                        labels = reference["labels"]
                        centers = np.asarray(reference["audit"]["kmeans_candidates"][str(k)]["centers"],dtype=values.dtype)
                    else:
                        model = kmeans_model(k,SETTINGS).fit(values[splits=="train"])
                        labels,centers = model.predict(values),model.cluster_centers_
                    all_labels[seed] = labels
                    stored["seed_labels__"+identifier] = labels
                    stored["seed_centers__"+identifier] = centers
                    metric = SilhouetteSpace(values[splits=="test"]).evaluate(labels[splits=="test"],k)
                    rows.append({**metadata(reference_id),"kind":"run","seed_a":seed,"seed_b":np.nan,"k":k,
                                 "ari_reference":adjusted_rand_score(reference["labels"][splits=="test"],labels[splits=="test"]),
                                 **metric_fields(metric)})
                for a,b in combinations(SEEDS,2):
                    rows.append({**metadata(reference_id),"kind":"pair","seed_a":a,"seed_b":b,"k":k,
                                 "ari_between_seeds":adjusted_rand_score(all_labels[a][splits=="test"],all_labels[b][splits=="test"]),
                                 "n_observations":int(np.sum(splits=="test"))})
    return pd.DataFrame(rows)


def summaries(main,grid,boot,seed_rows):
    summary = []
    for (identifier,k),part in boot.groupby(["case","k"],sort=False):
        for metric in ["ari_reference","silhouette"]:
            summary.append({**metadata(identifier),"experiment":"temporal_bootstrap","k":int(k),"metric":metric,
                            "summary_unit":"train_resample","n_degenerate":int(part.degenerate.sum()),**describe(part[metric])})
        for metric,alias in [("ari_reference","bootstrap_ari"),("silhouette","bootstrap_silhouette")]:
            stats = describe(part[metric])
            for name,value in stats.items():
                grid.loc[grid.case.eq(identifier)&grid.k.eq(k),alias+"_"+name] = value
                main.loc[main.case.eq(identifier)&main.selected_k.eq(k),alias+"_"+name] = value
        main.loc[main.case.eq(identifier)&main.selected_k.eq(k),"bootstrap_degenerate_n"] = int(part.degenerate.sum())
    for identifier,part in seed_rows.groupby("case",sort=False):
        runs=part[part.kind.eq("run")]
        main.loc[main.case.eq(identifier),"seed_degenerate_n"]=int(((runs.empty_clusters>0)|(runs.singleton_clusters>0)).sum())
        for kind,metric,alias in [("run","silhouette","seed_silhouette"),("run","ari_reference","seed_ari_reference"),
                                 ("pair","ari_between_seeds","seed_pair_ari")]:
            stats = describe(part.loc[part.kind.eq(kind),metric])
            summary.append({**metadata(identifier),"experiment":"umap_seeds","k":int(part.k.iloc[0]),
                            "metric":metric,"summary_unit":"seed" if kind=="run" else "seed_pair",**stats})
            for name,value in stats.items():
                main.loc[main.case.eq(identifier),alias+"_"+name] = value
    return main,grid,pd.DataFrame(summary)
