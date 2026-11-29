"""Ablații și dovezi descriptive în variabile originale, fără selecție pe test."""
from itertools import combinations

import numpy as np
import pandas as pd
from sklearn.metrics import adjusted_rand_score, normalized_mutual_info_score

from cp3.config import FEATURES
from cp2_analysis import FEATURES as DEFINITIONS
from cp3.experiment import key
from cp4.analysis import standardized
from cp4.metrics import anomaly_overlap
from .blocks import coassignment, within_assignment
from .experiments import predict
from .protocol import GROUPS, WINDOWS, METHODS, SEEDS, describe, metadata


def comparison_table(inputs,main,models):
    splits = inputs["arrays"]["splits"]
    pairs = []
    for w in WINDOWS:
        for method in METHODS:
            identifier = lambda g:key(w,g,method,11 if method=="UMAP" else None)
            for g in GROUPS:
                if g!="TOATE": pairs.append(("TOATE_vs_"+g,identifier("TOATE"),identifier(g)))
            pairs.append(("ERA5_vs_ERA5_NOAA",identifier("ERA5"),identifier("ERA5_NOAA")))
    for g in GROUPS:
        for method in METHODS:
            pairs.append(("1zi_vs_7zile",key("1zi",g,method,11 if method=="UMAP" else None),
                          key("7zile",g,method,11 if method=="UMAP" else None)))
    rows = []
    for kind,a,b in pairs:
        left,right = models[a],models[b]
        la,lb = left["labels"][splits=="test"],right["labels"][splits=="test"]
        ka,kb = left["audit"]["selected_k"],right["audit"]["selected_k"]
        # Control la același k al configurației din stânga, fără reantrenare sau selecție pe test.
        samek = predict(inputs["arrays"][b][splits=="test"],right["audit"]["kmeans_candidates"][str(ka)]["centers"])
        row = dict(comparison=kind,left=a,right=b,n_test=len(la),k_left=ka,k_right=kb,
                   ari_test=adjusted_rand_score(la,lb),nmi_test=normalized_mutual_info_score(la,lb),
                   ari_same_k_left=adjusted_rand_score(la,samek),
                   same_k_right_eligible_train_validation=all(np.min(np.bincount(
                       predict(inputs["arrays"][b][splits==s],right["audit"]["kmeans_candidates"][str(ka)]["centers"]),minlength=ka))>=2
                       for s in ["train","validation"]))
        for side,identifier in [("left",a),("right",b)]:
            ref = main[main.case.eq(identifier)].iloc[0]
            for n in ["test_silhouette","test_silhouette_common14","test_cluster_sizes","bootstrap_ari_mean",
                      "bootstrap_ari_p025","bootstrap_ari_p975","test_season_nmi"]:
                row[side+"_"+n] = ref[n]
        rows.append(row)
    return pd.DataFrame(rows)


def candidate_pairs(inputs,models):
    """Alegere exploratorie train/validation, fără citirea etichetelor test."""
    splits = inputs["arrays"]["splits"]
    rows=[]
    for w in WINDOWS:
        for method in METHODS:
            identifier = key(w,"TOATE",method,11 if method=="UMAP" else None)
            ref = models[identifier]
            candidates=[]
            for a,b in combinations(range(ref["audit"]["selected_k"]),2):
                split_scores=[]
                for s in ["train","validation"]:
                    mask=splits==s
                    labels=ref["labels"][mask]
                    merging=[]
                    for g in ["ERA5","MODIS","NOAA"]:
                        other=models[key(w,g,method,11 if method=="UMAP" else None)]["labels"][mask]
                        merging.append(coassignment(other[labels==a],other[labels==b]))
                    split_scores.append(float(np.mean(merging)))
                candidates.append(dict(cluster_a=a,cluster_b=b,train_merge_mean=split_scores[0],
                                       validation_merge_mean=split_scores[1],selection_score=min(split_scores)))
            # Train ȘI validation; egalități → IDs crescătoare; fără condiții pe test.
            chosen=sorted(candidates,key=lambda r:(-r["selection_score"],r["cluster_a"],r["cluster_b"]))[0]
            rows.append({**metadata(identifier),**chosen,"selection_data":"train_and_validation_only",
                         "candidate_role":"exploratory_not_confirmatory"})
    return pd.DataFrame(rows)


