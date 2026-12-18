"""Tests for talkgroup names: keyed by system, saved atomically, read from lists."""

from __future__ import annotations

import json

from bettersdr.core.talkgroups import (
    TalkgroupBook,
    TalkgroupName,
    key_of,
    read_csv,
    read_csv_file,
    system_key,
)
from bettersdr.decode.p25 import P25State

KEY = system_key(0xBEE00, 0x1A2)
OTHER = system_key(0xBEE00, 0x3C4)

# The shape of RadioReference's talkgroup download, as trunk-recorder documents
# it and reads it. The numbers and names are made up.
RADIOREFERENCE = """\
"Decimal","Hex","Alpha Tag","Mode","Description","Tag","Category"
"1001","3e9","FD Disp","D","Fire Dispatch","Fire Dispatch","County Fire"
"1002","3ea","FD Tac 2","T","Fire Tactical 2","Fire-Tac","County Fire"
"2001","7d1","PD N","DE","Police - North Precinct","Law Dispatch","City Police"
"""
FIRE_DISPATCH = TalkgroupName(1001, "Fire Dispatch", "County Fire", "Fire Dispatch")


def test_a_system_is_named_by_its_identity_and_not_before():
    assert system_key(0xBEE00, 0x1A2) == "P25 BEE00-1A2"
    assert system_key(None, 0x1A2) is None
    assert system_key(0xBEE00, None) is None
    assert key_of(P25State(wacn=0xBEE00, system_id=0x1A2)) == KEY
    assert key_of(P25State(nac=0x293)) is None


def test_a_name_belongs_to_its_system():
    book = TalkgroupBook()
    book.set_name(KEY, 3101, "Fire Dispatch")
    assert book.names(KEY) == {3101: "Fire Dispatch"}
    assert book.names(OTHER) == {}
    assert book.names(None) == {}


def test_with_no_system_there_is_nowhere_to_put_a_name():
    book = TalkgroupBook()
    assert book.set_name(None, 3101, "Fire Dispatch") is None
    assert book.systems == {}


def test_an_empty_name_gives_the_number_back():
    book = TalkgroupBook()
    book.set_name(KEY, 3101, "Fire Dispatch")
    assert book.set_name(KEY, 3101, "   ") is None
    assert book.names(KEY) == {}
    assert KEY not in book.systems


def test_a_name_is_tidied_but_otherwise_kept_as_typed():
    book = TalkgroupBook()
    entry = book.set_name(KEY, 3101, "  Fire   Dispatch ")
    assert entry is not None and entry.name == "Fire Dispatch"


def test_a_number_no_talkgroup_can_have_is_refused():
    book = TalkgroupBook()
    assert book.set_name(KEY, 0, "Nobody") is None
    assert book.set_name(KEY, 70_000, "Too big") is None
    assert book.names(KEY) == {}


def test_a_rename_keeps_what_the_list_said_about_the_group():
    book = TalkgroupBook()
    book.add(KEY, TalkgroupName(1001, "Fire Dispatch", "County Fire", "Fire Dispatch"))
    book.set_name(KEY, 1001, "Fire North")
    entry = book.get(KEY, 1001)
    assert entry == TalkgroupName(1001, "Fire North", "County Fire", "Fire Dispatch")


def test_remove_says_whether_there_was_anything_to_remove():
    book = TalkgroupBook()
    book.set_name(KEY, 3101, "Fire Dispatch")
    assert book.remove(KEY, 3101)
    assert not book.remove(KEY, 3101)


def test_a_change_is_seen_by_the_next_lookup():
    book = TalkgroupBook()
    book.set_name(KEY, 3101, "Fire Dispatch")
    first = book.names(KEY)
    revision = book.revision
    book.set_name(KEY, 3102, "Fire Tac")
    assert book.revision > revision
    assert book.names(KEY) == {3101: "Fire Dispatch", 3102: "Fire Tac"}
    assert first == {3101: "Fire Dispatch"}


def test_naming_a_talkgroup_what_it_is_already_called_changes_nothing():
    book = TalkgroupBook()
    book.set_name(KEY, 3101, "Fire Dispatch")
    revision = book.revision
    book.set_name(KEY, 3101, "Fire Dispatch")
    assert book.revision == revision


def test_names_survive_a_save_and_a_load(tmp_path):
    path = tmp_path / "talkgroups.json"
    book = TalkgroupBook(path)
    book.add(KEY, TalkgroupName(1001, "Fire Dispatch", "County Fire", "Dispatch"))
    book.set_name(OTHER, 7, "Schools")
    assert book.save()
    again = TalkgroupBook.open(path)
    assert again.get(KEY, 1001) == TalkgroupName(
        1001, "Fire Dispatch", "County Fire", "Dispatch"
    )
    assert again.names(OTHER) == {7: "Schools"}


