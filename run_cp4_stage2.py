"""Compatibilitate CP4: reproduce livrabilul final unificat, ca run_cp4.py.

Necesită CP3 publicat, requirements_CP3.txt și mediul de randare din README.
Intermediarii se reconstruiesc în memorie; fără operații Git de scriere.
"""
import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import sys

PROJECT = Path(__file__).resolve().parent
for variable in ["NUMBA_NUM_THREADS","OMP_NUM_THREADS","OPENBLAS_NUM_THREADS","MKL_NUM_THREADS","NUMEXPR_NUM_THREADS"]:
    os.environ[variable]="1"
runtime=PROJECT/".local_cp2/c4"
runtime.mkdir(parents=True,exist_ok=True)
os.environ["MPLCONFIGDIR"]=str(runtime/"matplotlib")
os.environ["NUMBA_CACHE_DIR"]=str(runtime/"n")

import numpy as np
from cp3.io import require,save_csv,save_json,sha256
from cp4.inputs import load_inputs,protected_snapshot,check_protected,array_hash
from cp4_stage2.protocol import (GROUPS,
                                BOOTSTRAP_SEEDS,BLOCK_DAYS,SEEDS,SETTINGS)
from cp4.delivery import (CSV_FILES,FIGURES,DATA_FILES,CONTROL_FILES,ARTIFACTS,GENERATED_FILES,source_files,
                          consolidate,check_frozen_tables,publication_files,requirement_evidence,json_safe)
from cp4.analysis import analyze
from cp4.profiles import build_profiles
from cp4_stage2.representation import build_ablation
from cp4_stage2.experiments import references,bootstrap,seeds,summaries
from cp4_stage2.comparisons import comparison_table,candidate_pairs,candidate_controls,central_evidence,anomaly_diagnostics
from cp4_stage2.figures import generate,require_render_environment,render_signature
from cp4_stage2.blocks import eligible_blocks


def prepare_inputs(root,progress=print):
    inputs=load_inputs()
    signature={"cp3_npz":sha256(PROJECT/"outputs/CP3/proiectii_CP3.npz"),
               "representation_source":sha256(PROJECT/"cp4_stage2/representation.py",text=True),
               "cp3_fit_source":sha256(PROJECT/"cp3/experiment.py",text=True),
               "frames":{w:array_hash(f[list(GROUPS["TOATE"])].to_numpy()) for w,f in inputs["frames"].items()},
               "versions":{n:importlib.metadata.version(n) for n in ["numpy","scikit-learn","umap-learn","numba"]}}
    cache=PROJECT/".local_cp2/cp4_stage2_ablation"
    cache.mkdir(parents=True,exist_ok=True)
    info_path=cache/"audit.json"
    cached=json.loads(info_path.read_text(encoding="utf-8")) if info_path.exists() else {}
    if cached.get("signature")==signature and (cache/"arrays.npz").exists() and sha256(cache/"arrays.npz")==cached.get("npz_sha256"):
        with np.load(cache/"arrays.npz",allow_pickle=False) as archive:
            extra={n:archive[n] for n in archive.files}
        audits=cached["cases"]
        progress("MODIS_NOAA: reutilizare cache verificat prin hash/protocol",flush=True)
    else:
        extra,audits=build_ablation(inputs,progress)
        np.savez_compressed(cache/"arrays.npz",**extra)
        save_json(dict(signature=signature,npz_sha256=sha256(cache/"arrays.npz"),cases=audits),info_path)
    np.savez_compressed(root/"proiectii_MODIS_NOAA.npz",**extra)
    inputs["arrays"].update(extra)
    inputs["records"]["cases"].update(audits)
    return inputs,audits


