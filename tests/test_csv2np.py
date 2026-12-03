"""Run with: uv run python -m unittest

Nothing here touches the network: label lookups are switched off and the
publishing step is replaced by a stand-in.
"""

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nanopub import Profile
from rdflib import Literal, URIRef

from csv2np.builder import build_nanopub
from csv2np.cli import main
from csv2np.config import ConfigError, load_config
from csv2np.labels import Labels
from csv2np.network import record_pattern
from csv2np.table import read_rows
from csv2np.validation import check_orcid, validate

ROOT = Path(__file__).parent.parent
CONFIG = ROOT / "declareCollectionSample.yaml"
EXAMPLE = ROOT / "exampleSample.csv"
BIO = "https://w3id.org/spaces/biodiversity/r/ontology/"


def example_rows():
    config = load_config(CONFIG)
    names, rows = read_rows(EXAMPLE)
    return config, names, rows


class ValidationTest(unittest.TestCase):
    def test_example_is_valid(self):
        config, names, rows = example_rows()
        good, problems = validate(names, rows, config)
        self.assertEqual(problems, [])
        self.assertEqual(len(good), 1)
        self.assertEqual(good[0]["locationCoordinates"], "+46.857222+12.860833+1200")

    def test_bad_values_are_reported(self):
        config, names, rows = example_rows()
        rows[0].update(DateTimeXSD="24.09.2026", sampleLocationX="95,1", locationTemperature="20 [°C]", collector="")
        good, problems = validate(names, rows, config)
        self.assertEqual(good, [])
        self.assertEqual(len(problems), 4)
        self.assertTrue(all(p.level == "ERROR" and p.line == 2 for p in problems))

    def test_missing_column(self):
        config, names, rows = example_rows()
        names.remove("collector")
        good, problems = validate(names, rows, config)
        self.assertEqual(good, [])
        self.assertIn("'collector' is missing", problems[0].message)

    def test_orcid(self):
        self.assertEqual(check_orcid("0000-0002-1825-0097"), ("https://orcid.org/0000-0002-1825-0097", None))
        self.assertIsNotNone(check_orcid("0000-0002-1825-0098")[1])

    def test_semicolons_and_decimal_commas(self):
        config, names, rows = example_rows()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "semicolon.csv"
            cells = [rows[0][name].replace("46.857222", "46,857222") for name in names]
            path.write_text(";".join(names) + ";;\n" + ";".join(cells) + ";;\n;;;\n", encoding="utf-8-sig")
            names2, rows2 = read_rows(path)
        self.assertEqual(names2, names)
        good, problems = validate(names2, rows2, config)
        self.assertEqual(problems, [])
        self.assertEqual(good[0]["sampleLocationX"], "46.857222")


