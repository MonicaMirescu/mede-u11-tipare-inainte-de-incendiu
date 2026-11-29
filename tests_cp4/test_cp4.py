"""Fixture-uri sintetice și verificări în memorie ale intrărilor CP3 nemodificate."""
import copy
from dataclasses import replace
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

for variable in ["NUMBA_NUM_THREADS", "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"]:
    os.environ[variable] = "1"

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.ensemble import IsolationForest
from sklearn.metrics import silhouette_score

from cp3.config import FEATURES
from cp3.io import sha256
from cp4.config import Settings, case_specs
from cp4.inputs import load_inputs, check_arrays, protected_snapshot, check_protected
from cp4.metrics import SilhouetteSpace, choose_k, anomaly_overlap
from cp4.analysis import fit_case, isolation_model, compare_cases, centroid_distances
from cp4.profiles import build_profiles


def synthetic():
    rng = np.random.default_rng(2026)
    centers = np.array([[-3., -3.], [3., 3.], [0., 4.]])
    parts = [centers[np.arange(n) % 3]+rng.normal(0, .25, (n, 2)) for n in [60, 30, 30]]
    return np.vstack(parts), np.repeat(["train", "validation", "test"], [60, 30, 30])


SMALL = replace(Settings(), k_values=(2, 3), kmeans_n_init=5, isolation_estimators=25)


class InputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = load_inputs()
        cls.frames = {}
        for window, filename in [("1zi", "matrice_CP3_zilnica.csv"), ("7zile", "matrice_CP3_7zile.csv")]:
            from cp3.io import read_csv
            from cp4.config import PROJECT
            frame = read_csv(PROJECT/"outputs/CP3"/filename)
            frame["date"] = pd.to_datetime(frame.date)
            cls.frames[window] = frame

    def verify(self, arrays=None, records=None):
        return check_arrays(arrays if arrays is not None else self.inputs["arrays"], self.frames,
                            records if records is not None else self.inputs["records"])

    def test_real_shapes_calendar_and_all_seeds_exist(self):
        frames = self.verify()
        self.assertEqual(len(self.inputs["arrays"]), 74)
        self.assertEqual(len(frames["1zi"]), 1726)
        self.assertEqual(len(list(case_specs())), 24)
        self.assertEqual(len(list(case_specs((11, 22, 33, 44, 55)))), 72)
        self.assertEqual(self.inputs["arrays"]["1zi__NOAA__PCA"].shape, (1726, 1))

    def test_reordered_dates_rejected(self):
        arrays = dict(self.inputs["arrays"])
        arrays["dates"] = arrays["dates"][::-1]
        with self.assertRaises(ValueError):
            self.verify(arrays)

    def test_wrong_split_rejected(self):
        arrays = dict(self.inputs["arrays"])
        arrays["splits"] = arrays["splits"].copy()
        arrays["splits"][0] = "test"
        with self.assertRaises(ValueError):
            self.verify(arrays)

    def test_missing_projection_rejected(self):
        arrays = dict(self.inputs["arrays"])
        arrays.pop("7zile__TOATE__UMAP__55")
        with self.assertRaises(ValueError):
            self.verify(arrays)

    def test_wrong_shape_and_nonfinite_coordinates_rejected(self):
        for value in [np.zeros((1725, 2)), np.full((1726, 2), np.nan)]:
            arrays = dict(self.inputs["arrays"])
            arrays["1zi__ERA5__PCA"] = value
            with self.subTest(shape=value.shape), self.assertRaises(ValueError):
                self.verify(arrays)

    def test_wrong_seed_metadata_rejected(self):
        records = copy.deepcopy(self.inputs["records"])
        records["cases"]["1zi__ERA5"]["umap"]["11"]["parameters"]["random_state"] = 99
        with self.assertRaises(ValueError):
            self.verify(records=records)

    def test_reuse_never_fits_pca_or_umap(self):
        with patch("sklearn.decomposition.PCA.fit", side_effect=AssertionError("PCA refit")), patch("cp3.experiment.fit_umap", side_effect=AssertionError("UMAP refit")):
            load_inputs()

    def test_all_64_cp1_cp3_files_unchanged(self):
        self.assertEqual(len(protected_snapshot()), 64)

    def test_protection_detects_changed_or_removed_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"fixture.txt"
            path.write_bytes(b"original")
            snapshot = {"fixture.txt": sha256(path)}
            check_protected(snapshot, directory)
            path.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                check_protected(snapshot, directory)
            path.unlink()
            with self.assertRaises(ValueError):
                check_protected(snapshot, directory)