def central_evidence(inputs,models,stored,candidates):
    arrays,splits=inputs["arrays"],inputs["arrays"]["splits"]
    months=pd.to_datetime(arrays["dates"]).month.to_numpy()
    seasons=(months%12)//3
    season_names={0:"DJF",1:"MAM",2:"JJA",3:"SON"}
    evidence,profiles,cross=[] ,[],[]
    for candidate in candidates.to_dict("records"):
        identifier=candidate["case"]
        w,method=candidate["window"],candidate["representation"]
        ref=models[identifier]
        a,b=candidate["cluster_a"],candidate["cluster_b"]
        k=ref["audit"]["selected_k"]
        for s in ["train","validation","test"]:
            mask=splits==s
            labels=ref["labels"][mask]
            z=standardized(inputs["frames"][w],inputs["records"]["cases"][w+"__TOATE"])[mask]
            raw=inputs["frames"][w][FEATURES].to_numpy()[mask]
            stratum_seasons=seasons[mask]
            # Raportarea tuturor anotimpurilor: un grup absent produce N/A, nu diferență zero.
            for stratum in ["all","DJF","MAM","JJA","SON"]:
                stratum_mask=np.ones(len(labels),dtype=bool) if stratum=="all" else stratum_seasons==next(i for i,n in season_names.items() if n==stratum)
                left=(labels==a)&stratum_mask
                right=(labels==b)&stratum_mask
                for j,feature in enumerate(FEATURES):
                    source,label,unit=DEFINITIONS.get(feature,("NOAA",feature.upper().replace("_INDEX",""),"adimensional"))
                    if w=="7zile" and feature in ["precipitation_total_mm","solar_radiation_total_mjm2"]:
                        unit="mm/7 zile" if feature.startswith("precipitation") else "MJ/m²/7 zile"
                    ml=float(raw[left,j].mean()) if left.any() else np.nan
                    mr=float(raw[right,j].mean()) if right.any() else np.nan
                    profiles.append(dict(case=identifier,split=s,stratum=stratum,feature=feature,source=source,label=label,unit=unit,cluster_a=a,cluster_b=b,
                                         n_a=int(left.sum()),n_b=int(right.sum()),mean_a=ml,mean_b=mr,
                                         difference_b_minus_a=mr-ml,
                                         difference_z_train=float(z[right,j].mean()-z[left,j].mean()) if left.any() and right.any() else np.nan,
                                         status="defined" if left.any() and right.any() else "one_or_both_groups_absent"))
            for g in GROUPS:
                if g=="TOATE":continue
                otherid=key(w,g,method,11 if method=="UMAP" else None)
                other=models[otherid]
                otherlabels=other["labels"][mask]
                row=dict(case=identifier,other=otherid,split=s,cluster_a=a,cluster_b=b,n=int(mask.sum()),
                         n_a=int(np.sum(labels==a)),n_b=int(np.sum(labels==b)),
                         cross_pair_merged_fraction=coassignment(otherlabels[labels==a],otherlabels[labels==b]),
                         ari=adjusted_rand_score(labels,otherlabels),
                         season_nmi_toate=normalized_mutual_info_score(seasons[mask],labels),
                         season_nmi_other=normalized_mutual_info_score(seasons[mask],otherlabels))
                for season,name in season_names.items():
                    subset=stratum_seasons==season
                    row["ari_"+name]=adjusted_rand_score(labels[subset],otherlabels[subset]) if subset.sum()>=2 else np.nan
                    row["n_"+name]=int(subset.sum())
                    row["occupied_toate_"+name]=len(np.unique(labels[subset]))
                    row["occupied_other_"+name]=len(np.unique(otherlabels[subset]))
                    row["ari_status_"+name]=("undefined_too_few_days" if subset.sum()<2 else
                                              "defined_degenerate_partition" if min(row["occupied_toate_"+name],row["occupied_other_"+name])<2 else "defined")
                if s=="test":
                    testlabels=ref["labels"][mask]
                    boot=stored[f"bootstrap_labels__{identifier}__k{k}"]
                    seed=np.stack([stored["seed_labels__"+key(w,"TOATE","UMAP",seed)][mask] for seed in SEEDS]) if method=="UMAP" else None
                    for experiment,replicates in [("bootstrap",boot),("umap_seed",seed)]:
                        if replicates is None:continue
                        diagnostics={"cross_separation":[1-coassignment(r[testlabels==a],r[testlabels==b]) for r in replicates],
                                     "within_a":[within_assignment(r[testlabels==a]) for r in replicates],
                                     "within_b":[within_assignment(r[testlabels==b]) for r in replicates]}
                        for diagnostic,values in diagnostics.items():
                            for stat,value in describe(values).items():row[experiment+"_"+diagnostic+"_"+stat]=value
                evidence.append(row)
                for cl in range(k):
                    for oc in range(other["audit"]["selected_k"]):
                        count=int(np.sum((labels==cl)&(otherlabels==oc)))
                        denominator=int(np.sum(labels==cl))
                        cross.append(dict(case=identifier,other=otherid,split=s,toate_cluster=cl,other_cluster=oc,
                                          n=count,toate_cluster_n=denominator,
                                          within_toate_pct=count/denominator*100 if denominator else np.nan))
    return pd.DataFrame(evidence),pd.DataFrame(profiles),pd.DataFrame(cross)


