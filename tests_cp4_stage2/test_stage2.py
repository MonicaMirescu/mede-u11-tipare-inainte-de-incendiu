"""Teste metodologice: calendar real, train-only, etichete și selecție fără test."""
import copy
from dataclasses import replace
import os
import unittest
from unittest.mock import patch

for variable in ["NUMBA_NUM_THREADS","OMP_NUM_THREADS","OPENBLAS_NUM_THREADS","MKL_NUM_THREADS","NUMEXPR_NUM_THREADS"]:
    os.environ[variable]="1"

import numpy as np
import pandas as pd
from sklearn.metrics import adjusted_rand_score, silhouette_score

from cp3.config import FEATURES
from cp4.metrics import SilhouetteSpace
from cp4_stage2.blocks import eligible_blocks,draw_indices,all_draws,coassignment,within_assignment
from cp4_stage2.protocol import BOOTSTRAP_SEEDS,SEEDS,GROUPS,describe
from cp4_stage2.representation import build_ablation
from cp4_stage2.comparisons import candidate_pairs
from cp4_stage2.experiments import bootstrap
from cp4.config import Settings
from cp4.analysis import kmeans_model
from cp3.experiment import key


class BlocksTest(unittest.TestCase):
    def setUp(self):
        self.dates=np.arange(np.datetime64("2020-01-01"),np.datetime64("2020-03-21")).astype("U10")
        self.splits=np.array(["train"]*60+["validation"]*10+["test"]*10)

    def test_calendar_consecutive(self):
        blocks=eligible_blocks(self.dates,self.splits)
        self.assertEqual(blocks.shape,(47,14))
        for block in blocks:self.assertTrue(np.all(np.diff(self.dates[block].astype("datetime64[D]")).astype(int)==1))

    def test_never_bridges_gaps(self):
        dates=np.delete(self.dates,20)
        splits=np.delete(self.splits,20)
        for block in eligible_blocks(dates,splits):
            self.assertTrue(np.all(np.diff(dates[block].astype("datetime64[D]")).astype(int)==1))

    def test_never_leaves_train(self):
        indices=draw_indices(self.dates,self.splits,41001)
        self.assertEqual(len(indices),60)
        self.assertTrue(np.all(self.splits[indices]=="train"))

    def test_resamples_with_replacement(self):
        blocks=eligible_blocks(self.dates,self.splits)
        indices=draw_indices(self.dates,self.splits,41001)
        self.assertTrue(len(np.unique(indices))<60)
        for start in range(0,56,14):self.assertTrue(any(np.array_equal(indices[start:start+14],b) for b in blocks))

    def test_last_block_truncated_only(self):
        indices=draw_indices(self.dates,self.splits,41001)
        self.assertEqual(len(indices[-4:]),4)
        self.assertTrue(np.all(np.diff(indices[-4:])==1))

    def test_fixed_seed_exact(self):
        np.testing.assert_array_equal(draw_indices(self.dates,self.splits,41001),draw_indices(self.dates,self.splits,41001))

    def test_other_seed_changes_sample(self):
        self.assertFalse(np.array_equal(draw_indices(self.dates,self.splits,41001),draw_indices(self.dates,self.splits,41002)))

    def test_test_dates_do_not_change_draws(self):
        changed=self.dates.copy()
        changed[-10:]=np.arange(np.datetime64("2021-01-01"),np.datetime64("2021-01-11")).astype("U10")
        np.testing.assert_array_equal(draw_indices(self.dates,self.splits,41001),draw_indices(changed,self.splits,41001))

    def test_declared_thirty_seeds(self):
        self.assertEqual(len(set(BOOTSTRAP_SEEDS)),30)
        self.assertEqual(all_draws(self.dates,self.splits).shape,(30,60))

    def test_unsorted_or_repeated_dates_rejected(self):
        bad=self.dates.copy();bad[1]=bad[0]
        with self.assertRaises(ValueError):eligible_blocks(bad,self.splits)
        with self.assertRaises(ValueError):eligible_blocks(self.dates[::-1],self.splits)

    def test_no_complete_block_rejected(self):
        with self.assertRaises(ValueError):eligible_blocks(self.dates[:10],self.splits[:10])


