"""Tests for scripts/plan_database_rules.py: the tables that a task writes, and the claim on the live columns of each one."""

import copy
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_database_rules as rules
import plan_fields as pf
import test_plan_fields as base
from test_plan_fields import AT, _lints, _one, _recovery

# pytest finds a fixture by its name in the module of the test.
sample = base.sample
TARGET = "database: orchard: crates"


def _claim(table, **change):
    return {"kind": "figure", "statement": "The table has four columns.", "command": f"sqlite3 orchard.db 'PRAGMA table_info({table})'", "value": "id, row, label, note",
            "counted": f"table {table}, live columns", "commit": "0a1b2c3", "date": "2030-01-14", **change}


def _writes(sample, *targets, claims=(), run=None, new=None):
    """The first task is a Python task that writes a database."""
    task = sample.task
    task["effects"] = [{"step": 1, "kind": "live", "target": target} for target in targets]
    task["claims"] = [*task["claims"], *claims]
    if run:
        task["steps"][0]["runs"] = [{"command": run, "expect": ["exit 0"]}]
    if new is not None:
        task["changes"][0]["new"] = new
    return task


def _errors(sample, **more):
    """The errors of `resolve` on the live schema."""
    return [error for error in sample.errors(**more) if "the live" in error]


def _missing(sample):
    """The tables that the errors name."""
    return [error.partition("live columns of the table ")[2].partition(". Read")[0] for error in _errors(sample)]


def _sql_output(sample, new="add_note", path="db/add_note.sql", action="create"):
    for rows in (sample.spec["sprints"][0]["sessions"][0]["tasks"][1], sample.index):
        rows["outputs"][0]["path"] = path
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]["action"] = action
    sample.index["changes"][0]["new"] = new


# ---- the claim of each table

def test_a_python_task_that_writes_a_table_without_a_claim_is_refused(sample):
    _writes(sample, TARGET)
    _one(_errors(sample), f"{AT}: ", "no claim of its own shows the live columns of the table crates", "`table crates`", "'command'", "'value'", "'commit'", "'date'")


def test_a_complete_claim_on_the_table_passes(sample):
    _writes(sample, TARGET, claims=[_claim("crates")])
    assert _errors(sample) == []


@pytest.mark.parametrize("counted", ["table crates, 4 columns", "table Crates", "Table `crates`: columns", 'table "crates" of today', "table [dbo].[crates], columns", "table crates.",
                                     "table orchard.crates, columns"])
def test_each_spelling_of_the_table_opens_the_claim(sample, counted):
    _writes(sample, TARGET, claims=[_claim("crates", counted=counted)])
    assert _errors(sample) == []


@pytest.mark.parametrize("counted", ["the table crates", "tables crates", "table crates_old", "4 columns of the table crates", "crates", "table", "table {fact:none}", ["table crates"], 4])
def test_a_claim_that_opens_in_another_way_does_not_count(sample, counted):
    _writes(sample, TARGET, claims=[_claim("crates", counted=counted)])
    assert _missing(sample) == ["crates"]


@pytest.mark.parametrize("key", ["command", "value", "commit", "date"])
def test_a_claim_without_one_of_its_four_parts_is_refused_at_its_place(sample, key):
    claim = _claim("crates")
    del claim[key]
    _writes(sample, TARGET, claims=[claim])
    _one(_errors(sample), f"{AT}.claims[1]: the claim on the table crates lacks '{key}'")


def test_a_correct_plan_with_a_database_write_gives_no_error_in_any_reader(sample):
    task = _writes(sample, TARGET, claims=[_claim("crates")], run="python src/orchard/parse.py --load")
    task["effects"][0].update(kind="outside write", approval="G1", cost_expected="none", undo="cp orchard.db work/orchard.db", log="docs/parse-notes.md",
                              control="cmp orchard.db work/orchard.db")
    task["steps"][0]["if_fails"] = "Restore the copy"
    task["outputs"][1]["holds"][0]["from"] = "step 1: docs/orchard-guide.md"
    sample.spec["sprints"][0]["sessions"][0]["gates"] = [{"id": "G1", "before": "QZX-S01-01-01", "hands": "docs/orchard-guide.md", "outcomes": [
        {"value": "go", "allows": "yes", "then": "QZX-S01-01-01 starts"}, {"value": "stop", "allows": "no", "then": "stop"}]}]
    assert sample.errors() == [] and _lints(sample) == []


