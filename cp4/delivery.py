"""Livrabilul CP4 unificat: selecție explicită, consolidare și dovezi verificabile."""
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.metrics import adjusted_rand_score, normalized_mutual_info_score

from cp3.config import FEATURES
from cp3.io import require, sha256
from cp3.experiment import key
from cp4.analysis import centroid_distances, standardized
from cp4.config import PROJECT
from cp4.metrics import anomaly_overlap
from cp4.profiles import build_profiles
from cp4_stage2.protocol import FIGURES, metadata
from cp4_stage2.comparisons import comparison_table

CSV_FILES = (
    "tabel_principal.csv", "comparatii_ablatii.csv", "sensibilitate_k.csv",
    "bootstrap_detaliat.csv", "seeduri_detaliat.csv", "rezumat_stabilitate.csv",
    "observatii_clustere_anomalii.csv", "profiluri_clustere.csv",
    "structura_centrala.csv", "diagnostic_anomalii.csv",
)
DATA_FILES = ("configuratie_CP4.json", "proiectii_MODIS_NOAA.npz", "replicari_CP4.npz")
CONTROL_FILES = ("manifest_CP4.json", "validare_CP4.json")
ARTIFACTS = CSV_FILES + FIGURES + DATA_FILES
GENERATED_FILES = ARTIFACTS + CONTROL_FILES
REFERENCE_FILE = "metadata/cp4_validated_reference.json"


def reference():
    return json.loads((PROJECT/REFERENCE_FILE).read_text(encoding="utf-8"))


def frame_hash(frame):
    return hashlib.sha256(frame.to_csv(index=False,float_format="%.17g",lineterminator="\n").encode()).hexdigest()


def json_hash(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",", ":")).encode()).hexdigest()