class MetricsTest(unittest.TestCase):
    def test_ari_label_invariant(self):
        self.assertEqual(adjusted_rand_score([0,0,1,1],[8,8,3,3]),1)

    def test_summary_all_requested_statistics(self):
        result=describe([0,1,2,np.nan])
        self.assertEqual(result["n_defined"],3)
        self.assertEqual(result["n_undefined"],1)
        self.assertAlmostEqual(result["sd"],1)
        self.assertAlmostEqual(result["p025"],.05)
        self.assertAlmostEqual(result["p975"],1.95)

    def test_undefined_summary_explicit(self):
        r=describe([np.nan,np.nan])
        self.assertEqual(r["n_defined"],0)
        self.assertTrue(np.isnan(r["mean"]))

    def test_single_run_sd_is_missing(self):
        self.assertTrue(np.isnan(describe([1])["sd"]))

    def test_absent_cluster_still_measured(self):
        x=np.array([[0.],[.1],[5.],[5.1]])
        m=SilhouetteSpace(x).evaluate([0,0,2,2],3)
        self.assertEqual(m["empty_clusters"],1)
        self.assertAlmostEqual(m["silhouette"],silhouette_score(x,[0,0,2,2]))

    def test_one_group_silhouette_missing(self):
        m=SilhouetteSpace(np.arange(4).reshape(-1,1)).evaluate([0,0,0,0],2)
        self.assertTrue(np.isnan(m["silhouette"]))

    def test_pair_coassignment_label_invariant(self):
        self.assertAlmostEqual(coassignment([0,1],[1,1]),.5)
        self.assertAlmostEqual(coassignment([7,2],[2,2]),.5)

    def test_pair_empty_is_missing(self):
        self.assertTrue(np.isnan(coassignment([], [1])))
        self.assertTrue(np.isnan(within_assignment([1])))

    def test_cohesion_excludes_self_pairs(self):
        self.assertAlmostEqual(within_assignment([0,0,1]),1/3)


class AblationTest(unittest.TestCase):
    def inputs(self):
        rng=np.random.default_rng(22)
        n=70
        dates=pd.date_range("2020-01-01",periods=n).strftime("%Y-%m-%d").to_numpy(dtype="U10")
        splits=np.array(["train"]*40+["validation"]*15+["test"]*15)
        frames={w:pd.DataFrame(rng.normal(size=(n,14)),columns=FEATURES) for w in ["1zi","7zile"]}
        return dict(arrays=dict(dates=dates,splits=splits),frames=frames,records=dict(protocol=dict(train_dates_sha256="test")))

    @staticmethod
    def fake_umap(train,parts,dimension,seed,indices):
        out=np.empty((sum(len(x) for x in parts.values()),dimension),dtype=np.float32)
        for s,part in parts.items():out[indices[s]]=part[:,:dimension]
        return out,dict(fit_n_samples=len(train),parameters=dict(random_state=seed,transform_seed=seed),transform_splits=["validation","test"])

    def test_only_missing_ablation_and_all_seeds(self):
        inputs=self.inputs()
        with patch("cp4_stage2.representation.fit_umap",side_effect=self.fake_umap) as fit:
            arrays,audits=build_ablation(inputs,lambda *a,**k:None)
        self.assertEqual(len(arrays),14)
        self.assertEqual(fit.call_count,10)
        for audit in audits.values():
            self.assertEqual(audit["features"],GROUPS["MODIS_NOAA"])
            self.assertEqual(audit["scaler"]["n_samples_seen"],40)
            self.assertEqual(set(audit["umap"]),set(map(str,SEEDS)))
        np.testing.assert_array_equal(arrays["dates"],inputs["arrays"]["dates"])

    def test_umap_receives_only_train_for_fit(self):
        inputs=self.inputs()
        with patch("cp4_stage2.representation.fit_umap",side_effect=self.fake_umap) as fit:
            build_ablation(inputs,lambda *a,**k:None)
        for call in fit.call_args_list:
            train,parts,dimension,seed,indices=call.args
            self.assertEqual(train.shape,(40,5))
            np.testing.assert_array_equal(train,parts["train"])
            self.assertTrue(np.all(inputs["arrays"]["splits"][indices["train"]]=="train"))

    def test_changing_test_does_not_change_fit(self):
        original=self.inputs()
        changed=copy.deepcopy(original)
        for frame in changed["frames"].values():frame.iloc[-15:]+=100
        with patch("cp4_stage2.representation.fit_umap",side_effect=self.fake_umap):
            aa,audita=build_ablation(original,lambda *a,**k:None)
            bb,auditb=build_ablation(changed,lambda *a,**k:None)
        for w in ["1zi","7zile"]:
            self.assertEqual(audita[w+"__MODIS_NOAA"]["scaler"],auditb[w+"__MODIS_NOAA"]["scaler"])
            self.assertEqual(audita[w+"__MODIS_NOAA"]["pca"],auditb[w+"__MODIS_NOAA"]["pca"])
            np.testing.assert_array_equal(aa[w+"__MODIS_NOAA__PCA"][:40],bb[w+"__MODIS_NOAA__PCA"][:40])

    def test_candidate_selection_cannot_read_test(self):
        inputs=self.inputs()
        models={}
        for w in ["1zi","7zile"]:
            for method in ["PCA","UMAP"]:
                for g in GROUPS:
                    identifier="__".join([w,g,method]+(["11"] if method=="UMAP" else []))
                    models[identifier]=dict(labels=np.tile([0,0,1,1,2],14),audit=dict(selected_k=3))
        first=candidate_pairs(inputs,models)
        for model in models.values():model["labels"][-15:]=np.arange(15)%2
        pd.testing.assert_frame_equal(first,candidate_pairs(inputs,models))