def test_two_tables_in_one_target_with_one_claim_are_refused(sample):
    _writes(sample, "database: orchard: crates, shelves", claims=[_claim("crates")])
    _one(_errors(sample), "the table shelves", "`table shelves`")
    sample.task["claims"].append(_claim("shelves"))
    assert _errors(sample) == []


def test_two_databases_with_one_table_name_owe_two_claims(sample):
    _writes(sample, "database: orchard: crates", "database: press: crates", claims=[_claim("orchard.crates")])
    _one(_errors(sample), "the table press.crates", "`table press.crates`")
    sample.task["claims"].append(_claim("orchard.crates"))
    assert _missing(sample) == ["press.crates"], "a claim on the other database does not serve"
    sample.task["claims"][-1] = _claim("press.crates")
    assert _errors(sample) == []
    sample.task["claims"][1:] = [_claim("crates"), _claim("crates")]
    assert _errors(sample) == []


def test_a_wide_claim_does_not_take_the_place_of_a_narrow_one(sample):
    _writes(sample, "database: orchard: dbo.crates, old.crates", claims=[_claim("crates"), _claim("dbo.crates")])
    assert _errors(sample) == []


def test_a_table_that_only_a_command_names_owes_a_claim(sample):
    _writes(sample, TARGET, claims=[_claim("crates")], run="sqlite3 orchard.db 'insert into shelves select * from crates'")
    assert _missing(sample) == ["shelves"]


def test_a_table_that_only_a_check_names_owes_a_claim(sample):
    _writes(sample, TARGET, claims=[_claim("crates")])
    sample.task["criteria"][0]["checks"][0]["command"] = "psql orchard -c 'select count(id) from shelves'"
    assert _missing(sample) == ["shelves"]


def test_a_table_that_only_the_new_text_names_owes_a_claim(sample):
    _writes(sample, TARGET, claims=[_claim("crates")], new='db.execute("delete from shelves")')
    assert _missing(sample) == ["shelves"]


def test_the_members_of_a_list_fact_are_tables_in_the_target_and_words_in_a_command(sample):
    sample.spec["facts"].append({"id": "stores", "kind": "value", "value": ["crates", "shelves"], "from": "assumption"})
    _writes(sample, "database: orchard: {fact:stores}")
    assert _missing(sample) == ["crates", "shelves"]
    sample.spec["facts"][-1]["value"] = "crates"
    sample.task["effects"][0]["target"] = TARGET
    sample.task["steps"][0]["runs"] = [{"command": "sqlite3 orchard.db 'delete from {fact:stores}'", "expect": ["exit 0"]}]
    assert _missing(sample) == ["crates"]


def test_the_query_of_a_claim_and_the_tables_of_the_system_owe_nothing(sample):
    _writes(sample, TARGET, claims=[_claim("crates", command="sqlite3 orchard.db \"SELECT sql FROM shelves\"")], run="sqlite3 orchard.db 'SELECT sql FROM sqlite_master'")
    assert _errors(sample) == []


def test_a_short_name_and_a_full_name_are_one_table(sample):
    _writes(sample, TARGET, claims=[_claim("crates")], run="psql -c 'UPDATE public.crates SET note = 1; DELETE FROM crates'")
    assert _errors(sample) == []
    sample.task["steps"][0]["runs"][0]["command"] = "psql -c 'UPDATE public.crates SET note = 1; DELETE FROM old.crates'"
    assert len(_missing(sample)) == 1


def test_a_temporary_table_of_another_text_owes_nothing(sample):
    _writes(sample, TARGET, claims=[_claim("crates")], run="psql -c 'CREATE TEMP TABLE staging (id int)'", new='"INSERT INTO staging VALUES (1)"')
    assert _errors(sample) == []


@pytest.mark.parametrize(("new", "owed"), [
    ('"CREATE TABLE bins (id int); INSERT INTO bins VALUES (1)"', []), ('"INSERT INTO bins SELECT id FROM shelves; CREATE TABLE bins (id int)"', ["bins", "shelves"]),
    ('"DROP TABLE IF EXISTS bins; CREATE TABLE bins (id int)"', ["bins"]), ('"CREATE TABLE IF NOT EXISTS bins (id int)"', ["bins"]),
    ('"CREATE TABLE bins (id int); INSERT INTO shelves VALUES (1)"', ["shelves"])])
