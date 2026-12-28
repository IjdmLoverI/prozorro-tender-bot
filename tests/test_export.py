from dataclasses import replace
from datetime import datetime
from io import BytesIO
from zoneinfo import ZoneInfo

from openpyxl import load_workbook

from tenderbot.export import COLUMNS, build_xlsx

KYIV = ZoneInfo("Europe/Kyiv")


def test_workbook(pumps, printers):
    found = datetime.fromisoformat("2026-10-01T12:30:00+00:00")
    data = build_xlsx([(found, pumps), (found, printers)], KYIV)
    ws = load_workbook(BytesIO(data)).active

    assert [c.value for c in ws[1]] == [name for name, _ in COLUMNS]
    assert ws.max_row == 3
    row = {name: ws.cell(row=2, column=i).value for i, (name, _) in enumerate(COLUMNS, 1)}
    assert row["Знайдено"] == datetime(2026, 10, 1, 15, 30)  # local wall time
    assert row["ID"] == "UA-2026-10-01-007508-a"
    assert row["Сума"] == 266666.66
    assert row["ПДВ"] == "без ПДВ"
    assert row["Пропозиції до"] == datetime(2026, 10, 19, 9, 0)
    assert row["ДК021"] == "42120000-6"
    assert ws.cell(row=2, column=len(COLUMNS)).hyperlink.target == pumps.url
    assert ws.cell(row=2, column=6).number_format == "#,##0.00"
    assert ws.freeze_panes == "A2"
    assert ws.auto_filter.ref == "A1:L3"


def test_text_from_the_api_never_becomes_a_formula(pumps):
    title = '=HYPERLINK("https://example.com","x")'
    tender = replace(pumps, title=title, buyer="=1+1")
    data = build_xlsx([(datetime.fromisoformat("2026-10-01T12:30:00+00:00"), tender)], KYIV)
    ws = load_workbook(BytesIO(data)).active
    assert [(c.value, c.data_type) for c in ws[2][2:4]] == [(title, "s"), ("=1+1", "s")]


def test_empty_workbook_still_has_a_header():
    ws = load_workbook(BytesIO(build_xlsx([], KYIV))).active
    assert ws.max_row == 1