class BootstrapFitTest(unittest.TestCase):
    def setUp(self):
        rng=np.random.default_rng(29)
        self.values=rng.normal(size=(100,2))
        self.values[::2]+=5
        self.dates=pd.date_range("2020-01-01",periods=100).strftime("%Y-%m-%d").to_numpy(dtype="U10")
        self.splits=np.array(["train"]*60+["validation"]*20+["test"]*20)
        self.identifier=key("1zi","ERA5","PCA")
        self.settings=replace(Settings(),kmeans_n_init=2)
        reference=kmeans_model(2,self.settings).fit(self.values[:60])
        self.models={self.identifier:dict(audit=dict(selected_k=2,kmeans_candidates={"2":dict(centers=reference.cluster_centers_.tolist())}))}

    def run_small(self,values=None,models=None,factory=None):
        inputs=dict(arrays={"dates":self.dates,"splits":self.splits,self.identifier:self.values if values is None else values})
        draws=all_draws(self.dates,self.splits)[:2]
        with patch("cp4_stage2.experiments.BOOTSTRAP_SEEDS",BOOTSTRAP_SEEDS[:2]),patch("cp4_stage2.experiments.all_draws",return_value=draws),patch("cp4_stage2.experiments.SETTINGS",self.settings):
            if factory is None:return bootstrap(inputs,models or self.models,lambda *a,**k:None)
            with patch("cp4_stage2.experiments.kmeans_model",side_effect=factory):
                return bootstrap(inputs,models or self.models,lambda *a,**k:None)

    def test_fit_is_exactly_resampled_train(self):
        seen=[]
        def factory(k,settings):
            model=kmeans_model(k,settings)
            fit=model.fit
            def record(x):seen.append(x.copy());return fit(x)
            model.fit=record
            return model
        self.run_small(factory=factory)
        draws=all_draws(self.dates,self.splits)[:2]
        self.assertEqual(len(seen),2)
        for i,values in enumerate(seen):np.testing.assert_array_equal(values,self.values[draws[i]])

    def test_selected_k_remains_fixed(self):
        table,_=self.run_small()
        self.assertEqual(table.k.tolist(),[2,2])
        self.assertEqual(table.selected_k.tolist(),[2,2])

    def test_bootstrap_test_changes_cannot_change_centers(self):
        _,aa=self.run_small()
        changed=self.values.copy();changed[-20:]+=1000
        _,bb=self.run_small(changed)
        name=f"bootstrap_centers__{self.identifier}__k2"
        np.testing.assert_array_equal(aa[name],bb[name])

    def test_degenerate_test_not_hidden(self):
        changed=self.values.copy();changed[-20:]=1e6
        table,_=self.run_small(changed)
        self.assertTrue(table.degenerate.all())
        self.assertTrue(table.silhouette.isna().all())
        self.assertTrue((table.empty_clusters==1).all())

    def test_bootstrap_repeat_exact(self):
        a,aa=self.run_small()
        b,bb=self.run_small()
        pd.testing.assert_frame_equal(a,b)
        for n in aa:np.testing.assert_array_equal(aa[n],bb[n])

    def test_pairwise_seed_count_is_ten(self):
        from itertools import combinations
        self.assertEqual(len(list(combinations(SEEDS,2))),10)


if __name__=="__main__":unittest.main()
