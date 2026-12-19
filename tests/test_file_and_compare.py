"""Unit tests for ZIP extraction, Zip-Slip protection, ES_SKIP.ON, single-pass compare, and search."""

from __future__ import annotations

import zipfile

import pytest

from services import file_manager
from services.file_manager import (
    build_source_index,
    extract_all_zip,
    parse_software_list_text,
    resolve_and_stage_packages,
    safe_extract_zip,
    validate_safe_pc_output_dir,
)
from services.file_search import find_files_by_name
from services.folder_compare import compare_folders_once


def _make_zip(zip_path, entries: dict[str, bytes]):
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)


def test_zip_slip_is_blocked(tmp_path):
    bad_zip = tmp_path / "evil.zip"
    _make_zip(bad_zip, {"../escape.txt": b"boom"})
    with pytest.raises(ValueError, match="Zip-Slip"):
        safe_extract_zip(str(bad_zip), str(tmp_path / "out"))


def test_extract_all_zip_keeps_originals_in_zip_goc(tmp_path):
    _make_zip(tmp_path / "SC4N_81BR.001.001.zip", {"lang.bin": b"abc"})
    has_zip, txt_path, folders = extract_all_zip(str(tmp_path), archive_subdir="ZIP_GOC")
    assert has_zip is True
    assert folders == ["SC4N_81BR.001.001"]
    assert (tmp_path / "ZIP_GOC" / "SC4N_81BR.001.001.zip").is_file()
    assert (tmp_path / "SC4N_81BR.001.001" / "lang.bin").read_bytes() == b"abc"
    assert txt_path and (tmp_path / "ten_folder_soft_da_giai_nen.txt").is_file()


def test_resolve_stage_handles_s_prefix_skip_old_and_collisions(tmp_path):
    vault = tmp_path / "vault"
    zip_dir = vault / "ZIP_GOC"
    old_dir = vault / "OLD"
    zip_dir.mkdir(parents=True)
    old_dir.mkdir(parents=True)

    _make_zip(zip_dir / "SC4N_81BR.001.001.zip", {"inner/fw1.bin": b"111"})
    _make_zip(zip_dir / "SC4N_81DK.001.001.zip", {"inner/fw1.bin": b"222"})
    _make_zip(old_dir / "SC4N_9999.001.001.zip", {"inner/old.bin": b"000"})
    (vault / "ES_SKIP.ON").write_bytes(b"")

    codes = parse_software_list_text("C4N_81BR.001.001, SC4N_81DK.001.001\nES_SKIP.ON; C4N_9999.001.001")
    stage = resolve_and_stage_packages(str(vault), codes, str(tmp_path / "stage"), require_zip=True)
    assert stage.missing_items == ["C4N_9999.001.001 (không thấy file .zip gốc)"]
    assert len(stage.collision_warnings) == 1
    assert "fw1.bin" in stage.staged_files
    assert "ES_SKIP.ON" in stage.staged_files


def test_single_pass_compare_and_system_volume_ignore(tmp_path):
    ref = tmp_path / "ref"
    usb = tmp_path / "usb"
    ref.mkdir()
    usb.mkdir()
    (ref / "a.bin").write_bytes(b"ABCD")
    (usb / "a.bin").write_bytes(b"ABCD")
    svi = usb / "System Volume Information"
    svi.mkdir()
    (svi / "WPSettings.dat").write_bytes(b"sysdata")

    assert compare_folders_once(str(usb), str(ref), check_hash=True).is_ok is True

    # Same size, different byte content -> caught by SHA-256!
    (usb / "a.bin").write_bytes(b"ABCE")
    rep_hash = compare_folders_once(str(usb), str(ref), check_hash=True)
    assert rep_hash.is_ok is False
    assert rep_hash.hash_diffs == ["a.bin"]

    # Missing file
    (usb / "a.bin").unlink()
    rep_miss = compare_folders_once(str(usb), str(ref), check_hash=True)
    assert rep_miss.is_ok is False
    assert rep_miss.only_in_ref == ["a.bin"]


def test_find_files_by_name(tmp_path):
    sub = tmp_path / "m1"
    sub.mkdir()
    (sub / "SC4N_81BR.001.001.zip").write_bytes(b"x")
    (tmp_path / "other.txt").write_text("y", encoding="utf-8")
    hits = find_files_by_name(str(tmp_path), "SC4N*.zip")
    assert len(hits) == 1
    assert hits[0][0].endswith("SC4N_81BR.001.001.zip")


def test_short_terms_blocked_and_exact_beats_bootin(tmp_path):
    vault = tmp_path / "vault"
    zip_dir = vault / "ZIP_GOC"
    zip_dir.mkdir(parents=True)
    _make_zip(zip_dir / "SC0V_S000.005.406.zip", {"std.bin": b"STD"})
    _make_zip(zip_dir / "SC0V_S000.005.406_BOOTIN.zip", {"boot.bin": b"BOOT"})
    _make_zip(zip_dir / "SC48_S000.D01.004_BOOTIN.zip", {"c48boot.bin": b"C48"})

    stage_dir = tmp_path / "stage"
    res = resolve_and_stage_packages(
        str(vault),
        ["C0V", "3AX0", "C0V_S000.005.406", "C48_S000.D01.004"],
        str(stage_dir),
        require_zip=True,
    )
    assert "C0V (không thấy file .zip gốc)" in res.missing_items
    assert "3AX0 (không thấy file .zip gốc)" in res.missing_items
    assert res.matched_sources["C0V_S000.005.406"].endswith("SC0V_S000.005.406.zip")
    assert res.matched_sources["C48_S000.D01.004"].endswith("SC48_S000.D01.004_BOOTIN.zip")
    assert "std.bin" in res.staged_files and "boot.bin" not in res.staged_files