def test_a_table_that_the_task_creates_has_no_live_columns(sample, new, owed):
    _writes(sample, TARGET, claims=[_claim("crates")], new=new)
    assert sorted(_missing(sample)) == owed


@pytest.mark.parametrize(("runs", "owed"), [
    (["CREATE TABLE bins (id int)", "ALTER TABLE bins ADD COLUMN x int", "DROP TABLE bins"], []),
    (["DROP TABLE bins", "CREATE TABLE bins (id int)"], ["bins"]), (["SELECT * FROM bins", "CREATE TABLE bins (id int)"], ["bins"]),
    (["CREATE TABLE dbo.bins (id int)", "INSERT INTO bins VALUES (1)"], []), (["CREATE TABLE bins (id int)", "INSERT INTO dbo.bins VALUES (1)"], ["dbo.bins"]),
    (["CREATE TABLE bins AS SELECT * FROM old.bins"], ["old.bins"]), (["SELECT * INTO bins FROM old.bins"], ["old.bins"]), (["CREATE VIRTUAL TABLE bins USING fts5(x)"], []),
    (["CREATE TABLE old.bins (id int)", "INSERT INTO dbo.bins VALUES (1)"], ["dbo.bins"]),
    (["CREATE TABLE old.bins AS SELECT * FROM bins"], ["bins"]), (["SELECT * FROM bins", "CREATE TABLE old.bins (id int)"], ["bins"]),
    (["BEGIN; CREATE TABLE bins (id int)", "SELECT * FROM bins"], []), (["CREATE TRANSIENT TABLE bins (id int)"], []), (["CREATE OR REPLACE TABLE bins (id int)"], ["bins"]),
    (["SELECT * INTO bins FROM shelves", "SELECT * FROM bins"], ["shelves"]), (["BEGIN CREATE TABLE bins (id int)"], []),
    (["INSERT INTO shelves VALUES (\'CREATE TABLE bins (id int)\'); DELETE FROM bins"], ["bins", "shelves"])])
def test_the_order_and_the_full_name_say_which_table_is_new(sample, runs, owed):
    _writes(sample, TARGET, claims=[_claim("crates")])
    sample.task["steps"][0]["runs"] = [{"command": f'psql orchard -c "{run}"', "expect": ["exit 0"]} for run in runs]
    assert sorted(_missing(sample)) == owed


def test_a_change_behind_another_one_that_drops_the_table_creates_no_new_one(sample):
    _writes(sample, TARGET, claims=[_claim("crates")], new='"DROP TABLE bins;"')
    sample.task["changes"].append({**sample.task["changes"][0], "new": '"CREATE TABLE bins (id int)"'})
    assert _missing(sample) == ["bins"]


def test_a_table_of_another_schema_does_not_free_the_target(sample):
    _writes(sample, "database: main: crates", run="psql -c 'CREATE TABLE staging.crates (id int)'")
    assert _missing(sample) == ["crates"]


@pytest.mark.parametrize("program", ["import sqlite3 as s; s.connect('a.db').execute('DELETE FROM shelves WHERE id = 1')",
                                     "from sqlite3 import connect; connect('a.db').execute('DELETE FROM shelves WHERE id = 1')"])
def test_a_program_text_that_loads_a_database_module_is_read(sample, program):
    _writes(sample, TARGET, claims=[_claim("crates")], run=f'python -c "{program}"')
    assert _missing(sample) == ["shelves"]


@pytest.mark.parametrize(("target", "name"), [("orchard: bins", "bins"), ("orchard: bins", "orchard.bins"), ("shop.dbo: bins", "dbo.bins"), ("srv: shop.dbo.bins", "dbo.bins")])
def test_a_target_that_the_task_creates_owes_no_claim(sample, target, name):
    _writes(sample, f"database: {target}", run=f"psql orchard -c 'CREATE TABLE {name} (id int)'")
    assert _errors(sample) == []