class MetricTests(unittest.TestCase):
    def test_float32_centers_have_float64_reported_distances(self):
        from scipy.spatial.distance import cdist
        values = np.array([[.1234567, .9876543], [1.3456789, 2.456789]], dtype=np.float32)
        centers = np.array([[.456789, .654321], [2.123456, 3.987654]], dtype=np.float32)
        labels = np.array([0, 1])
        actual = centroid_distances(values, centers, labels)
        expected = cdist(values, centers)[np.arange(2), labels]
        self.assertEqual(actual.dtype, np.dtype("float64"))
        np.testing.assert_allclose(actual, expected, rtol=0, atol=1e-15)

    def test_silhouette_matches_library(self):
        points = np.array([[0.], [1.], [10.], [11.]])
        labels = np.array([0, 0, 1, 1])
        result = SilhouetteSpace(points).evaluate(labels, 2)
        self.assertAlmostEqual(result["silhouette"], silhouette_score(points, labels), places=14)
        self.assertEqual(result["cluster_sizes"], [2, 2])

    def test_duplicates_reported_without_jitter(self):
        values = np.array([[0.], [0.], [1.], [10.], [10.], [11.]])
        original = values.copy()
        result = SilhouetteSpace(values).evaluate(np.array([0, 0, 0, 1, 1, 1]), 2)
        self.assertEqual(result["n_unique_coordinates"], 4)
        self.assertAlmostEqual(result["silhouette_unique"], silhouette_score([[0.], [1.], [10.], [11.]], [0, 0, 1, 1]))
        np.testing.assert_array_equal(values, original)

    def test_conflicting_duplicate_labels_only_invalidate_unique_metric(self):
        result = SilhouetteSpace(np.array([[0.], [0.], [1.], [2.]])).evaluate(np.array([0, 1, 1, 1]), 2)
        self.assertTrue(np.isfinite(result["silhouette"]))
        self.assertTrue(np.isnan(result["silhouette_unique"]))
        self.assertEqual(result["duplicate_label_conflicts"], 1)

    def test_degenerate_silhouette_is_explicitly_missing(self):
        values = np.arange(4.).reshape(-1, 1)
        for labels, k in [([0, 0, 0, 0], 2), ([0, 1, 2, 3], 4)]:
            result = SilhouetteSpace(values).evaluate(np.array(labels), k)
            self.assertTrue(np.isnan(result["silhouette"]))
            self.assertEqual(result["silhouette_status"], "undefined_label_count")

    def test_singletons_reported(self):
        result = SilhouetteSpace(np.arange(4.).reshape(-1, 1)).evaluate(np.array([0, 1, 1, 1]), 2)
        self.assertEqual(result["singleton_clusters"], 1)
        self.assertEqual(result["silhouette_status"], "defined_with_singleton")

    def test_selection_uses_validation_and_ignores_test_scores(self):
        rows = [dict(k=2, selection_eligible=True, validation_silhouette=.5, test_silhouette=.99),
                dict(k=3, selection_eligible=True, validation_silhouette=.6, test_silhouette=-.5)]
        self.assertEqual(choose_k(rows), 3)

    def test_selection_ties_choose_smaller_k_and_ignore_ineligible(self):
        rows = [dict(k=2, selection_eligible=True, validation_silhouette=.6),
                dict(k=3, selection_eligible=True, validation_silhouette=.6+1e-13),
                dict(k=4, selection_eligible=False, validation_silhouette=.9)]
        self.assertEqual(choose_k(rows), 2)

    def test_no_eligible_k_fails_without_test_fallback(self):
        with self.assertRaises(ValueError):
            choose_k([dict(k=2, selection_eligible=False, validation_silhouette=.9)])

    def test_anomaly_overlap_and_empty_union(self):
        result = anomaly_overlap([1, 0, 1], [1, 1, 0])
        self.assertEqual(result["n_both"], 1)
        self.assertEqual(result["jaccard"], 1/3)
        self.assertTrue(np.isnan(anomaly_overlap([0, 0], [0, 0])["jaccard"]))


