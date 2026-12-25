import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import csvcontract as cc

ROOT = Path(__file__).resolve().parents[1]

class CSVContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.data = self.root / "data.csv"
        self.contract = self.root / "contract.json"
        self.schema = {"columns": [
            {"name":"id","type":"string","required":True,"unique":True},
            {"name":"count","type":"integer","required":True}
        ]}
        self.write_schema()

    def write_schema(self):
        self.contract.write_text(json.dumps(self.schema),encoding="utf-8")

    def check(self, contents):
        self.data.write_bytes(contents if isinstance(contents,bytes) else contents.encode("utf-8"))
        return cc.check(self.data,cc.load_contract(self.contract))

    def codes(self, contents):
        return [f["code"] for f in self.check(contents)["findings"]]

    def cli(self,*args):
        return subprocess.run([sys.executable,str(ROOT/"csvcontract.py"),str(self.data),str(self.contract),*args],
                              capture_output=True,text=True)

    def test_utf8_bom_and_crlf(self):
        r=self.check(b"\xef\xbb\xbfid,count\r\n001,50\r\n")
        self.assertEqual((r["rows"],r["errors"],r["warnings"]),(1,0,0))

    def test_unicode(self):
        self.assertEqual(self.check("id,count\nनमस्ते,1\n")["errors"],0)

    def test_lf_and_no_final_newline(self):
        self.assertEqual(self.check("id,count\n001,2")["errors"],0)

    def test_cr_only(self):
        self.assertEqual(self.check("id,count\rA,2\rB,3")["rows"],2)

    def test_valid_doubled_quotes(self):
        self.assertEqual(self.check('id,count\n"A""B",2\n')["errors"],0)

    def test_valid_embedded_comma(self):
        self.assertEqual(self.check('id,count\n"A,B",2\n')["errors"],0)

    def test_multiline_quoted(self):
        r=self.check('id,count\r\n"A\r\nB",2\r\n')
        self.assertEqual((r["rows"],r["errors"]),(1,0))

    def test_multiline_physical_line_location(self):
        r=self.check('id,count\n"A\nB",x\n')
        self.assertEqual(r["findings"][0]["line"],3)

    def test_unclosed_quote(self):
        self.assertIn("malformed-quote",self.codes('id,count\n"A,2\n'))

    def test_quote_in_plain_value(self):
        self.assertIn("malformed-quote",self.codes('id,count\nA"B,2\n'))

    def test_nonseparator_after_quote(self):
        self.assertIn("malformed-quote",self.codes('id,count\n"A" x,2\n'))

    def test_nul_rejected(self):
        self.assertIn("malformed-quote",self.codes('id,count\nA\x00,2\n'))

    def test_duplicate_headers(self):
        self.assertIn("duplicate-header",self.codes("id,id\nA,A\n"))

    def test_blank_header(self):
        self.assertIn("blank-header",self.codes("id, \nA,2\n"))

    def test_empty_input(self):
        self.assertIn("missing-header",self.codes(""))

    def test_blank_header_record(self):
        self.assertIn("header-width",self.codes("\nA,2\n"))

    def test_missing_column(self):
        self.assertIn("missing-column",self.codes("id\nA\n"))

    def test_extra_column(self):
        self.assertIn("unexpected-column",self.codes("id,count,notes\nA,2,x\n"))

    def test_wrong_order(self):
        self.assertIn("column-order",self.codes("count,id\n2,A\n"))

    def test_order_can_be_ignored(self):
        self.schema["exact_order"]=False
        self.write_schema()
        self.assertEqual(self.check("count,id\n2,A\n")["errors"],0)

    def test_extra_columns_allowed_relative_order(self):
        self.schema["allow_extra"]=True
        self.write_schema()
        self.assertEqual(self.check("notes,id,count\nx,A,2\n")["errors"],0)
        self.assertIn("column-order",self.codes("count,notes,id\n2,x,A\n"))

    def test_missing_field(self):
        self.assertIn("row-width",self.codes("id,count\nA\n"))

    def test_extra_field(self):
        self.assertIn("row-width",self.codes("id,count\nA,2,x\n"))

    def test_blank_middle_record(self):
        self.assertIn("row-width",self.codes("id,count\nA,2\n\nB,3\n"))

    def test_required_blank(self):
        self.assertIn("required-value",self.codes("id,count\n,2\n"))

    def test_required_spaces(self):
        self.assertIn("required-value",self.codes("id,count\nA,  \n"))

    def test_optional_blank(self):
        self.schema["columns"][1]["required"]=False
        self.write_schema()
        self.assertEqual(self.check("id,count\nA,\n")["errors"],0)

    def test_duplicate_unique_value(self):
        self.assertIn("duplicate-value",self.codes("id,count\nA,2\nA,3\n"))

    def test_unique_exact_text_preserves_zero(self):
        self.assertEqual(self.check("id,count\n001,2\n1,3\n")["errors"],0)

    def test_integer_not_float(self):
        self.assertIn("wrong-type",self.codes("id,count\nA,2.0\n"))

    def test_integer_negative_allowed(self):
        self.assertEqual(self.check("id,count\nA,-2\n")["errors"],0)

    def test_integer_unicode_digits_rejected(self):
        self.assertIn("wrong-type",self.codes("id,count\nA,२\n"))

    def test_decimal_exact(self):
        self.schema["columns"][1]["type"]="decimal"
        self.write_schema()
        self.assertEqual(self.check("id,count\nA,3.1415\n")["errors"],0)

    def test_decimal_nan_and_exponent_rejected(self):
        self.schema["columns"][1]["type"]="decimal"
        self.write_schema()
        for value in ("NaN","Infinity","1e5"):
            with self.subTest(value=value):
                self.assertIn("wrong-type",self.codes(f"id,count\nA,{value}\n"))

    def test_date_valid_leap(self):
        self.schema["columns"][1]["type"]="date"
        self.write_schema()
        self.assertEqual(self.check("id,count\nA,2028-02-29\n")["errors"],0)

    def test_date_invalid_calendar(self):
        self.schema["columns"][1]["type"]="date"
        self.write_schema()
        self.assertIn("wrong-type",self.codes("id,count\nA,2026-02-29\n"))

    def test_date_requires_iso_format(self):
        self.schema["columns"][1]["type"]="date"
        self.write_schema()
        self.assertIn("wrong-type",self.codes("id,count\nA,25/12/2026\n"))

    def test_bool_exact(self):
        self.schema["columns"][1]["type"]="boolean"
        self.write_schema()
        self.assertEqual(self.check("id,count\nA,true\n")["errors"],0)
        self.assertIn("wrong-type",self.codes("id,count\nA,TRUE\n"))

    def test_custom_delimiter(self):
        self.schema["delimiter"]=";"
        self.write_schema()
        self.assertEqual(self.check("id;count\nA;2\n")["errors"],0)

    def test_wrong_delimiter(self):
        self.assertIn("missing-column",self.codes("id;count\nA;2\n"))

    def test_spreadsheet_risk_disabled(self):
        self.assertNotIn("spreadsheet-risk",self.codes("id,count\n=1+1,2\n"))

    def test_spreadsheet_risk_warning_strict(self):
        self.schema["spreadsheet_risk"]=True
        self.write_schema()
        self.check('id,count\n" =1+1",2\n')
        self.assertEqual(self.cli().returncode,0)
        result=self.cli("--strict","--json")
        self.assertEqual(result.returncode,1)
        r=json.loads(result.stdout)
        self.assertEqual((r["errors"],r["warnings"]),(0,1))
        self.assertNotIn("=1+1",result.stdout)

    def test_formula_like_full_width(self):
        self.assertTrue(cc.spreadsheet_like("＝1+1"))

    def test_risk_deliberately_warns_negative_numbers(self):
        self.assertTrue(cc.spreadsheet_like("-1"))

    def test_duplicate_contract_json_key(self):
        self.contract.write_text('{"columns":[],"columns":[]}')
        with self.assertRaises(cc.ContractError):cc.load_contract(self.contract)

    def test_duplicate_contract_column(self):
        self.schema["columns"].append(self.schema["columns"][0])
        self.write_schema()
        with self.assertRaises(cc.ContractError):cc.load_contract(self.contract)

    def test_invalid_contract_type(self):
        self.schema["columns"][0]["type"]=[]
        self.write_schema()
        with self.assertRaises(cc.ContractError):cc.load_contract(self.contract)

    def test_invalid_boolean_schema(self):
        self.schema["allow_extra"]="false"
        self.write_schema()
        with self.assertRaises(cc.ContractError):cc.load_contract(self.contract)

    def test_invalid_delimiter(self):
        self.schema["delimiter"]=[]
        self.write_schema()
        with self.assertRaises(cc.ContractError):cc.load_contract(self.contract)

    def test_unknown_schema_key(self):
        self.schema["allow_extras"]=True
        self.write_schema()
        with self.assertRaises(cc.ContractError):cc.load_contract(self.contract)

    def test_invalid_utf8_cli(self):
        self.data.write_bytes(b"id,count\n\xff,2")
        r=self.cli()
        self.assertEqual(r.returncode,2)
        self.assertNotIn("Traceback",r.stderr)

    def test_invalid_schema_exit_two(self):
        self.data.write_text("id,count\nA,2")
        self.contract.write_text("{")
        self.assertEqual(self.cli().returncode,2)

    def test_missing_input_exit_two(self):
        self.assertEqual(self.cli().returncode,2)

    def test_cli_failure_exit_one(self):
        self.check("id,count\nA,x\n")
        self.assertEqual(self.cli().returncode,1)

    def test_cli_success_json_and_readonly(self):
        self.check("id,count\nA,2\n")
        digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
        before=[digest(self.data),digest(self.contract)]
        r=self.cli("--strict","--json")
        self.assertEqual(r.returncode,0)
        self.assertEqual(json.loads(r.stdout)["rows"],1)
        self.assertEqual(before,[digest(self.data),digest(self.contract)])

    def test_file_size_limit(self):
        self.data.write_text("id,count\nA,2\n")
        with patch.object(cc,"MAX_CSV_BYTES",4):
            with self.assertRaises(cc.ContractError):cc.check(self.data,self.schema)

    def test_row_limit(self):
        with patch.object(cc,"MAX_ROWS",1):
            r=self.check("id,count\nA,2\nB,3\n")
        self.assertEqual(r["rows"],1)
        self.assertIn("row-limit",[f["code"] for f in r["findings"]])

    def test_field_limit(self):
        with patch.object(cc,"MAX_FIELD",8):
            self.assertIn("parse-error",self.codes("id,count\n123456789,2\n"))

    def test_findings_limit_preserves_counts(self):
        with patch.object(cc,"MAX_FINDINGS",1):
            r=self.check("id,count\nA,no\nB,no\n")
        self.assertEqual((r["errors"],r["omitted_findings"],len(r["findings"])),(2,1,1))

    def test_symlink_rejected(self):
        real=self.root/"real"
        real.write_text("id,count\nA,2\n")
        self.data.symlink_to(real)
        with self.assertRaises(cc.ContractError):cc.check(self.data,self.schema)

if __name__=="__main__":unittest.main()
