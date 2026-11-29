"""Verificare pe fișierele salvate, cu refit train și metrici sklearn independente."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.spatial.distance import cdist
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import adjusted_rand_score,silhouette_score
from threadpoolctl import threadpool_limits

from cp3.io import require,read_csv,sha256
from cp3.experiment import fit_umap,key
from cp4.config import PROJECT
from cp4.inputs import load_inputs,check_protected,array_hash
from cp4.analysis import kmeans_model,isolation_model,standardized
from cp4.metrics import choose_k
from .protocol import (SETTINGS,GROUPS,
                       WINDOWS,METHODS,SEEDS,BOOTSTRAP_SEEDS,describe)
from cp4.delivery import (CSV_FILES as TABLES,FIGURES,DATA_FILES,CONTROL_FILES,source_files,ARTIFACTS,
                         reference,frame_hash,json_hash,check_frozen_tables,consolidate,requirement_evidence,verify_publication)
from .blocks import all_draws,eligible_blocks
from .experiments import predict
from .comparisons import comparison_table,candidate_pairs,candidate_controls,central_evidence,anomaly_diagnostics


def close(a,b,message="Valori numerice diferite",tol=2e-12):
    require(np.allclose(np.asarray(a,dtype=float),np.asarray(b,dtype=float),rtol=tol,atol=tol,equal_nan=True),message)


def same_frame(actual,expected,name):
    require(list(actual.columns)==list(expected.columns) and len(actual)==len(expected),"Structură tabel diferită: "+name)
    for column in actual:
        a,b=actual[column],expected[column]
        if column=="umap_seed":
            # CSV nu păstrează diferența de dtype dintre int/None și float/NaN.
            require(np.array_equal(np.asarray(a,dtype=float),np.asarray(b,dtype=float),equal_nan=True),name+" / "+column)
        elif pd.api.types.is_numeric_dtype(b) or pd.api.types.is_bool_dtype(b):
            close(a,b,name+" / "+column)
        else:
            require(a.fillna("").astype(str).tolist()==b.fillna("").astype(str).tolist(),name+" / "+column)


def check_stat_columns(row,prefix,values):
    for name,value in describe(values).items():close(row[prefix+"_"+name],value,"Rezumat distribuție diferit: "+prefix+"_"+name)


def independent_silhouette(values,labels):
    # Distanțe euclidiene float64 explicite: duplicatele au distanță exact zero,
    # fără anularea numerică din formula normelor pătratice a backend-ului BLAS.
    values=np.asarray(values,dtype=float)
    return silhouette_score(cdist(values,values),labels,metric="precomputed") if 2<=len(np.unique(labels))<len(labels) else np.nan


def validate(root,full_replay=False):
    root=Path(root)
    manifest=json.loads((root/"manifest_CP4.json").read_text(encoding="utf-8"))
    config=json.loads((root/"configuratie_CP4.json").read_text(encoding="utf-8"))
    frozen=reference()
    require(manifest.get("render_environment")==frozen["render_environment"],"Proveniența randării PNG diferă de referință")
    check_protected(manifest["protected_cp1_cp3_sha256_lf"])
    expected=set(TABLES+FIGURES+DATA_FILES+CONTROL_FILES)
    files={p.name for p in root.iterdir() if p.is_file()}
    require({p.name for p in root.iterdir() if p.is_dir()}<={"etapa1","etapa2"},"Director CP4 suplimentar")
    require(files<=expected and expected-{CONTROL_FILES[1]}<=files,"Inventar CP4 etapa 2 diferit")
    require(set(manifest["generated_files"])==expected,"Inventar manifest diferit")
    require(set(manifest["source_sha256_lf"])==set(source_files()),"Inventar surse diferit")
    for n,value in manifest["source_sha256_lf"].items():require(sha256(PROJECT/n,text=True)==value,"Sursă modificată: "+n)
    require(set(manifest["output_sha256"])==set(TABLES+FIGURES+DATA_FILES),"Artefacte lipsă din manifest")
    for n,value in manifest["output_sha256"].items():
        require(sha256(root/n,text=Path(n).suffix not in [".png",".npz"])==value,"Artefact modificat: "+n)
    require(config["block_calendar_days"]==14 and config["bootstrap_seeds"]==list(BOOTSTRAP_SEEDS)
            and config["umap_seeds"]==SEEDS and config["settings"]==json.loads(json.dumps(SETTINGS.dictionary())),"Protocol alterat")
    inputs=load_inputs()
    with np.load(root/"proiectii_MODIS_NOAA.npz",allow_pickle=False) as arc:extra={n:arc[n] for n in arc.files}
    verify_arrays(extra,frozen["projection_arrays"])
    require(set(extra)=={"dates","splits"}|{key(w,"MODIS_NOAA",m,seed) for w in WINDOWS for m in METHODS for seed in ([None] if m=="PCA" else SEEDS)},"Inventar ablație diferit")
    for n in ["dates","splits"]:require(np.array_equal(extra[n],inputs["arrays"][n]),"Calendar ablație diferit")
    inputs["arrays"].update(extra)
    inputs["records"]["cases"].update(config["ablation_cases"])
    arrays=inputs["arrays"]
    dates,splits=arrays["dates"],arrays["splits"]
    masks={s:splits==s for s in ["train","validation","test"]}
    require(len(dates)==1726 and {s:int(m.sum()) for s,m in masks.items()}=={"train":1041,"validation":342,"test":343},"Calendar comun diferit")
    require(set(config["projection_array_sha256"])==set(arrays),"Inventar proiecții incomplet")
    for n,a in arrays.items():require(array_hash(a)==config["projection_array_sha256"][n],"Hash proiecție diferit: "+n)
    umap_replays=0
    with threadpool_limits(limits=1):
        for w in WINDOWS:
            audit=config["ablation_cases"][w+"__MODIS_NOAA"]
            raw=inputs["frames"][w][GROUPS["MODIS_NOAA"]].to_numpy(dtype=float)
            scaler=StandardScaler().fit(raw[masks["train"]])
            for n,v in [("mean",scaler.mean_),("var",scaler.var_),("scale",scaler.scale_)]:close(audit["scaler"][n],v)
            require(audit["fit_split"]=="train" and audit["n_train"]==1041 and audit["scaler"]["n_samples_seen"]==1041,"Fit ablație în afara train")
            require(audit["fit_dates_sha256"]==inputs["records"]["protocol"]["train_dates_sha256"],"Date train ablație diferite")
            z=scaler.transform(raw)
            pca=PCA(n_components=5,svd_solver="full").fit(z[masks["train"]])
            close(pca.transform(z)[:,:2],arrays[key(w,"MODIS_NOAA","PCA")])
            for seed in SEEDS:
                info=audit["umap"][str(seed)]
                require(info["fit_input_float32_sha256"]==array_hash(z[masks["train"]].astype(np.float32)) and info["fit_n_samples"]==1041,"Intrări UMAP nu sunt train")
                require(info["parameters"]["random_state"]==seed and info["parameters"]["transform_seed"]==seed and info["transform_splits"]==["validation","test"],"Seed/protocol UMAP diferit")
                require(info["embedding_sha256"]==array_hash(arrays[key(w,"MODIS_NOAA","UMAP",seed)]),"Hash UMAP ablație diferit")
                if full_replay:
                    print(f"Validare replay UMAP nou {w} seed={seed}",flush=True)
                    indices={s:np.flatnonzero(m) for s,m in masks.items()}
                    replay,_=fit_umap(z[masks["train"]],{s:z[m] for s,m in masks.items()},2,seed,indices)
                    require(np.array_equal(replay,arrays[key(w,"MODIS_NOAA","UMAP",seed)]),"UMAP seed fix nereproductibil")
                    umap_replays+=1
    with np.load(root/"replicari_CP4.npz",allow_pickle=False) as arc:stored={n:arc[n] for n in arc.files}
    verify_arrays(stored,frozen["replicate_arrays"])
    for n in ["dates","splits"]:require(np.array_equal(stored[n],arrays[n]),"Calendar replicări diferit")
    draws=all_draws(dates,splits)
    require(np.array_equal(stored["bootstrap_train_indices"],draws),"Extrageri bootstrap nereproductibile")
    require(np.all(splits[draws]=="train") and draws.shape==(30,1041),"Leakage sau lungime bootstrap diferită")
    require(len(eligible_blocks(dates,splits))==config["eligible_train_block_count"],"Blocuri train diferite")
    tables={n:read_csv(root/n) for n in TABLES}
    main,grid,boot,seedrows=(tables[n] for n in ["tabel_principal.csv","sensibilitate_k.csv","bootstrap_detaliat.csv","seeduri_detaliat.csv"])
    require(len(main)==28 and len(grid)==140 and len(boot)==1320 and len(seedrows)==210,"Număr experimente diferit")
    require(not main.case.duplicated().any() and not grid.duplicated(["case","k"]).any()
            and not boot.duplicated(["case","k","replicate"]).any(),"Experimente duplicate")
    require(set(main.case)=={key(w,g,m,11 if m=="UMAP" else None) for w in WINDOWS for g in GROUPS for m in METHODS},"Configurații lipsă")
    models={}
    old_audits={n:config["reference_cases"][n] for n in frozen["stage1_cases"]}
    require(json_hash(old_audits)==frozen["stage1_audits_sha256"],"Modelele/candidații originali au fost modificați")
    expected_npz={"dates","splits","bootstrap_train_indices"}
    ref_replays,bootstrap_replays,seed_replays=0,0,0
    with threadpool_limits(limits=1):
        for row in main.to_dict("records"):
            identifier=row["case"]
            audit=config["reference_cases"][identifier]
            labels=stored["reference_labels__"+identifier]
            sample=stored["reference_score_samples__"+identifier]
            k=int(row["selected_k"])
            values=arrays[identifier]
            require(k==audit["selected_k"],"k diferit de audit")
            require(audit["fit_split"]=="train" and audit["fit_n_samples"]==1041 and audit["fit_coordinates_sha256"]==array_hash(values[masks["train"]]),"Fit referință diferit de train")
            require(np.array_equal(labels,predict(values,audit["kmeans_candidates"][str(k)]["centers"])),"Etichete referință diferite")
            detector=isolation_model(SETTINGS).fit(values[masks["train"]])
            close(sample,detector.score_samples(values),"Scoruri IF nereproductibile")
            close(audit["isolation"]["offset_score_samples"],detector.offset_)
            require(audit["isolation"]["parameters"]==detector.get_params() and audit["isolation"]["fit_n_samples"]==1041,"Parametri IF modificați")
            offset=audit["isolation"]["offset_score_samples"]
            close(offset,np.percentile(sample[masks["train"]],5),"Prag IF nu este percentila train")
            models[identifier]=dict(labels=labels,samples=sample,decision=sample-offset,audit=audit)
            expected_npz|={"reference_labels__"+identifier,"reference_score_samples__"+identifier}
            for s,mask in masks.items():
                counts=np.bincount(labels[mask],minlength=k)
                require(json.loads(row[s+"_cluster_sizes"])==counts.tolist(),"Mărimi clustere diferite")
                close(row[s+"_silhouette"],independent_silhouette(values[mask],labels[mask]))
                close(row[s+"_anomalies_n"],np.sum(sample[mask]<offset))
                close(row[s+"_anomalies_pct"],np.mean(sample[mask]<offset)*100)
                from sklearn.metrics import normalized_mutual_info_score
                months=pd.to_datetime(dates[mask]).month.to_numpy()
                close(row[s+"_season_nmi"],normalized_mutual_info_score((months%12)//3,labels[mask]))
                for group,column in [(row["group"],"silhouette_original_group"),("TOATE","silhouette_common14")]:
                    if s!="train":
                        z=standardized(inputs["frames"][row["window"]],inputs["records"]["cases"][row["window"]+"__"+group])
                        close(row[s+"_"+column],independent_silhouette(z[mask],labels[mask]))
            candidate_rows=grid[grid.case.eq(identifier)]
            require(set(candidate_rows.k)==set(SETTINGS.k_values),"Candidați k lipsă")
            for cand in candidate_rows.to_dict("records"):
                ck=int(cand["k"])
                centers=audit["kmeans_candidates"][str(ck)]["centers"]
                require(audit["kmeans_candidates"][str(ck)]["parameters"]==kmeans_model(ck,SETTINGS).get_params(),"Parametri candidat modificați")
                require(audit["kmeans_candidates"][str(ck)]["fit_n_samples"]==1041,"Candidat ajustat în afara train")
                eligible=True
                for s,mask in masks.items():
                    cl=predict(values[mask],centers)
                    counts=np.bincount(cl,minlength=ck)
                    close(cand[s+"_silhouette"],independent_silhouette(values[mask],cl))
                    unique,first,inverse=np.unique(values[mask],axis=0,return_index=True,return_inverse=True)
                    require(np.array_equal(cl[first][inverse],cl),"Duplicate împărțite între clustere")
                    close(cand[s+"_silhouette_unique"],independent_silhouette(unique,cl[first]))
                    require(cand[s+"_n_unique_coordinates"]==len(unique) and cand[s+"_n_observations"]==int(mask.sum()),"Suport candidat incorect")
                    require(json.loads(cand[s+"_cluster_sizes"])==counts.tolist(),"Mărimi candidat diferite")
                    require(cand[s+"_empty_clusters"]==np.sum(counts==0),"Clustere absente ascunse")
                    require(cand[s+"_min_cluster_n"]==counts.min() and cand[s+"_singleton_clusters"]==np.sum(counts==1),"Grupuri mici ascunse")
                    if s!="test":eligible=eligible and counts.min()>=2
                require(bool(cand["selection_eligible"])==bool(eligible),"Eligibilitate k incorectă")
                require(bool(cand["selected"])==(ck==k),"Selecție k diferită")
            require(choose_k(candidate_rows.to_dict("records"))==k,"k nu maximizează validation eligibil")
            model=kmeans_model(k,SETTINGS).fit(values[masks["train"]])
            require(np.array_equal(model.predict(values),labels),"Referință nereproductibilă numai train")
            ref_replays+=1
        expected_boot={(r["case"],k) for r in main.to_dict("records") for k in
                       (SETTINGS.k_values if r["group"]=="TOATE" else [int(r["selected_k"])])}
        require(set(zip(boot.case,boot.k))==expected_boot,"Configurații bootstrap lipsă/suplimentare")
        for (identifier,k),part in boot.groupby(["case","k"],sort=False):
            part=part.sort_values("replicate")
            k=int(k)
            require(part.replicate.tolist()==list(range(30)) and part.bootstrap_seed.tolist()==list(BOOTSTRAP_SEEDS),"Replicări/seed-uri bootstrap lipsă")
            values=arrays[identifier]
            labels=stored[f"bootstrap_labels__{identifier}__k{k}"]
            centers=stored[f"bootstrap_centers__{identifier}__k{k}"]
            require(labels.shape==(30,343) and centers.shape==(30,k,values.shape[1]),"Formă replicări diferită")
            expected_npz|={f"bootstrap_labels__{identifier}__k{k}",f"bootstrap_centers__{identifier}__k{k}"}
            ref=predict(values[masks["test"]],config["reference_cases"][identifier]["kmeans_candidates"][str(k)]["centers"])
            for r,record in enumerate(part.to_dict("records")):
                require(record["indices_sha256"]==array_hash(draws[r]) and record["n_fit"]==1041,"Intrări bootstrap diferite")
                require(np.array_equal(predict(values[masks["test"]],centers[r]),labels[r]),"Etichete bootstrap diferite de centroizi")
                close(record["ari_reference"],adjusted_rand_score(ref,labels[r]))
                close(record["silhouette"],independent_silhouette(values[masks["test"]],labels[r]))
                tc=np.bincount(predict(values[draws[r]],centers[r]),minlength=k)
                ec=np.bincount(labels[r],minlength=k)
                require(json.loads(record["train_cluster_sizes"])==tc.tolist() and json.loads(record["cluster_sizes"])==ec.tolist(),"Mărimi bootstrap diferite")
                degenerate=np.count_nonzero(tc)<k or np.any(tc==1) or np.count_nonzero(ec)<k or np.any(ec==1)
                require(bool(record["degenerate"])==bool(degenerate),"Degenerare bootstrap ascunsă")
                if full_replay or r==0:
                    replay=kmeans_model(k,SETTINGS).fit(values[draws[r]])
                    require(np.array_equal(replay.predict(values[masks["test"]]),labels[r]),"Bootstrap seed fix nereproductibil")
                    close(replay.cluster_centers_,centers[r])
                    bootstrap_replays+=1
            row=grid[grid.case.eq(identifier)&grid.k.eq(k)].iloc[0]
            for metric,prefix in [("ari_reference","bootstrap_ari"),("silhouette","bootstrap_silhouette")]:
                check_stat_columns(row,prefix,part[metric])
                selected=main[main.case.eq(identifier)&main.selected_k.eq(k)]
                if len(selected):check_stat_columns(selected.iloc[0],prefix,part[metric])
            selected=main[main.case.eq(identifier)&main.selected_k.eq(k)]
            if len(selected):require(selected.iloc[0].bootstrap_degenerate_n==int(part.degenerate.sum()),"Rezumat degenerare diferit")
        for w in WINDOWS:
            for g in GROUPS:
                identifier=key(w,g,"UMAP",11)
                k=config["reference_cases"][identifier]["selected_k"]
                labels_by_seed={}
                part=seedrows[seedrows.case.eq(identifier)]
                require(len(part[part.kind.eq("run")])==5 and len(part[part.kind.eq("pair")])==10,"Rulări/perechi seed lipsă")
                for seed in SEEDS:
                    sid=key(w,g,"UMAP",seed)
                    labels=stored["seed_labels__"+sid]
                    centers=stored["seed_centers__"+sid]
                    expected_npz|={"seed_labels__"+sid,"seed_centers__"+sid}
                    model=kmeans_model(k,SETTINGS).fit(arrays[sid][masks["train"]])
                    require(np.array_equal(model.predict(arrays[sid]),labels),"UMAP seed KMeans nu reproduce train-only")
                    close(model.cluster_centers_,centers)
                    seed_replays+=1
                    labels_by_seed[seed]=labels[masks["test"]]
                    record=part[part.kind.eq("run")&part.seed_a.eq(seed)].iloc[0]
                    close(record["silhouette"],independent_silhouette(arrays[sid][masks["test"]],labels_by_seed[seed]))
                    close(record["ari_reference"],adjusted_rand_score(models[identifier]["labels"][masks["test"]],labels_by_seed[seed]))
                    require(record["k"]==k,"k reselectat pentru seed")
                pairs=part[part.kind.eq("pair")]
                require(not pairs.duplicated(["seed_a","seed_b"]).any(),"Perechi seed duplicate")
                for record in pairs.to_dict("records"):
                    close(record["ari_between_seeds"],adjusted_rand_score(labels_by_seed[int(record["seed_a"])],labels_by_seed[int(record["seed_b"])]))
                for kind,metric,prefix in [("run","silhouette","seed_silhouette"),("run","ari_reference","seed_ari_reference"),("pair","ari_between_seeds","seed_pair_ari")]:
                    check_stat_columns(main[main.case.eq(identifier)].iloc[0],prefix,part.loc[part.kind.eq(kind),metric])
    # Valorile originale raportate în etapa 1 sunt conservate, nu doar fișierele originale.
    for name,frame in [("stage1_summary",main),("stage1_grid",grid)]:
        spec=frozen[name]
        subset=frame[frame.case.isin(frozen["stage1_cases"])].sort_values(spec["sort_by"]).reset_index(drop=True)
        require(frame_hash(subset[spec["columns"]])==spec["sha256"],"Valori etapa 1 modificate: "+name)
    stability=tables["rezumat_stabilitate.csv"]
    require(len(stability)==130 and not stability.duplicated(["case","k","experiment","metric"]).any(),"Rezumat stabilitate incomplet")
    for row in stability.to_dict("records"):
        if row["experiment"]=="temporal_bootstrap":
            part=boot[boot.case.eq(row["case"])&boot.k.eq(row["k"])]
            require(row["metric"] in ["ari_reference","silhouette"] and len(part)==30,"Rezumat bootstrap invalid")
            require(row["n_degenerate"]==int(part.degenerate.sum()),"Număr degenerări diferit")
        else:
            part=seedrows[seedrows.case.eq(row["case"])&seedrows.kind.eq("pair" if row["metric"]=="ari_between_seeds" else "run")]
            require(row["metric"] in ["ari_reference","silhouette","ari_between_seeds"],"Metrică seed invalidă")
        for name,value in describe(part[row["metric"]]).items():close(row[name],value,"Rezumat stabilitate diferit")
    require(set(stored)==expected_npz,"Inventar replicări NPZ diferit")
    candidates=candidate_pairs(inputs,models)
    public=tables
    ev,pr,cr=central_evidence(inputs,models,stored,candidates)
    diag,overlap=anomaly_diagnostics(inputs,models)
    legacy={n:public[n] for n in frozen["stage2_csv_sha256"] if n in public}
    legacy.update({"ablatii.csv":comparison_table(inputs,main,models),"candidati_structura.csv":candidate_controls(inputs,models,stored,candidates),
                   "profiluri_structura.csv":pr,"intersectii_clustere.csv":cr,"acord_anomalii.csv":overlap})
    # Comparația cu referința înghețată include TOATE cele 12 tabele validate anterior.
    check_frozen_tables(legacy)
    for name,frame in consolidate(inputs,models,stored,legacy).items():same_frame(public[name],frame,name)
    # Legături explicite între dovezile istorice și tabelele consolidate.
    profiles=public["profiluri_clustere.csv"].set_index(["case","split","stratum","cluster","variable"])
    require(profiles.index.is_unique,"Profiluri duplicate")
    for row in pr.itertuples():
        a=profiles.loc[(row.case,row.split,row.stratum,row.cluster_a,row.feature)]
        b=profiles.loc[(row.case,row.split,row.stratum,row.cluster_b,row.feature)]
        require(a.n==row.n_a and b.n==row.n_b,"Suportul contrastului s-a pierdut la consolidare")
        close(a["mean"],row.mean_a);close(b["mean"],row.mean_b)
        close(b.mean_z_train_reference-a.mean_z_train_reference,row.difference_z_train)
    comparisons=public["comparatii_ablatii.csv"].set_index(["left","right","split"])
    require(comparisons.index.is_unique,"Comparații duplicate")
    for row in overlap.itertuples():
        actual=comparisons.loc[(row.pca_case,row.umap_case,row.split)]
        for name in ["n_left","n_right","n_both","n_union","jaccard","agreement_pct"]:close(actual[name],getattr(row,name))
    for row in legacy["ablatii.csv"].itertuples():
        actual=comparisons.loc[(row.left,row.right,"test")]
        close(actual.adjusted_rand,row.ari_test);close(actual.cluster_nmi,row.nmi_test)
        close(actual.ari_same_k_left,row.ari_same_k_left)
    same_frame(public["structura_centrala.csv"],ev,"structura centrală")
    same_frame(public["diagnostic_anomalii.csv"],diag,"diagnostic anomalii")
    same_frame(pd.DataFrame(config["central_structure"]["controls"]),legacy["candidati_structura.csv"],"controale centrale")
    same_frame(pd.DataFrame(config["central_structure"]["intersections"]),cr,"intersecții centrale")
    require(manifest["requirement_evidence"]==requirement_evidence(public),"Cerință fără dovadă numerică")
    verify_publication()
    # Reconstituire în memorie a celor opt tabele inițiale: verificările etapei 1
    # rămân active, fără publicarea sau citirea unui director intermediar.
    from cp4.analysis import analyze
    from cp4.profiles import build_profiles
    first_tables,_=analyze(inputs,SETTINGS,lambda *a,**k:None)
    first_tables["profiluri_clustere.csv"],first_tables["sezonalitate_clustere.csv"]=build_profiles(inputs,first_tables["apartenenta_clustere.csv"])
    check_frozen_tables(first_tables,"stage1")
    for row in first_tables["comparatii_configuratii.csv"].itertuples():
        index=(row.left,row.right,row.split)
        if index not in comparisons.index:index=(row.right,row.left,row.split)
        actual=comparisons.loc[index]
        for name in ["adjusted_rand","cluster_nmi","anomaly_spearman","jaccard","n_both","n_union"]:
            close(actual[name],getattr(row,name))
    observations=public["observatii_clustere_anomalii.csv"]
    calendar=observations.groupby(["case","split","cluster","month"]).size()
    sizes=observations.groupby(["case","split","cluster"]).size()
    for row in first_tables["sezonalitate_clustere.csv"].itertuples():
        require(calendar.get((row.case,row.split,row.cluster,row.month),0)==row.n_days and
                sizes.get((row.case,row.split,row.cluster),0)==row.n_cluster,"Sezonalitatea s-a pierdut la consolidare")
    # Cazul defavorabil cunoscut rămâne explicit: 6 cerute, 5 ocupate pe test.
    row=grid[grid.case.eq("7zile__MODIS__UMAP__11")&grid.k.eq(6)].iloc[0]
    require(row["test_empty_clusters"]==1 and row["test_realized_clusters"]==5,"Caz MODIS k=6 ascuns")
    from PIL import Image
    for name in FIGURES:
        require(sha256(root/name)==frozen["png_sha256"][name],"PNG diferit de figura revizuită: "+name)
        with Image.open(root/name) as image:
            require(min(image.size)>=1000,"Figură prea mică")
            image.verify()
    check_protected(manifest["protected_cp1_cp3_sha256_lf"])
    return dict(status="passed",protected_cp1_cp3_files=len(manifest["protected_cp1_cp3_sha256_lf"]),
                scientific_reference_tables_verified=20,common_days=1726,
                train_days=1041,validation_days=342,test_days=343,reference_cases=28,k_candidates=140,
                bootstrap_configurations=44,bootstrap_replicates=1320,bootstrap_train_only=True,
                bootstrap_refits_replayed=bootstrap_replays,reference_train_refits=ref_replays,
                seed_train_refits=seed_replays,umap_new_projection_replays=umap_replays,
                isolation_train_refits=28,seed_runs=70,seed_pairs=140,csv_files=10,png_files=3,
                observation_rows=48328,profile_rows=len(public["profiluri_clustere.csv"]),comparison_rows=168,
                reviewed_png_bytes_identical=True,requirements_verified=11,full_replay=full_replay)


def verify_arrays(arrays,expected):
    require(set(arrays)==set(expected),"Inventar NPZ diferit de referința validată")
    for name,info in expected.items():
        require(array_hash(arrays[name])==info["sha256"] and list(arrays[name].shape)==info["shape"] and str(arrays[name].dtype)==info["dtype"],"Array modificat: "+name)