def test_a_created_name_that_fits_two_targets_frees_none(sample):
    _writes(sample, "database: shop: dbo.bins", "database: other: dbo.bins", run="psql -c 'CREATE TABLE dbo.bins (id int)'")
    assert sorted(_missing(sample)) == ["other.dbo.bins", "shop.dbo.bins"]
    sample.task["steps"][0]["runs"][0]["command"] = "psql -c 'CREATE TABLE shop.dbo.bins (id int)'"
    assert _missing(sample) == ["dbo.bins"]


@pytest.mark.parametrize(("runs", "owed"), [
    (["sqlite3 shop.db 'CREATE TABLE bins (id int)'", "sqlite3 other.db 'CREATE TABLE bins (id int)'"], ["other.bins", "shop.bins"]),
    (["sqlite3 shop.db 'CREATE TABLE bins (id int)'"], ["other.bins", "shop.bins"]),
    (["psql -c 'CREATE TABLE shop.bins (id int)'", "psql -c 'CREATE TABLE bins (id int)'"], ["bins"]),
    (["psql -c 'CREATE TABLE bins (id int)'", "psql -c 'CREATE TABLE shop.bins (id int)'"], ["bins"])])
def test_a_created_name_that_fits_two_databases_says_not_which_one_is_new(sample, runs, owed):
    _writes(sample, "database: shop: bins", "database: other: bins")
    sample.task["steps"][0]["runs"] = [{"command": run, "expect": ["exit 0"]} for run in runs]
    assert sorted(_missing(sample)) == owed
    # The claim may show that the table does not exist yet.
    sample.task["claims"] += [_claim(name, value=f"Error: no such table: {name}") for name in owed]
    assert _errors(sample) == []


def test_a_target_in_another_schema_than_the_created_table_owes_its_claim(sample):
    _writes(sample, "database: orchard: dbo.bins", run="psql orchard -c 'CREATE TABLE bins (id int)'")
    assert _missing(sample) == ["dbo.bins"]


def test_the_name_of_a_database_program_as_an_argument_makes_no_client(sample):
    _writes(sample, TARGET, claims=[_claim("crates")], run='python tools/note.py --engine mysql "rows from archive"')
    assert _errors(sample) == []
    sample.task["steps"][0]["runs"][0]["command"] = "docker exec db psql orchard -c 'select id from shelves'"
    assert _missing(sample) == ["shelves"]


def test_a_database_without_a_table_name_owes_one_claim(sample):
    _writes(sample, "database: orchard")
    _one(_errors(sample), f"{AT}: the task writes a database, and no claim shows", "`table <name>`")
    sample.task["claims"].append(_claim("crates"))
    assert _errors(sample) == []
    del sample.task["claims"][-1]["date"]
    _one(_errors(sample), ".claims[1]: the claim on the live table lacks 'date'")


# ---- the tasks that owe a claim

def test_a_task_without_a_database_effect_or_an_sql_output_owes_nothing(sample):
    _writes(sample, "the service of the rows", run="sqlite3 orchard.db 'delete from crates'")
    assert _errors(sample) == []


def test_an_sql_output_without_a_table_name_owes_one_claim(sample):
    _sql_output(sample)
    _one(_errors(sample), "sprint[0].session[0].task[1]: the task writes a database")
    sample.index["claims"] = [_claim("crates")]
    assert _errors(sample) == []


def test_an_sql_output_owes_a_claim_for_each_table_of_its_text(sample):
    _sql_output(sample, "alter table crates add column note text;\ncreate index by_row on crates (row);\ninsert into shelves (id) values (1);")
    assert _missing(sample) == ["crates", "shelves"]


def test_a_removed_sql_file_without_a_table_name_owes_nothing(sample):
    (sample.root / "db").mkdir()
    (sample.root / "db" / "add_note.sql").write_text("select 1;\n", encoding="utf-8")
    _sql_output(sample, action="delete")
    assert _errors(sample) == []


def test_a_started_task_and_a_plan_of_version_1_give_no_error(sample):
    _writes(sample, TARGET)
    assert len(_errors(sample)) == 1
    _recovery(sample, "COMPLETE", "PENDING")
    assert _errors(sample) == []
    spec = sample.derived()[0]
    spec["spec_version"] = 1
    assert pf.resolve(spec, sample.config, sample.root) == []


def test_a_task_without_fields_gives_no_error(sample):
    spec = sample.derived()[0]
    spec["sprints"][0]["sessions"][0]["tasks"][0].update(steps=[], effects=[{"target": TARGET}])
    assert not [error for error in pf.resolve(spec, sample.config, sample.root) if "the live" in error]


