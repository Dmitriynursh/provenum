"""Отпечаток проекта замечает подмену файла, у которого сохранены размер и время изменения."""

import os

from analyst.service.files import ProjectFiles


def test_swapped_file_with_the_same_size_and_time_changes_the_fingerprint(tmp_path):
    root = tmp_path / "p"
    (root / "steps").mkdir(parents=True)
    f = root / "steps" / "a.sql"
    f.write_text("select 1", encoding="utf-8")
    files = ProjectFiles(root)
    before = files.fingerprint()
    assert files.fingerprint() == before
    st = f.stat()
    f.write_text("select 2", encoding="utf-8")
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert (f.stat().st_size, f.stat().st_mtime_ns) == (st.st_size, st.st_mtime_ns)
    assert files.fingerprint() != before