class ProtocolTests(unittest.TestCase):
    def test_fit_receives_train_only_and_selector_no_test(self):
        values, splits = synthetic()
        train = values[splits == "train"]
        km_fit, if_fit = KMeans.fit, IsolationForest.fit
        calls = []

        def fit_km(model, x, *args, **kwargs):
            np.testing.assert_array_equal(x, train)
            calls.append("km")
            return km_fit(model, x, *args, **kwargs)

        def fit_if(model, x, *args, **kwargs):
            np.testing.assert_array_equal(x, train)
            calls.append("if")
            return if_fit(model, x, *args, **kwargs)

        with patch.object(KMeans, "fit", new=fit_km), patch.object(IsolationForest, "fit", new=fit_if), patch("cp4.analysis.choose_k", wraps=choose_k) as selector:
            fit_case(values, splits, SMALL)
        self.assertEqual(calls, ["km", "km", "if"])
        for row in selector.call_args.args[0]:
            self.assertEqual(set(row), {"k", "selection_eligible", "validation_silhouette"})

    def test_fixed_seed_is_exact(self):
        values, splits = synthetic()
        first, second = fit_case(values, splits, SMALL), fit_case(values, splits, SMALL)
        for i in [1, 2, 3]:
            np.testing.assert_array_equal(first[i], second[i])
        self.assertEqual(first[4], second[4])

    def test_test_changes_cannot_change_k_models_or_threshold(self):
        values, splits = synthetic()
        first = fit_case(values, splits, SMALL)
        changed = values.copy()
        changed[splits == "test"] += 100
        second = fit_case(changed, splits, SMALL)
        self.assertEqual(first[4], second[4])
        for i in [1, 2, 3]:
            np.testing.assert_array_equal(first[i][splits != "test"], second[i][splits != "test"])

    def test_nonselected_k_has_no_test_silhouette(self):
        values, splits = synthetic()
        grid = fit_case(values, splits, SMALL)[0]
        self.assertEqual(sum(row["selected"] for row in grid), 1)
        for row in grid:
            if not row["selected"]:
                self.assertTrue(np.isnan(row["test_silhouette"]))
                self.assertEqual(row["test_silhouette_status"], "not_evaluated_unselected_k")

    def test_isolation_ties_do_not_force_five_percent(self):
        values = np.zeros((40, 2))
        detector = isolation_model(SMALL).fit(values)
        self.assertEqual(int(np.sum(detector.predict(values) == -1)), 0)
        self.assertEqual(detector.contamination, .05)

    def test_isolation_score_sign_and_train_quantile(self):
        values, splits = synthetic()
        _, _, scores, decisions, audit = fit_case(values, splits, SMALL)
        self.assertAlmostEqual(audit["isolation"]["offset_score_samples"], np.percentile(scores[splits == "train"], 5), places=14)
        np.testing.assert_allclose(decisions, scores-audit["isolation"]["offset_score_samples"])


class ProfileTests(unittest.TestCase):
    def test_profiles_come_from_original_values_and_train_scaler(self):
        dates = pd.date_range("2020-01-01", periods=8)
        values = np.arange(8.)[:, None]*np.arange(1., 15.)[None, :]
        frame = pd.DataFrame(values, columns=FEATURES)
        frame["date"] = dates
        scaler = {"mean": values[:4].mean(axis=0).tolist(), "scale": values[:4].std(axis=0).tolist()}
        inputs = {"frames": {"7zile": frame}, "records": {"cases": {"7zile__TOATE": {"features": FEATURES, "scaler": scaler}}}}
        membership = pd.DataFrame(dict(case="fixture", window="7zile", group="TOATE", representation="PCA", umap_seed=None,
            date=dates.strftime("%Y-%m-%d"), split=["train"]*4+["validation"]*2+["test"]*2,
            selected_k=2, cluster=[0, 0, 1, 1, 0, 1, 0, 1]))
        profiles, calendar = build_profiles(inputs, membership)
        row = profiles[(profiles.split == "train") & (profiles.cluster == 1) & (profiles.variable == FEATURES[0])].iloc[0]
        self.assertEqual(row["mean"], 2.5)
        self.assertAlmostEqual(row.mean_z_train_reference, 1/np.std(np.arange(4.)))
        self.assertEqual(profiles[profiles.variable.eq("precipitation_total_mm")].unit.unique().tolist(), ["mm/7 zile"])
        self.assertEqual(calendar.groupby(["split", "cluster"]).n_days.sum().tolist(), [1, 1, 2, 2, 1, 1])


if __name__ == "__main__":
    unittest.main()
