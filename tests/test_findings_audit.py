"""Regression checks for the deterministic findings audit."""

import json
import tempfile
import subprocess
import sys
import unittest
from pathlib import Path

from tools.findings_audit import audit_document
from vgc_engine.battle import BattleEngine


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


class FindingsAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_C")
        cls.stats = json.loads((FIXTURES / "findings_audit" / "STATS.json").read_text(encoding="utf-8"))

    def audit_fixture(self, name):
        document = (FIXTURES / name).read_text(encoding="utf-8")
        return audit_document(document, self.stats, self.engine)

    def test_planted_errors_are_reported_with_lines(self):
        result = self.audit_fixture("hallazgos_con_errores.md")
        codes = {item["code"] for item in result["findings"]}
        for expected in ("header_mismatch", "day_mismatch", "record_mismatch",
                         "played_team_marked_unplayed", "type_claim_false", "audit_log_mismatch"):
            self.assertIn(expected, codes, expected)
        for item in result["findings"]:
            self.assertGreater(item["line"], 0)
            self.assertLessEqual(item["line"], 31)
        self.assertGreater(result["counts"]["error"], 0)
        self.assertGreater(result["counts"]["obsoleto"], 0)

    def test_clean_document_has_no_errors(self):
        result = self.audit_fixture("hallazgos_limpio.md")
        self.assertEqual(result["counts"], {"error": 0, "obsoleto": 0, "aviso": 0})
        self.assertFalse(result["unverifiable"])

    def test_type_claims_resolve_named_mega_forms(self):
        clean = (FIXTURES / "hallazgos_limpio.md").read_text(encoding="utf-8")
        claim = "Mega Garchomp Z resiste Hada."
        result = audit_document(clean.replace("## Registro de auditoría", claim + "\n\n## Registro de auditoría"),
                                self.stats, self.engine)
        self.assertTrue(any(item["code"] == "type_claim_false" and item["actual"] == "resiste"
                            for item in result["findings"]))

    def audit_with(self, extra):
        clean = (FIXTURES / "hallazgos_limpio.md").read_text(encoding="utf-8")
        return audit_document(clean.replace("## Registro de auditoría", extra + "\n\n## Registro de auditoría"),
                              self.stats, self.engine)

    def test_nested_cumulative_record_is_split_from_outer_record(self):
        result = self.audit_with("Archaludon + Incineroar 2-0 hoy (acumulado 4-1, n=5).")
        self.assertNotIn("record_arithmetic", {item["code"] for item in result["findings"]})
        self.assertIn("4-1, n=5", {item["claim"] for item in result["unverifiable"]})
        broken = self.audit_with("Archaludon + Incineroar 2-0 hoy (acumulado 4-2, n=5).")
        self.assertTrue(any(item["code"] == "record_arithmetic" and item["actual"] == (4, 2, 5)
                            for item in broken["findings"]))

    def test_closed_gap_is_not_reported_as_obsolete(self):
        gap = ("## Huecos\n\n- **Cerrado en el motor; conservar como antecedente:** Rising Voltage antes "
               "quedaba en potencia 91 en terreno eléctrico.")
        result = self.audit_with(gap)
        self.assertEqual(result["counts"]["obsoleto"], 0)
        self.assertIn("gap_closed_confirmed", {item["code"] for item in result["findings"]})
        reopened = self.audit_with(gap.replace("**Cerrado en el motor; conservar como antecedente:** ", ""))
        self.assertIn("gap_resolved", {item["code"] for item in reopened["findings"]})

    def test_usage_frequencies_are_not_damage_percentages(self):
        frequencies = "Estrategias en el meta (frecuencias, no daño): Fake Out 83 % · Trick Room 28 %."
        self.assertEqual(self.audit_with(frequencies)["counts"]["aviso"], 0)
        damage = self.audit_with("Mega Gardevoir con Hyper Voice hace 83-98 % a Incineroar.")
        self.assertIn("damage_source_missing", {item["code"] for item in damage["findings"]})

    def test_section_title_with_parenthesis_and_species_list_rows_are_checked(self):
        # Tabla con titulo "Composiciones (...)" y especies entre parentesis separadas por comas.
        row = self.stats["metrics"]["all"]["compositions"][0]
        names = ", ".join(row["key"].split("·"))
        doc = ("## Composiciones (solo el nucleo llega a n>=15)\n" "| Equipo | n | Record | Nota |\n|---|---|---|---|\n"
               f"| Equipo X ({names}) | {row['n']} | {row['w']}-{row['l']} | - |\n")
        self.assertNotIn("composition_mismatch", {f["code"] for f in audit_document(doc, self.stats, self.engine)["findings"]})
        wrong = doc.replace(f"| {row['w']}-{row['l']} |", f"| {row['w'] + 1}-{row['l']} |")
        self.assertIn("composition_mismatch", {f["code"] for f in audit_document(wrong, self.stats, self.engine)["findings"]})

    def test_core_scoped_records_are_unverifiable_not_errors(self):
        doc = "## Transformaciones (Mega propia)\n\n**En el núcleo 5-C/5-E:** Mega Salamence 1-0 (n=1)\n"
        result = audit_document(doc, self.stats, self.engine)
        self.assertNotIn("record_mismatch", {f["code"] for f in result["findings"]})
        self.assertTrue(any("acotado" in item["context"] for item in result["unverifiable"]))

    def test_header_accepts_nuevas_en_esta_revision(self):
        t = self.stats["totals"]
        doc = f"> Ultimo analisis: x · n analizado: {t['n']} · récord: {t['w']}-{t['l']} · nuevas en esta revisión: 19\n"
        codes = {f["code"] for f in audit_document(doc, self.stats, self.engine)["findings"]}
        self.assertNotIn("header_field_missing", codes)

    def test_core_claims_are_checked_against_core_cuts(self):
        stats = json.loads(json.dumps(self.stats))
        rec = lambda w, l: {"n": w + l, "w": w, "l": l}
        stats["metrics"]["all"]["core_cuts"] = {"Blastoise+Metagross": {
            "team": {"with": rec(28, 10), "without": rec(1, 1)}, "entered": {"with": rec(20, 5), "without": rec(1, 1)}}}
        def codes(line):
            doc = "## Meta de practica\n\n" + line + "\n"
            return {f["code"] for f in audit_document(doc, stats, self.engine)["findings"]}
        self.assertNotIn("record_mismatch", codes("Blastoise + Metagross 28-10 (n=38)"))
        self.assertIn("record_mismatch", codes("Blastoise + Metagross 27-10 (n=37)"))
        self.assertNotIn("record_mismatch", codes("Blastoise + Metagross entraron 20-5 (n=25)"))

    def test_scope_only_applies_to_records_after_the_nucleo_mention(self):
        stats = json.loads(json.dumps(self.stats))
        stats["metrics"]["all"]["leads"] = [{"key": "Blastoise · Metagross", "n": 14, "w": 12, "l": 2}]
        def codes(line):
            doc = "## Leads\n\n" + line + "\n"
            return {f["code"] for f in audit_document(doc, stats, self.engine)["findings"]}
        # el 12-2 va antes de "núcleo": se verifica contra el lead; el 3-3 de dentro es inline
        self.assertNotIn("record_mismatch", codes("Blastoise + Metagross 12-2 (n=14; 11-2 en el núcleo)"))
        self.assertIn("record_mismatch", codes("Blastoise + Metagross 11-3 (n=14; 11-2 en el núcleo)"))
        # tras la mención, el récord queda acotado y no se compara con el global
        self.assertNotIn("record_mismatch", codes("En el núcleo: Blastoise + Metagross 9-1 (n=10)"))

    def run_cli(self, *extra):
        return subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "tools" / "findings_audit.py"),
                               "--regulation", "REG_M_C", *extra],
                              cwd=ROOT, capture_output=True, text=True, check=False)

    def test_profiles_dir_audits_that_profiles_document_and_writes_beside_it(self):
        import shutil, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "perfil").mkdir()
            (tmp / "replays").mkdir()
            profile = json.loads((ROOT / "data" / "replay_profiles" / "REG_M_C.json").read_text(encoding="utf-8"))
            profile.update(folder=str(tmp), findings_doc=str(tmp / "HALLAZGOS.md"), meta_dir=str(tmp / "meta"))
            (tmp / "perfil" / "REG_M_C.json").write_text(json.dumps(profile), encoding="utf-8")
            shutil.copy(FIXTURES / "findings_audit" / "STATS.json", tmp / "replays" / "STATS.json")
            (tmp / "HALLAZGOS.md").write_text("# Hallazgos\n\nSin afirmaciones.\n", encoding="utf-8")
            process = self.run_cli("--profiles-dir", str(tmp / "perfil"))
            self.assertIn(process.returncode, (0, 1), process.stderr)
            report = json.loads((tmp / "replays" / "AUDIT.json").read_text(encoding="utf-8"))
            self.assertEqual(report["sources"]["document"], str(tmp / "HALLAZGOS.md"))

    def test_missing_profile_exits_nonzero_with_clear_message(self):
        process = self.run_cli("--profiles-dir", str(ROOT / "no-existe"))
        self.assertNotEqual(0, process.returncode)
        self.assertNotIn("Traceback", process.stderr)
        self.assertIn("Sin perfil de replays", process.stderr)


if __name__ == "__main__":
    unittest.main()
