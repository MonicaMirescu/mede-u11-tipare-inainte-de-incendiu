"""Protecția datelor și selecția unificată, fără directoare intermediare sau .git."""
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

for name in ["OMP_NUM_THREADS","NUMBA_NUM_THREADS","OPENBLAS_NUM_THREADS","MKL_NUM_THREADS"]:
    os.environ[name]="1"

import numpy as np
from cp3.io import sha256
from cp4.config import PROJECT
from cp4.delivery import CSV_FILES,FIGURES,GENERATED_FILES,source_files,publication_files,reference,observation_table
from cp4.inputs import protected_snapshot, check_protected


class DeliveryTests(unittest.TestCase):
    def test_reference_render_environment_is_accepted(self):
        from unittest.mock import patch
        from cp4_stage2.figures import require_render_environment
        with patch("cp4_stage2.figures.render_signature",return_value=reference()["render_environment"]):
            require_render_environment()

    def test_incompatible_render_environment_is_rejected(self):
        from unittest.mock import patch
        from cp4_stage2.figures import require_render_environment
        for field,value in [("freetype","2.6.1"),("font_sha256","other"),("pillow","13.0.0"),("backend","svg")]:
            with self.subTest(field=field):
                signature={**reference()["render_environment"],field:value}
                with patch("cp4_stage2.figures.render_signature",return_value=signature):
                    with self.assertRaisesRegex(ValueError,"environment_CP4_win64.txt"):
                        require_render_environment()

    def test_incompatible_environment_stops_before_output_writes(self):
        from unittest.mock import patch
        from run_cp4_stage2 import run
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/"output"
            with patch("run_cp4_stage2.require_render_environment",side_effect=ValueError("rendering")):
                with self.assertRaisesRegex(ValueError,"rendering"):run(root)
            self.assertFalse(root.exists())

    def test_git_newlines_portable_but_binary_bytes_exact(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            text=root/"fixture.txt";text.write_bytes(b"first\nsecond\n")
            snapshot={"fixture.txt":sha256(text,text=True)}
            text.write_bytes(b"first\r\nsecond\r\n")
            check_protected(snapshot,root)
            for name in ["fixture.png","fixture.npz"]:
                binary=root/name;binary.write_bytes(b"first\nsecond\n")
                digest={name:sha256(binary)}
                binary.write_bytes(b"first\r\nsecond\r\n")
                with self.assertRaises(ValueError):check_protected(digest,root)

    def test_exact_public_inventory(self):
        self.assertEqual(len(CSV_FILES),10)
        self.assertEqual(len(FIGURES),3)
        self.assertEqual(len(GENERATED_FILES),18)
        self.assertEqual(len(set(GENERATED_FILES)),18)
        self.assertTrue(all("etapa1/" not in n and "etapa2/" not in n and not n.endswith(".md") for n in publication_files()))

    def test_all_reproduction_sources_are_selected(self):
        selected=set(source_files())
        self.assertTrue({"run_cp4.py","validate_cp4.py","run_cp4_stage2.py","metadata/cp4_validated_reference.json"}<=selected)
        self.assertTrue(all((PROJECT/n).is_file() for n in selected))
        self.assertTrue(all(not n.startswith((".local_cp2/","data/raw/")) for n in selected))

    def test_reference_has_no_scientific_exceptions(self):
        r=reference()
        self.assertEqual(len(r["unchanged_cp1_cp3_sha256_lf"]),58)
        allowed=r["controlled_documentation_updates"]
        self.assertFalse(any(n.endswith((".csv",".png",".npz")) for n in allowed))
        self.assertEqual(len(r["stage1_csv_sha256"])+len(r["stage2_csv_sha256"]),20)

    def test_source_copy_without_git_and_scientific_mutation(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            for n in reference()["cp1_cp3_inventory"]+["metadata/cp4_validated_reference.json"]:
                target=root/n;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(PROJECT/n,target)
            self.assertFalse((root/".git").exists())
            self.assertEqual(len(protected_snapshot(root)),64)
            with (root/"README.md").open("a",encoding="utf-8") as f:f.write("\nDocumentație nouă\n")
            self.assertEqual(len(protected_snapshot(root)),64)
            with (root/"outputs/CP2/matrice_X.csv").open("a",encoding="utf-8") as f:f.write("corupt\n")
            with self.assertRaises(ValueError):protected_snapshot(root)

    def fixture(self,dimensions):
        identifier="1zi__NOAA__PCA"
        coords=np.arange(8*dimensions,dtype=float).reshape(8,dimensions)
        labels=np.array([0,0,0,0,1,1,1,1])
        samples=np.linspace(-.7,-.3,8)
        dates=np.arange(np.datetime64("2020-01-01"),np.datetime64("2020-01-09")).astype("U10")
        inputs=dict(arrays={"dates":dates,"splits":np.array(["train"]*4+["validation"]*2+["test"]*2),identifier:coords})
        models={identifier:dict(labels=labels,samples=samples,decision=samples+.5,
                    audit=dict(selected_k=2,kmeans_candidates={"2":dict(centers=[coords[1].tolist(),coords[6].tolist()])},
                               isolation=dict(offset_score_samples=-.5)))}
        return inputs,models

    def test_merged_observations_preserve_dates_labels_and_scores(self):
        inputs,models=self.fixture(2)
        table=observation_table(inputs,models)
        model=next(iter(models.values()))
        np.testing.assert_array_equal(table.date,inputs["arrays"]["dates"])
        np.testing.assert_array_equal(table.cluster,model["labels"])
        np.testing.assert_array_equal(table.score_samples,model["samples"])
        np.testing.assert_array_equal(table.is_anomaly,(model["decision"]<0).astype(int))
        np.testing.assert_array_equal(table.anomaly_score,-model["samples"])
        self.assertTrue(table.season.eq("DJF").all())

    def test_one_dimensional_noaa_keeps_second_coordinate_missing(self):
        inputs,models=self.fixture(1)
        table=observation_table(inputs,models)
        self.assertTrue(table.coordinate_2.isna().all())
        self.assertTrue(table.coordinate_1.notna().all())

    def test_nullable_seed_roundtrip_compares_exact_values(self):
        import io
        import pandas as pd
        from cp4_stage2.validation import same_frame
        expected=pd.DataFrame({"umap_seed":pd.Series([None,11],dtype=object)})
        actual=pd.read_csv(io.StringIO(expected.to_csv(index=False)))
        # Un CSV cu o singură coloană ar elimina linia goală; păstrăm și ID-ul.
        expected.insert(0,"case",["PCA","UMAP"])
        actual=pd.read_csv(io.StringIO(expected.to_csv(index=False)))
        same_frame(actual,expected,"roundtrip")
        actual.loc[1,"umap_seed"]=22
        with self.assertRaises(ValueError):same_frame(actual,expected,"seed schimbat")


if __name__=="__main__":unittest.main()