def json_safe(value):
    """NaN→null, fără rotunjirea numerelor validate."""
    if isinstance(value,dict):return {k:json_safe(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [json_safe(v) for v in value]
    if isinstance(value,(float,np.floating)):return float(value) if np.isfinite(value) else None
    if isinstance(value,np.integer):return int(value)
    return value


def source_files():
    return sorted([p.relative_to(PROJECT).as_posix() for folder in ["cp4","cp4_stage2","tests_cp4","tests_cp4_stage2"]
                   for p in (PROJECT/folder).glob("*.py")]+["run_cp4.py","run_cp4_stage2.py","validate_cp4.py","validate_cp4_stage2.py","environment_CP4_win64.txt",REFERENCE_FILE])


def check_frozen_tables(tables, stage="stage2"):
    expected=reference()[stage+"_csv_sha256"]
    require(set(tables)==set(expected),"Inventar numeric de referință incomplet: "+stage)
    for name,digest in expected.items():
        require(frame_hash(tables[name])==digest,"Rezultat numeric diferit de versiunea validată: "+stage+"/"+name)


def observation_table(inputs,models):
    arrays=inputs["arrays"]
    dates,splits=arrays["dates"],arrays["splits"]
    months=pd.to_datetime(dates).month.to_numpy()
    seasons=np.asarray(["DJF","MAM","JJA","SON"])[(months%12)//3]
    rows=[]
    # Ordine canonică independentă de ordinea încărcării modelelor din JSON/CSV.
    for identifier in sorted(models):
        model=models[identifier]
        k=model["audit"]["selected_k"]
        centers=model["audit"]["kmeans_candidates"][str(k)]["centers"]
        coordinates=arrays[identifier]
        rows.append(pd.DataFrame({**metadata(identifier),"date":dates,"split":splits,"month":months,"season":seasons,
            "selected_k":k,"cluster":model["labels"],
            "coordinate_1":coordinates[:,0],"coordinate_2":coordinates[:,1] if coordinates.shape[1]==2 else np.nan,
            "distance_to_center":centroid_distances(coordinates,centers,model["labels"]),
            "score_samples":model["samples"],"anomaly_score":-model["samples"],"decision_function":model["decision"],
            "threshold_anomaly_score":-model["audit"]["isolation"]["offset_score_samples"],
            "is_anomaly":(model["decision"]<0).astype(int)}))
    return pd.concat(rows,ignore_index=True)


def profile_table(inputs,observations,candidates):
    profiles,_=build_profiles(inputs,observations)
    profiles["stratum"]="all"
    rows=[]
    for candidate in candidates.to_dict("records"):
        identifier=candidate["case"]
        members=observations[observations.case.eq(identifier)]
        w=candidate["window"]
        frame=inputs["frames"][w]
        z=standardized(frame,inputs["records"]["cases"][w+"__TOATE"])
        labels=members.cluster.to_numpy()
        splits=members.split.to_numpy()
        months=frame.date.dt.month.to_numpy()
        seasons=np.asarray(["DJF","MAM","JJA","SON"])[(months%12)//3]
        definitions=profiles[profiles.case.eq(identifier)].drop_duplicates("variable").set_index("variable")
        for split in ["train","validation","test"]:
            for cluster in [candidate["cluster_a"],candidate["cluster_b"]]:
                for season in ["DJF","MAM","JJA","SON"]:
                    mask=(splits==split)&(labels==cluster)&(seasons==season)
                    for j,name in enumerate(FEATURES):
                        raw=frame[name].to_numpy()[mask]
                        d=definitions.loc[name]
                        rows.append({**metadata(identifier),"split":split,"cluster":cluster,"n":int(mask.sum()),
                            "variable":name,"source":d.source,"label":d.label,"unit":d.unit,
                            "mean":float(raw.mean()) if len(raw) else np.nan,
                            "median":float(np.median(raw)) if len(raw) else np.nan,
                            "std":float(raw.std(ddof=1)) if len(raw)>1 else np.nan,
                            "mean_z_train_reference":float(z[mask,j].mean()) if len(raw) else np.nan,"stratum":season})
    return pd.concat([profiles,pd.DataFrame(rows)],ignore_index=True)


def comparisons_table(inputs,main,models):
    """168 comparații: ablații/U11 și PCA–UMAP, pe fiecare split, cu acordul anomaliilor."""
    ablations=comparison_table(inputs,main,models)
    pairs=ablations[["comparison","left","right"]].to_dict("records")
    for w in ["1zi","7zile"]:
        for g in main.group.drop_duplicates():
            pairs.append(dict(comparison="PCA_vs_UMAP",left=key(w,g,"PCA"),right=key(w,g,"UMAP",11)))
    bycase=main.set_index("case")
    splits=inputs["arrays"]["splits"]
    rows=[]
    for pair in pairs:
        a,b=pair["left"],pair["right"]
        left,right=models[a],models[b]
        extra=ablations[ablations.left.eq(a)&ablations.right.eq(b)]
        for split in ["train","validation","test"]:
            mask=splits==split
            la,lb=left["labels"][mask],right["labels"][mask]
            row={**pair,"split":split,"n":int(mask.sum()),"k_left":left["audit"]["selected_k"],"k_right":right["audit"]["selected_k"],
                 "adjusted_rand":adjusted_rand_score(la,lb),"cluster_nmi":normalized_mutual_info_score(la,lb),
                 **anomaly_overlap(left["decision"][mask]<0,right["decision"][mask]<0),
                 "anomaly_spearman":spearmanr(-left["samples"][mask],-right["samples"][mask]).statistic}
            for side,identifier in [("left",a),("right",b)]:
                for name in ["silhouette","cluster_sizes","season_nmi"]:
                    row[side+"_"+name]=bycase.loc[identifier,split+"_"+name]
            for name in ["ari_same_k_left","same_k_right_eligible_train_validation",
                         "left_bootstrap_ari_mean","left_bootstrap_ari_p025","left_bootstrap_ari_p975",
                         "right_bootstrap_ari_mean","right_bootstrap_ari_p025","right_bootstrap_ari_p975",
                         "left_test_silhouette_common14","right_test_silhouette_common14"]:
                row[name]=extra.iloc[0][name] if split=="test" and len(extra) else np.nan
            rows.append(row)
    return pd.DataFrame(rows)


def consolidate(inputs,models,stored,tables):
    from cp4_stage2.comparisons import candidate_pairs
    candidates=candidate_pairs(inputs,models)
    observations=observation_table(inputs,models)
    out={n:tables[n] for n in CSV_FILES if n in tables}
    out["comparatii_ablatii.csv"]=comparisons_table(inputs,tables["tabel_principal.csv"],models)
    out["observatii_clustere_anomalii.csv"]=observations
    out["profiluri_clustere.csv"]=profile_table(inputs,observations,candidates)
    return {n:out[n] for n in CSV_FILES}


def requirement_evidence(tables):
    """Inventar verificabil în manifest; fiecare cerință are cale și rezultat numeric."""
    main=tables["tabel_principal.csv"].set_index("case")
    comparisons=tables["comparatii_ablatii.csv"]
    pca=comparisons[comparisons.comparison.eq("TOATE_vs_ERA5_MODIS")&comparisons.split.eq("test")&comparisons.left.str.endswith("__PCA")]
    return {
        "clustering":dict(files=["observatii_clustere_anomalii.csv",FIGURES[0]],result=dict(cases=28,rows=len(tables["observatii_clustere_anomalii.csv"]))),
        "anomalies":dict(files=["observatii_clustere_anomalii.csv","diagnostic_anomalii.csv",FIGURES[0]],result=dict(modis_pca_test_n=[176,206])),
        "silhouette":dict(files=["tabel_principal.csv"],result=dict(toate_test=[float(main.loc[c,"test_silhouette"]) for c in ["1zi__TOATE__PCA","1zi__TOATE__UMAP__11","7zile__TOATE__PCA","7zile__TOATE__UMAP__11"]])),
        "bootstrap":dict(files=["bootstrap_detaliat.csv","rezumat_stabilitate.csv",FIGURES[2]],result=dict(replicates=1320,configurations=44,block_days=14)),
        "seeds":dict(files=["seeduri_detaliat.csv","rezumat_stabilitate.csv"],result=dict(runs=70,pairs=140)),
        "single_vs_all":dict(files=["comparatii_ablatii.csv",FIGURES[1]],result=dict(single_sources=3)),
        "source_ablation":dict(files=["comparatii_ablatii.csv"],result=dict(removals=3)),
        "k_sensitivity":dict(files=["sensibilitate_k.csv"],result=dict(k_min=2,k_max=6,candidates=140)),
        "u11":dict(files=["comparatii_ablatii.csv"],result=dict(era5_noaa_test_pairs=4,window_test_pairs=14)),
        "central_evidence":dict(files=["structura_centrala.csv","profiluri_clustere.csv","configuratie_CP4.json",FIGURES[1]],result=dict(pca_without_noaa_ari=pca.adjusted_rand.tolist(),candidate_controls=40)),
        "cp5_decision":dict(files=["README.md","structura_centrala.csv"],result=dict(decision="pivot",common_test_days=343)),
    }


def publication_files():
    return set(source_files()) | {"outputs/CP4/"+n for n in GENERATED_FILES}


def verify_publication(project=PROJECT,check_index=False):
    project=Path(project)
    root=project/"outputs/CP4"
    manifest=json.loads((root/"manifest_CP4.json").read_text(encoding="utf-8"))
    require(set(manifest["generated_files"])==set(GENERATED_FILES),"Inventar public CP4 incorect")
    require(set(manifest["source_sha256_lf"])==set(source_files()),"Inventar cod CP4 incomplet")
    require(set(manifest["proposed_github_files"])==publication_files(),"Selecție publică CP4 incompletă")
    from cp3.delivery import verify_manifest_inventory
    cp3=json.loads((project/"outputs/CP3/manifest_CP3.json").read_text(encoding="utf-8"))
    combined=verify_manifest_inventory(cp3,project/"outputs/CP3",project/"outputs/CP2",project/"data/CP3_NOAA")|publication_files()
    require({n for n in combined if Path(n).suffix.lower()==".md"}=={"README.md"},"Markdown suplimentar")
    require(not any(n.lower().endswith((".zip",".nc",".pyc",".tmp",".bak")) or n.startswith((".local_cp2/",".venv/")) or Path(n).name.lower()=="agents.md" for n in combined),"Fișier exclus în selecție")
    if check_index:
        import subprocess
        actual=set(subprocess.check_output(["git","ls-files","-z"],cwd=project).decode().split("\0")) - {""}
        require(actual==combined,f"Inventar Git diferit; lipsă={sorted(combined-actual)}; extra={sorted(actual-combined)}")
    return combined