@pytest.mark.parametrize("wrong", [None, 3, "x", [], {}, [3, None, "x"], [{}], [{"target": 4, "counted": [], "command": 3, "new": [], "runs": 5, "checks": "x", "path": 4}],
                                   [{"target": TARGET, "counted": "table crates", "command": "", "new": "SELECT * FROM", "endings": 3, "path": "db/a.sql"}]])
def test_a_value_of_a_wrong_form_ends_in_no_traceback(sample, wrong):
    _writes(sample, TARGET)
    spec = sample.derived()[0]
    tasks = list(pf._walk(spec, sample.config, sample.root))
    for keys in (("outputs",), ("claims",), ("criteria",), ("changes",), ("effects", "claims", "criteria", "changes", "outputs")):
        rows = copy.deepcopy(tasks)
        for kind, _where, up in rows:
            if kind == "task":
                up["task"].update({key: copy.deepcopy(wrong) for key in keys})
        rules.live_schema(spec, sample.config, sample.root, rows, [], [])


# ---- the target

@pytest.mark.parametrize(("target", "found"), [
    ("database: orchard: crates, shelves", ("orchard", "crates, shelves")), ("Database:orchard:crates", ("orchard", "crates")), ("`database: orchard: crates`", ("orchard", "crates")),
    ("database: C:/data/orchard.db: crates", ("C:/data/orchard.db", "crates")), ("database: C:/data/orchard.db", ("C:/data/orchard.db", "")), ("database: orchard:", ("orchard", "")),
    ("database: orchard", ("orchard", "")), ("the database of the rows", None), ("databases: orchard: crates", None), ("docs/database.md", None), ("", None), (4, None), (None, None)])
def test_the_target_of_a_database(target, found):
    assert rules.database_of(target) == found


@pytest.mark.parametrize(("target", "tables"), [
    ("database: orchard: crates, shelves", ["crates", "shelves"]), ("database: orchard: crates and shelves (new rows)", ["crates", "shelves"]),
    ("database: orchard: `crates`, dbo.shelves, CRATES", ["crates", "dbo.shelves"]), ('database: orchard: "crate rows"', ["crate rows"]),
    ("database: orchard: crates; none: the task ends", ["crates"])])
def test_the_tables_of_a_target(sample, target, tables):
    _writes(sample, target)
    assert [name.strip('"`') for name in _missing(sample)] == tables


# ---- the names in an SQL text