class BuilderTest(unittest.TestCase):
    def test_example(self):
        config, names, rows = example_rows()
        good, _ = validate(names, rows, config)
        built = build_nanopub(good[0], config, Labels(lookup=False))
        np = built.nanopub
        sample = np.metadata.namespace["sample"]
        material = np.metadata.namespace["sampleMaterial"]

        self.assertEqual(built.title, "Sampling from ENVO_01000246")
        self.assertEqual(len(np.assertion), 19)
        self.assertIn((sample, URIRef(BIO + "hasSampleMaterial"), material), np.assertion)
        self.assertIn(
            (material, URIRef(BIO + "hasPh"), Literal("7.0 [pH]", datatype=URIRef("https://w3id.org/cdt/ucum"))),
            np.assertion,
        )
        self.assertEqual(len(np.provenance), 1)

    def test_empty_optional_values_give_no_triples(self):
        config, names, rows = example_rows()
        for name in ("hasSamplingPermit", "relatesToNanopub", "samplePH", "sampleLocationZ", "commentText"):
            rows[0][name] = ""
        good, _ = validate(names, rows, config)
        built = build_nanopub(good[0], config, Labels(lookup=False))
        self.assertEqual(len(built.nanopub.assertion), 15)
        self.assertEqual(good[0]["locationCoordinates"], "+46.857222+12.860833")

    def test_config_mistakes_are_found_early(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "broken.yaml"
            path.write_text(CONFIG.read_text(encoding="utf-8").replace('bio:     "', 'bioo:     "'), encoding="utf-8")
            with self.assertRaisesRegex(ConfigError, "unknown prefix 'bio:'"):
                load_config(path)


class NetworkTest(unittest.TestCase):
    def test_pattern_for_existing_records(self):
        config = load_config(CONFIG)
        self.assertEqual(
            record_pattern(config).split("\n"),
            [
                f"    ?n_sample <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <{BIO}Sample> .",
                f"    ?n_sample <{BIO}hasSampleMaterial> ?n_sampleMaterial .",
                "    ?n_sampleMaterial <http://www.w3.org/2000/01/rdf-schema#label> ?value .",
                f"    ?n_sample <{BIO}hasSamplingLocation> ?n_sampleLocation .",
            ],
        )
        del config["id_column"]
        self.assertIsNone(record_pattern(config))

    def test_duplicate_ids_in_the_csv_are_errors(self):
        config, names, rows = example_rows()
        good, problems = validate(names, rows + [dict(rows[0], _line=3)], config)
        self.assertEqual(len(good), 1)
        self.assertIn("'sampleLabel' has the same value as line 2", problems[0].message)


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.csv = self.tmp / "samples.csv"
        shutil.copy(EXAMPLE, self.csv)
        key = Profile(agent_id="0000-0002-1825-0097", name="Test Person").private_key  # a fresh throwaway key
        self.credentials = self.tmp / "credentials.json"
        self.credentials.write_text(
            json.dumps({"NANOPUB_PRIVATE_KEY": key, "NANOPUB_ORCID": "0000-0002-1825-0097", "NANOPUB_NAME": "Test Person"})
        )

    def run_tool(self, *extra):
        args = [str(CONFIG), str(self.csv), str(self.credentials), "--no-lookup", "--out", str(self.tmp / "out"), *extra]
        if "--check-network" in extra:
            args.remove("--check-network")
        else:
            args.append("--no-network-check")
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = main(args)
        return code, output.getvalue()

    def test_without_publish_nothing_is_sent(self):
        with mock.patch("nanopub.nanopub.publish_graph") as publish:
            code, output = self.run_tool()
        self.assertEqual(code, 0, output)
        publish.assert_not_called()
        signed = (self.tmp / "out" / "line-0002.trig").read_text(encoding="utf-8")
        self.assertIn("npx:signedBy orcid:0000-0002-1825-0097", signed)
        self.assertFalse(self.csv.with_suffix(".published.csv").exists())

    def test_publishing_twice_sends_each_row_once(self):
        with mock.patch("nanopub.nanopub.publish_graph") as publish:
            code, output = self.run_tool("--publish", "test")
            self.assertEqual(code, 0, output)
            code, output = self.run_tool("--publish", "test")
            self.assertEqual(code, 0, output)
        self.assertIn("already published", output)
        self.assertEqual(publish.call_count, 1)
        self.assertEqual(publish.call_args.kwargs["use_server"], "https://test.registry.knowledgepixels.com/np/")
        log = self.csv.with_suffix(".published.csv").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(log), 2)
        self.assertIn(",test,https://w3id.org/np/RA", log[1])

    def test_live_publishing_asks_first(self):
        with mock.patch("nanopub.nanopub.publish_graph") as publish:
            with mock.patch("builtins.input", return_value="n"):
                code, output = self.run_tool("--publish", "live")
            self.assertEqual(code, 0, output)
            publish.assert_not_called()

            code, output = self.run_tool("--publish", "live", "--yes")
            self.assertEqual(code, 0, output)
        self.assertEqual(publish.call_count, 1)
        self.assertNotIn("test", publish.call_args.kwargs["use_server"])
        self.assertIn(",live,https://w3id.org/np/RA", self.csv.with_suffix(".published.csv").read_text(encoding="utf-8"))

    def network_answer(self, *ids):
        """Stand-in for the query service: these IDs are on the network."""
        bindings = [{"value": {"value": i}, "np": {"value": "https://w3id.org/np/RAexisting"}} for i in ids]
        answer = json.dumps({"results": {"bindings": bindings}}).encode()
        return mock.patch("csv2np.network.urllib.request.urlopen", side_effect=lambda *a, **k: io.BytesIO(answer))

    def test_records_on_the_network_are_not_published_again(self):
        with mock.patch("nanopub.nanopub.publish_graph") as publish:
            with self.network_answer("ID12345") as urlopen:
                code, output = self.run_tool("--publish", "test", "--check-network")
            self.assertEqual(code, 0, output)
            self.assertIn("test.query.knowledgepixels.com", urlopen.call_args.args[0].full_url)
            self.assertIn("'ID12345' is already on the test network: https://w3id.org/np/RAexisting", output)
            publish.assert_not_called()

            with self.network_answer() as urlopen:
                code, output = self.run_tool("--publish", "live", "--yes", "--check-network")
            self.assertEqual(code, 0, output)
            self.assertIn("router.knowledgepixels.com", urlopen.call_args.args[0].full_url)
            self.assertEqual(publish.call_count, 1)

    def test_no_publishing_if_the_network_cannot_be_asked(self):
        with mock.patch("nanopub.nanopub.publish_graph") as publish:
            with mock.patch("csv2np.network.urllib.request.urlopen", side_effect=TimeoutError("timed out")):
                code, output = self.run_tool("--publish", "test", "--check-network")
                self.assertEqual(code, 1)
                self.assertIn("Nothing was published", output)
                publish.assert_not_called()

                code, output = self.run_tool("--check-network")  # without --publish it is only a warning
                self.assertEqual(code, 0, output)
                self.assertIn("[WARNING] could not ask the live network", output)

    def test_errors_block_publishing(self):
        self.csv.write_text(self.csv.read_text(encoding="utf-8").replace("2026-09-24T12:00:00", "24.09.2026"))
        with mock.patch("nanopub.nanopub.publish_graph") as publish:
            code, output = self.run_tool("--publish", "test")
        self.assertEqual(code, 1)
        self.assertIn("Nothing was published", output)
        publish.assert_not_called()

    def test_placeholder_credentials_are_refused(self):
        shutil.copy(ROOT / "credentials.example.json", self.credentials)
        code, output = self.run_tool()
        self.assertEqual(code, 1)
        self.assertIn("NANOPUB_ORCID", output)


if __name__ == "__main__":
    unittest.main()
