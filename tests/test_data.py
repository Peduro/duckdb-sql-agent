from sqlagent.data import open_for_build


def test_build_connection_accepts_quiet_and_extension_dir(tmp_path):
    # the serverless fallback path: quiet build with extensions kept under the temp directory
    ext_dir = tmp_path / "ext"
    con = open_for_build(str(tmp_path / "t.duckdb"), ext_dir=str(ext_dir), quiet=True)
    try:
        assert con.execute("SELECT current_setting('enable_progress_bar')").fetchone()[0] is False
        assert ext_dir.is_dir()
    finally:
        con.close()