def test_fat32_case_insensitive_filename_compare(tmp_path):
    ref = tmp_path / "ref"
    usb = tmp_path / "usb"
    ref.mkdir()
    usb.mkdir()
    (ref / "ES_SKIP.ON").write_bytes(b"SKIP")
    (usb / "es_skip.on").write_bytes(b"SKIP")
    rep = compare_folders_once(str(usb), str(ref), check_hash=True)
    assert rep.is_ok is True


def test_dot_old_dir_ignored_and_folder_fallback_tracked(tmp_path):
    vault = tmp_path / "vault"
    dot_old = vault / "1.old" / "SC4N_9999.001.001"
    dot_old.mkdir(parents=True)
    (dot_old / "old.bin").write_bytes(b"OLD")

    active = vault / "SC4N_S000.D01.004"
    active.mkdir(parents=True)
    (active / "fw.bin").write_bytes(b"ACTIVE")

    stage = resolve_and_stage_packages(
        str(vault),
        ["SC4N_9999.001.001", "SC4N_S000.D01.004"],
        str(tmp_path / "stage"),
        prefer_zip=True,
        require_zip=False,
    )
    assert stage.missing_items == ["SC4N_9999.001.001"]
    assert stage.folder_fallback_items == ["SC4N_S000.D01.004"]
    assert "fw.bin" in stage.staged_files


def test_validate_safe_pc_output_dir_and_non_destructive_stage(tmp_path, monkeypatch):
    src_dir = tmp_path / "src"
    vault_dir = tmp_path / "vault"
    out_dir = tmp_path / "out_ref"
    src_dir.mkdir()
    vault_dir.mkdir()
    out_dir.mkdir()

    monkeypatch.setattr(
        file_manager,
        "is_removable_drive",
        lambda p: str(p).upper().startswith("E:"),
    )
    with pytest.raises(PermissionError, match="USB"):
        validate_safe_pc_output_dir(r"E:\check_out", src_dir=str(src_dir), vault_root=str(vault_dir))
    with pytest.raises(PermissionError):
        validate_safe_pc_output_dir("D:\\", src_dir=str(src_dir), vault_root=str(vault_dir))
    with pytest.raises(PermissionError):
        validate_safe_pc_output_dir(str(src_dir), src_dir=str(src_dir), vault_root=str(vault_dir))
    with pytest.raises(PermissionError):
        validate_safe_pc_output_dir(str(vault_dir / "Polaris"), src_dir=str(src_dir), vault_root=str(vault_dir))

    assert validate_safe_pc_output_dir(str(out_dir), src_dir=str(src_dir), vault_root=str(vault_dir)) == str(out_dir)

    keep_file = out_dir / "keep_me.txt"
    keep_file.write_text("KEEP", encoding="utf-8")
    _make_zip(src_dir / "SC4N_S000.D01.004.zip", {"fw.bin": b"DATA"})
    stage = resolve_and_stage_packages(
        str(src_dir),
        ["SC4N_S000.D01.004"],
        str(out_dir),
        clean_destination=False,
    )
    assert keep_file.is_file() and keep_file.read_text(encoding="utf-8") == "KEEP"
    assert (out_dir / "fw.bin").read_bytes() == b"DATA"
    assert "fw.bin" in stage.staged_files


def test_source_index_skips_nested_subzips_and_mode2_extract_unwraps(tmp_path):
    vault = tmp_path / "vault"
    unpacked = vault / "S2XC_81XM.004.401"
    unpacked.mkdir(parents=True)
    _make_zip(unpacked / "optlangimage.zip", {"lang.dat": b"SUB"})
    (unpacked / "main.bin").write_bytes(b"MAIN")

    idx = build_source_index(str(vault))
    assert not any("optlangimage" in stem.lower() for stem, *_ in idx.zips)
    assert any(dname == "S2XC_81XM.004.401" for dname, *_ in idx.folders)

    # Mixed root-file + subfolder ZIP must extract cleanly inside <stem>/ without spilling loose files
    mixed_dir = tmp_path / "mixed"
    mixed_dir.mkdir()
    _make_zip(
        mixed_dir / "SC0V_MIX.001.001.zip",
        {"root.bin": b"R", "sub/child.bin": b"C"},
    )
    has_zip, _, folders = extract_all_zip(str(mixed_dir), archive_subdir="ZIP_GOC")
    assert has_zip is True
    assert folders == ["SC0V_MIX.001.001"]
    assert not (mixed_dir / "root.bin").exists()
    assert (mixed_dir / "SC0V_MIX.001.001" / "root.bin").read_bytes() == b"R"
    assert (mixed_dir / "SC0V_MIX.001.001" / "sub" / "child.bin").read_bytes() == b"C"