def test_a_damaged_file_is_an_empty_book_not_an_error(tmp_path):
    path = tmp_path / "talkgroups.json"
    path.write_text("{ not json", encoding="utf-8")
    assert TalkgroupBook.open(path).systems == {}
    path.write_text(json.dumps({"systems": {KEY: [{"talkgroup": "x"}, 5]}}))
    assert TalkgroupBook.open(path).systems == {}


def test_a_stored_entry_that_is_only_partly_readable_is_kept_where_it_can_be(tmp_path):
    path = tmp_path / "talkgroups.json"
    stored = {"systems": {KEY: [{"talkgroup": 1001, "name": "Fire"}, {"name": "?"}]}}
    path.write_text(json.dumps(stored))
    assert TalkgroupBook.open(path).names(KEY) == {1001: "Fire"}


def test_a_radioreference_list_reads_its_description_as_the_name():
    entries = list(read_csv(RADIOREFERENCE))
    assert [entry.talkgroup for entry in entries] == [1001, 1002, 2001]
    assert entries[0] == FIRE_DISPATCH
    assert entries[2].name == "Police - North Precinct"
    assert entries[2].group == "City Police"
    assert entries[2].notes == "Law Dispatch"


def test_the_short_tag_is_the_name_where_there_is_no_description():
    text = 'Decimal,Hex,Alpha Tag,Mode,Description,Tag,Category\n1001,3e9,FD Disp,D,,,\n'
    assert [entry.name for entry in read_csv(text)] == ["FD Disp"]


def test_a_trunk_recorder_list_with_no_header_is_read_by_position():
    text = (
        "1001,3e9,FD Disp,D,Fire Dispatch,Fire Dispatch,County Fire,1\n"
        "2001,7d1,PD N,DE,Police North,Law Dispatch,City Police,2\n"
    )
    entries = list(read_csv(text))
    assert entries[0] == FIRE_DISPATCH
    assert entries[1].name == "Police North"


def test_a_list_typed_by_hand_is_a_number_and_a_name():
    entries = list(read_csv("1001,Fire Dispatch\n1002,Fire Tac,County Fire\n"))
    assert entries == [
        TalkgroupName(1001, "Fire Dispatch"),
        TalkgroupName(1002, "Fire Tac", "County Fire"),
    ]


def test_a_list_with_only_hex_numbers_is_read_in_hex():
    entries = list(read_csv("Hex,Alpha Tag\n3e9,FD Disp\n"))
    assert entries == [TalkgroupName(1001, "FD Disp")]


def test_a_table_pasted_from_a_web_page_is_read_tab_separated():
    text = "DEC\tHEX\tMode\tAlpha Tag\tDescription\tTag\n1001\t3e9\tD\tFD\tFire\tFire\n"
    assert list(read_csv(text)) == [TalkgroupName(1001, "Fire", "", "Fire")]


def test_a_row_without_a_number_or_a_name_is_passed_over():
    text = "talkgroup,name\nabc,Nobody\n1001,\n1002,Fire Tac\n0,Zero\n"
    assert [entry.talkgroup for entry in read_csv(text)] == [1002]


def test_an_import_replaces_the_names_it_lists_and_keeps_the_rest():
    book = TalkgroupBook()
    book.set_name(KEY, 1001, "Mine")
    book.set_name(KEY, 9999, "Also mine")
    assert book.from_csv(KEY, RADIOREFERENCE) == 3
    names = book.names(KEY)
    assert names[1001] == "Fire Dispatch"
    assert names[9999] == "Also mine"


def test_an_import_can_start_the_system_afresh():
    book = TalkgroupBook()
    book.set_name(KEY, 9999, "Old")
    book.from_csv(KEY, RADIOREFERENCE, merge=False)
    assert 9999 not in book.names(KEY)


def test_an_import_with_no_system_takes_nothing():
    assert TalkgroupBook().from_csv(None, RADIOREFERENCE) == 0


def test_what_is_exported_reads_back_the_same():
    book = TalkgroupBook()
    book.from_csv(KEY, RADIOREFERENCE)
    text = book.to_csv(KEY)
    assert text.splitlines()[0] == "talkgroup,name,group,notes"
    again = TalkgroupBook()
    assert again.from_csv(KEY, text) == 3
    assert again.entries(KEY) == book.entries(KEY)


def test_a_file_saved_with_a_byte_order_mark_does_not_name_a_column_after_it(tmp_path):
    path = tmp_path / "list.csv"
    path.write_bytes(b"\xef\xbb\xbf" + RADIOREFERENCE.encode("utf-8"))
    assert len(list(read_csv(read_csv_file(path)))) == 3


def test_a_file_in_the_old_windows_code_page_is_still_read(tmp_path):
    path = tmp_path / "list.csv"
    path.write_bytes("1001,Caf\xe9 Patrol\n".encode("cp1252"))
    assert [entry.name for entry in read_csv(read_csv_file(path))] == ["Caf\xe9 Patrol"]