def candidate_controls(inputs,models,stored,candidates):
    """Aceleași perechi candidate, controlate la toate k și în ambele geometrii."""
    from .protocol import SETTINGS
    arrays,splits=inputs["arrays"],inputs["arrays"]["splits"]
    rows=[]
    for candidate in candidates.to_dict("records"):
        ref=models[candidate["case"]]
        a,b=candidate["cluster_a"],candidate["cluster_b"]
        for method in METHODS:
            identifier=key(candidate["window"],"TOATE",method,11 if method=="UMAP" else None)
            control=models[identifier]
            for k in SETTINGS.k_values:
                centers=control["audit"]["kmeans_candidates"][str(k)]["centers"]
                row={**candidate,"control_case":identifier,"control_k":k,"control_test_role":"descriptive_no_reselection"}
                for s in ["validation","test"]:
                    mask=splits==s
                    reference_labels=ref["labels"][mask]
                    labels=predict(arrays[identifier][mask],centers)
                    row[s+"_cross_separation"]=1-coassignment(labels[reference_labels==a],labels[reference_labels==b])
                    row[s+"_within_a"]=within_assignment(labels[reference_labels==a])
                    row[s+"_within_b"]=within_assignment(labels[reference_labels==b])
                    row[s+"_ari_reference"]=adjusted_rand_score(reference_labels,labels)
                    row[s+"_occupied_clusters"]=len(np.unique(labels))
                ref_test=ref["labels"][splits=="test"]
                replicas=stored[f"bootstrap_labels__{identifier}__k{k}"]
                for diagnostic,values in {
                    "cross_separation":[1-coassignment(r[ref_test==a],r[ref_test==b]) for r in replicas],
                    "within_a":[within_assignment(r[ref_test==a]) for r in replicas],
                    "within_b":[within_assignment(r[ref_test==b]) for r in replicas]}.items():
                    for stat,value in describe(values).items():row["bootstrap_"+diagnostic+"_"+stat]=value
                rows.append(row)
    return pd.DataFrame(rows)


def anomaly_diagnostics(inputs,models):
    splits=inputs["arrays"]["splits"]
    rows,overlaps=[],[]
    for identifier,model in models.items():
        meta=metadata(identifier)
        w=meta["window"]
        raw=inputs["frames"][w][GROUPS[meta["group"]]].to_numpy()
        for s in ["train","validation","test"]:
            mask=splits==s
            score=-model["samples"][mask]
            flag=model["decision"][mask]<0
            row={**meta,"split":s,"n":len(score),"n_unique_original_rows":len(np.unique(raw[mask],axis=0)),
                 "n_unique_reduced_rows":len(np.unique(inputs["arrays"][identifier][mask],axis=0)),
                 "anomalies_n":int(flag.sum()),"anomalies_pct":float(flag.mean()*100),
                 "threshold_anomaly_score":-model["audit"]["isolation"]["offset_score_samples"],
                 "score_mean":float(score.mean()),"score_sd":float(score.std(ddof=1)),
                 "score_min":float(score.min()),"score_q1":float(np.quantile(score,.25)),
                 "score_median":float(np.median(score)),"score_q3":float(np.quantile(score,.75)),"score_max":float(score.max()),
                 "fit_split":"train","contamination":.05}
            for feature in GROUPS["MODIS"]:
                values=inputs["frames"][w][feature].to_numpy()[mask]
                for n,value in [("mean",values.mean()),("sd",values.std(ddof=1)),("min",values.min()),
                                ("q1",np.quantile(values,.25)),("median",np.median(values)),("q3",np.quantile(values,.75)),("max",values.max()),
                                ("anomaly_mean",values[flag].mean() if flag.any() else np.nan),
                                ("normal_mean",values[~flag].mean() if (~flag).any() else np.nan)]:
                    row[feature+"_"+n]=float(value)
            rows.append(row)
    for w in WINDOWS:
        for g in GROUPS:
            a,b=key(w,g,"PCA"),key(w,g,"UMAP",11)
            for s in ["train","validation","test"]:
                mask=splits==s
                overlaps.append(dict(window=w,group=g,split=s,pca_case=a,umap_case=b,n=int(mask.sum()),
                                     **anomaly_overlap(models[a]["decision"][mask]<0,models[b]["decision"][mask]<0)))
    return pd.DataFrame(rows),pd.DataFrame(overlaps)
