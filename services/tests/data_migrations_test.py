"""PostgreSQL の版のファイル(store/postgres/migrations)。Flyway と同じ順に並び、名前の誤りを断る。"""
from __future__ import annotations

import pytest

from racopilot import db


def test_versions_sort_numerically_like_flyway(tmp_path):
    for name in ("V10__ten.sql", "V2__two.sql", "V1__init.sql", "V2_1__two_one.sql"):
        (tmp_path / name).write_text("SELECT 1;", encoding="utf-8")
    assert [p.name for p in db.migration_files(tmp_path)] == [
        "V1__init.sql", "V2__two.sql", "V2_1__two_one.sql", "V10__ten.sql"]


@pytest.mark.parametrize("name", ["V1_init.sql", "v1__init.sql", "init.sql", "V__init.sql"])
def test_misnamed_file_is_refused(tmp_path, name):
    (tmp_path / name).write_text("SELECT 1;", encoding="utf-8")
    with pytest.raises(ValueError):
        db.migration_files(tmp_path)


def test_same_version_twice_is_refused(tmp_path):
    (tmp_path / "V1__a.sql").write_text("SELECT 1;", encoding="utf-8")
    (tmp_path / "V1.0__b.sql").write_text("SELECT 1;", encoding="utf-8")
    with pytest.raises(ValueError):
        db.migration_files(tmp_path)


def test_repository_migrations_are_well_formed():
    assert db.migration_files(db.RA_MIGRATIONS)[0].name == "V1__init.sql"
    assert db.migration_files(db.VAULT_MIGRATIONS)[0].name == "V1__init.sql"


def test_all_versions_applied(pg_dsn):
    """最後の版(V2)の列まで当たっている。"""
    with db.connect(pg_dsn) as conn:
        cols = {r["column_name"] for r in conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'subscriber_profile'")}
    assert {"holder_since", "deactivated_at"} <= cols