@pytest.mark.parametrize(("text", "tables"), [
    ("SELECT a FROM crates", "crates"), ("select a from crates c join shelves s on c.id = s.id", "crates shelves"), ("SELECT * FROM crates c, shelves AS s, bins", "crates shelves bins"),
    ("SELECT a FROM (SELECT b FROM crates) x", "crates"), ("DELETE FROM crates WHERE id IN (SELECT id FROM shelves)", "crates shelves"), ("INSERT INTO crates(id) VALUES (1)", "crates"),
    ("INSERT OR REPLACE INTO crates VALUES ('x from shelves')", "crates"), ("DROP TABLE IF EXISTS crates, shelves", "crates shelves"), ("CREATE TABLE IF NOT EXISTS crates (id int)", "crates"),
    ('UPDATE "Crates" SET a = 1', "crates"), ("UPDATE [dbo].[crates] SET a = 1", "dbo.crates"), ("DELETE FROM `press`.`crates`", "press.crates"), ("DELETE FROM `press.crates`", "press.crates"),
    ("SELECT a FROM press . crates", "press.crates"), ("UPDATE ONLY crates SET a = 1", "crates"), ("DELETE TOP (5) FROM crates", "crates"), ("UPDATE TOP (5) crates SET a = 1", "crates"),
    ("WITH new_rows AS (SELECT * FROM crates), late (id) AS (SELECT 1) SELECT * FROM new_rows JOIN late ON 1 = 1", "crates"),
    ("WITH RECURSIVE t AS NOT MATERIALIZED (SELECT 1) INSERT INTO crates SELECT * FROM T", "crates"), ("WITH x AS (SELECT 1) SELECT 1; SELECT * FROM x", "x"),
    ("CREATE TEMP TABLE staging (id int); INSERT INTO crates SELECT id FROM shelves", "crates shelves"), ("SELECT * INTO #late FROM crates", "crates"), ("INSERT INTO @rows SELECT 1", ""),
    ("SELECT id INTO TEMP late FROM crates", "crates"), ("SELECT id INTO crates_copy FROM crates", "crates_copy crates"),
    ("CREATE FUNCTION f() AS $$ DECLARE n int; BEGIN SELECT id INTO n FROM crates; END $$", "crates"),
    ("UPDATE c SET a = 1 FROM crates c", "crates"), ("SELECT EXTRACT(year FROM day), TRIM(BOTH FROM name) FROM crates", "crates"), ("SELECT * FROM generate_series(1, 3), crates", "crates"),
    ("SELECT * FROM crates WHERE a IS DISTINCT FROM b", "crates"), ("INSERT INTO crates VALUES (1) ON CONFLICT (id) DO UPDATE SET a = 2", "crates"),
    ("INSERT INTO crates VALUES (1) ON DUPLICATE KEY UPDATE a = 2", "crates"), ("SELECT * FROM crates FOR UPDATE NOWAIT", "crates"), ("CREATE TABLE crates (a int ON UPDATE CASCADE)", "crates"),
    ("ALTER TABLE crates ADD COLUMN a int, ADD COLUMN b int", "crates"), ("MERGE INTO crates USING shelves ON 1 = 1 WHEN MATCHED THEN UPDATE SET a = 1", "crates"),
    ("TRUNCATE crates", "crates"), ("TRUNCATE ONLY crates, shelves CASCADE", "crates shelves"), ("TRUNCATE TABLE crates", "crates"), ("SELECT TRUNCATE(price, 2) FROM crates", "crates"),
    ("DELETE crates WHERE id = 1", "crates"), ("DELETE dbo.crates;", "dbo.crates"), ("DELETE TOP (5) crates", "crates"), ("DELETE c FROM crates c JOIN shelves s ON c.id = s.id", "crates shelves"),
    ("DELETE c, s FROM crates c, shelves s", "crates shelves"), ("GRANT DELETE ON crates TO press", ""), ("CREATE TABLE crates (a int ON DELETE CASCADE)", "crates"),
    ("INSERT crates (a) VALUES (1)", "crates"), ("INSERT IGNORE crates VALUES (1)", "crates"), ("INSERT TOP (5) crates SELECT * FROM shelves", "crates shelves"),
    ("INSERT HIGH_PRIORITY INTO crates VALUES (1)", "crates"), ("MERGE crates AS t USING shelves ON 1 = 1 WHEN NOT MATCHED THEN INSERT (a) VALUES (1)", "crates"),
    ("COPY crates FROM STDIN", ""), ("-- update from shelves\nDELETE FROM crates /* join bins */", "crates"), ("SELECT * FROM information_schema.columns", ""), ("SELECT 1 FROM dual", ""),
    ("SELECT * FROM {table}", ""), ("SELECT * FROM crates_{year}", ""), ("DELETE FROM $TABLE", ""), ("DELETE FROM %s", ""), ("DELETE FROM press.$TABLE", ""), ("SELECT * FROM", ""), ("", "")])
def test_the_tables_of_an_sql_text(text, tables):
    found, temporary = rules.sql_tables(text)
    assert sorted(".".join(parts) for parts in found if parts not in temporary) == sorted(tables.split())


# ---- which texts count as SQL

@pytest.mark.parametrize("new", [
    "Update the count from the file", "update the set from the file", "Select rows from disk", "Select the rows (all) from disk.", "Insert into the index", "Delete from the list; keep the rest",
    "Create table rows from a list", "Truncate names at 40 characters", "Truncate the names (all)", "Delete rows; keep the head", "Insert rows (all) into the page", "Insert rows; select the head", "TRUNCATE THE NAMES", "help='Delete rows where the key is empty'", "from os import path", "from orchard import rows\nimport json", "def join(rows): return rows", 'print("Select a row from the list")',
    'raise ValueError("cannot update rows from file")', "The rows don't come from disk, and the table isn't new", 'help="Drop table rows from the page."', "with open(path) as (rows): pass",
    'log("UPDATE THE COUNT FROM THE FILE")', "parse_rows(text)"])