def run(root):
    # Oprire înainte de orice scriere a livrabilelor, dacă randarea ar diferi.
    require_render_environment()
    root=Path(root).resolve()
    require(root==PROJECT/"outputs/CP4", "Livrabilul unificat se scrie exclusiv în outputs/CP4")
    protected=protected_snapshot()
    expected=set(GENERATED_FILES)
    root.mkdir(parents=True,exist_ok=True)
    require({p.name for p in root.iterdir() if p.is_file()}<=expected,"Ieșire cu fișiere suplimentare")
    require({p.name for p in root.iterdir() if p.is_dir()}<={"etapa1","etapa2"},"Director CP4 suplimentar")
    for folder in ["tests_cp4","tests_cp4_stage2"]:
        result=subprocess.run([sys.executable,"-X","utf8","-B","-m","unittest","discover","-s",folder,"-v"],
                              cwd=PROJECT,capture_output=True,encoding="utf-8",timeout=180)
        require(result.returncode==0,result.stdout+result.stderr)
        print(result.stderr[-180:],flush=True)
    inputs,ablation=prepare_inputs(root)
    first_tables,first_audits=analyze(inputs,SETTINGS)
    first_tables["profiluri_clustere.csv"],first_tables["sezonalitate_clustere.csv"]=build_profiles(inputs,first_tables["apartenenta_clustere.csv"])
    check_frozen_tables(first_tables,"stage1")
    main,grid,models,stored,audits=references(inputs,stage1=(first_tables,first_audits))
    # Perechile candidate se fixează înainte de bootstrap și înainte de analiza descriptivă test.
    candidates=candidate_pairs(inputs,models)
    boot,replicates=bootstrap(inputs,models)
    stored.update(replicates)
    seed_rows=seeds(inputs,models,stored)
    main,grid,stability=summaries(main,grid,boot,seed_rows)
    evidence,profiles,cross=central_evidence(inputs,models,stored,candidates)
    diagnostic,overlap=anomaly_diagnostics(inputs,models)
    tables={"tabel_principal.csv":main,"ablatii.csv":comparison_table(inputs,main,models),
            "sensibilitate_k.csv":grid,"bootstrap_detaliat.csv":boot,"seeduri_detaliat.csv":seed_rows,
            "rezumat_stabilitate.csv":stability,"candidati_structura.csv":candidate_controls(inputs,models,stored,candidates),
            "structura_centrala.csv":evidence,"profiluri_structura.csv":profiles,"intersectii_clustere.csv":cross,
            "diagnostic_anomalii.csv":diagnostic,"acord_anomalii.csv":overlap}
    check_frozen_tables(tables)
    public=consolidate(inputs,models,stored,tables)
    for name,frame in public.items():save_csv(frame,root/name)
    np.savez_compressed(root/"replicari_CP4.npz",**stored)
    configuration=dict(stage="CP4 final — livrabil unificat",settings=SETTINGS.dictionary(),
        groups=GROUPS,umap_seeds=SEEDS,bootstrap_seeds=list(BOOTSTRAP_SEEDS),block_calendar_days=BLOCK_DAYS,
        eligible_train_block_count=len(eligible_blocks(inputs["arrays"]["dates"],inputs["arrays"]["splits"])),
        calendar=inputs["records"]["protocol"],reference_cases=audits,ablation_cases=ablation,
        projection_array_sha256={n:array_hash(a) for n,a in inputs["arrays"].items()},
        methods=dict(
            bootstrap="Moving-block bootstrap cu înlocuire, 14 zile calendaristice consecutive, numai train; nu traversează goluri. 30 seed-uri 41001…41030. Se trunchiază numai ultimul bloc la n_train=1041. Aceleași extrageri pentru toate configurațiile. KMeans seed 11 și proiecțiile sunt fixe.",
            bootstrap_limits="Condiționat pe scaler/PCA/UMAP deja ajustate pe train: nu estimează incertitudinea întregului pipeline. Blocurile valide pot subreprezenta zilele de lângă goluri/margini. Lungimea 14 este prestabilită, fără optimizare. Percentilele descriu variația experimentelor, nu garantează IC pentru zile independente.",
            degeneracy="Se raportează separat grupurile goale și singleton în eșantionul train și în test. Silhouette rămâne definit dacă sunt între 2 și n_test-1 grupuri ocupate, inclusiv cu grupuri cerute absente; altfel N/A. ARI matematic definit se păstrează, inclusiv partiții degenerate.",
            seeds="PCA deterministă; UMAP seed-uri CP3 11/22/33/44/55, KMeans train seed 11, k fixat la seed 11. Cinci silhouette, cinci ARI față de referință (unul trivial=1), zece ARI între perechi. Perechile nu sunt independente; media/SD/min/max sunt descriptive.",
            ablation="Numai MODIS_NOAA este nou: StandardScaler și PCA full ajustate pe train, UMAP cu protocol CP3 identic, transform separat validation/test. Toate cele 1726 zile comune CP3, fără VIIRS, fără imputare, fără modificarea D−1.",
            k="k=2…6; regula și eligibilitatea etapei 1 rămân identice. Test la toate k este numai descriptiv; nu schimbă k selectat. Bootstrap la k selectat pentru toate sursele și toate k pentru TOATE.",
            candidates="Câte o pereche de clustere TOATE/configurație, aleasă exclusiv train+validation: maximizează minimul dintre mediile fracțiilor cross-pair reunite de cele trei surse individuale în train și validation. Egalități: IDs crescătoare. Exploratoriu, fără test de semnificație sau prag optimizat.",
            central="Fracția cross-pair reunită = probabilitatea ca două zile din perechea de grupuri TOATE să primească aceeași etichetă într-o sursă. Separarea bootstrap și seed este 1 minus coapartenența cross-pair; se raportează și coeziunea internă. Fiecare pereche aleasă pe train/validation este verificată în PCA și UMAP, k=2…6, inclusiv în bootstrap, fără reselecție. Comparații la același k și în 14D standardizat cu scaler train; profiluri originale și în fiecare anotimp. NMI sezon și ARI stratificat sunt descriptive, fără eliminarea completă a sezonalității.",
            anomaly="Isolation Forest contamination=0.05, offset numai train. Scor mare=-score_samples înseamnă mai anormal. Proporția test nu este fixată la 5%. Repetițiile MODIS, scorurile pe split și NDVI/LST sunt explicite. Anomaliile nu sunt incendii sau clase de risc.",
            interpretation="Silhouette din geometrii diferite nu demonstrează superioritatea unei surse. Diferențe între partiții/profiluri și persistența unui grup nu demonstrează unicitatea fuziunii. Testul este verificare finală descriptivă, fără selecție sau afirmații cauzale."),
        method_sources=dict(moving_blocks="https://bashtage.github.io/arch/bootstrap/generated/arch.bootstrap.MovingBlockBootstrap.html",
                            umap_limitations="https://umap-learn.readthedocs.io/en/latest/clustering.html",
                            ari="https://scikit-learn.org/1.5/modules/generated/sklearn.metrics.adjusted_rand_score.html"),
        central_structure=dict(candidates=json_safe(candidates.to_dict("records")),
                               controls=json_safe(tables["candidati_structura.csv"].to_dict("records")),
                               intersections=json_safe(cross.to_dict("records"))),
        reproduction=dict(environment="requirements_CP3.txt",standard="python -B run_cp4.py",
                          validation="python -B validate_cp4.py --full-replay",tests="python -B -m unittest discover -s tests_cp4_stage2 -v"))
    save_json(configuration,root/"configuratie_CP4.json")
    generate(inputs,models,tables,root)
    check_protected(protected)
    manifest=dict(publication="local only; no Git operations",protected_cp1_cp3_sha256_lf=protected,
                  render_environment=render_signature(),
                  source_sha256_lf={n:sha256(PROJECT/n,text=True) for n in source_files()},
                  output_sha256={n:sha256(root/n,text=Path(n).suffix not in [".png",".npz"]) for n in ARTIFACTS},
                  generated_files=sorted(expected),proposed_github_files=sorted(publication_files()),
                  requirement_evidence=requirement_evidence(public),
                  versions={n:importlib.metadata.version(n) for n in ["numpy","pandas","scipy","scikit-learn","umap-learn","numba","matplotlib"]})
    save_json(manifest,root/"manifest_CP4.json")
    from cp4_stage2.validation import validate
    report=validate(root)
    save_json(report,root/"validare_CP4.json")
    print(json.dumps(report,ensure_ascii=False),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir",type=Path,default=PROJECT/"outputs/CP4")
    args=parser.parse_args()
    run(args.output_dir)