def test_a_sentence_and_a_line_of_python_name_no_table(sample, new):
    _writes(sample, TARGET, claims=[_claim("crates")], new=new)
    assert _errors(sample) == []


@pytest.mark.parametrize("new", [
    "The migration updates the rows from the file.", "Update the count from the file.", "-- update the count from the file", "Select the rows from disk into the index.",
    "Delete from the list each row of today.", "Create the table from the notes."])
def test_a_sentence_on_an_sql_file_names_no_table(sample, new):
    _sql_output(sample, new)
    sample.index["claims"] = [_claim("crates")]
    assert _errors(sample) == []


@pytest.mark.parametrize(("new", "tables"), [
    ('db.execute("select id from shelves")', ["shelves"]), ("ROWS = '''\n  SELECT id\n  FROM shelves\n'''", ["shelves"]), ('q = "SELECT id " \\\n    "FROM shelves"', ["shelves"]),
    ('q = f"DELETE FROM shelves WHERE id = {row}"', ["shelves"]), ("const q = `update shelves set a = 1`", ["shelves"]), ("pd.read_sql('select a from shelves', db)", ["shelves"]),
    ("INSERT INTO shelves (id) VALUES (1)", ["shelves"]), ('q = "SELECT a FROM \\"Shelves\\""', ["shelves"]), ('q = f"SELECT a FROM {table}"', [])])
def test_a_statement_in_a_program_text_counts(sample, new, tables):
    _writes(sample, TARGET, claims=[_claim("crates")], new=new)
    assert _missing(sample) == tables


def test_a_part_of_a_statement_counts_in_an_sql_file_only(sample):
    _sql_output(sample, "LEFT JOIN shelves s ON s.id = c.id")
    assert _missing(sample) == ["shelves"]


def test_a_statement_in_a_document_names_no_written_table(sample):
    _writes(sample, TARGET, claims=[_claim("crates")])
    sample.task["changes"][0].update(new="`DROP TABLE shelves;`", home=["docs/parse-notes.md"])
    assert _errors(sample) == []


@pytest.mark.parametrize(("command", "tables"), [
    ("psql orchard <<EOF\ndelete from shelves\nEOF", ["shelves"]), ("sqlite3 orchard.db <<< 'delete from shelves'", ["shelves"]), ("echo 'delete from shelves' | psql orchard", ["shelves"]),
    ("docker exec db psql -c 'delete from shelves'", ["shelves"]), ("ssh box 'psql -c \"delete from shelves\"'", ["shelves"]), ("bash -c 'psql -c \"delete from shelves\"'", ["shelves"]),
    ("docker exec db sh -c 'psql -c \"delete from shelves\"'", ["shelves"]),
    ("python -c \"db.execute('delete from shelves')\"", ["shelves"]), ("python - <<'EOF'\nfrom os import path\ndb.execute('delete from shelves')\nEOF", ["shelves"]),
    ("mysql orchard --execute='delete from shelves'", ["shelves"]), ("psql orchard -c 'TRUNCATE shelves'", ["shelves"]), ("sqlcmd -Q 'delete shelves where id = 1'", ["shelves"]), ("sqlcmd -Q 'INSERT shelves (a) VALUES (1)'", ["shelves"]),
    ("python -c 'db.execute(\"TRUNCATE shelves\")'", ["shelves"]), ("C:/tools/psql.exe -c 'delete from shelves'", ["shelves"]),
    ("grep -c 'INSERT INTO shelves' src/orchard/parse.py", []), ("git log -S 'DROP TABLE shelves;'", []), ("echo 'DELETE FROM shelves;'", []), ("python -c 'from os import path'", []),
    ("python tools/count.py --note 'update the count from the file'", []), ("psql -c \"delete from $TABLE\"", []), ("sqlite3 orchard.db '.tables'", []), ("psql -c 'delete from", []), ("", [])])
def test_the_sql_of_a_command(command, tables):
    found = [".".join(parts) for text in rules._command_texts(command, False) for parts in rules.sql_tables(text)[0]]
    assert list(dict.fromkeys(found)) == tables


def test_a_command_of_powershell_counts():
    assert [rules.sql_tables(text)[0] for text in rules._command_texts('Invoke-Sqlcmd -Query "DELETE FROM [dbo].[shelves]"', True)] == [[("dbo", "shelves")]]
