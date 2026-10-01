"""Matches as an Excel workbook."""

from __future__ import annotations

from datetime import datetime
from io import BytesIO
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from tenderbot.models import Tender
from tenderbot.regions import canonical_region

COLUMNS: list[tuple[str, int]] = [
    ("Знайдено", 17),
    ("ID", 24),
    ("Назва", 60),
    ("Замовник", 45),
    ("Область", 24),
    ("Сума", 16),
    ("Валюта", 8),
    ("ПДВ", 8),
    ("Пропозиції до", 17),
    ("ДК021", 14),
    ("Опис ДК021", 40),
    ("Посилання", 20),
]


def _naive(value: datetime | None, zone: ZoneInfo) -> datetime | None:
    # Excel has no time zones: write the local wall time.
    return value.astimezone(zone).replace(tzinfo=None) if value else None


def build_xlsx(rows: list[tuple[datetime, Tender]], zone: ZoneInfo) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Тендери"
    ws.append([name for name, _ in COLUMNS])
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="2453A8")
    for i, (_, width) in enumerate(COLUMNS, 1):
        ws.column_dimensions[get_column_letter(i)].width = width

    for found_at, t in rows:
        cpv = t.main_cpv
        vat = {True: "з ПДВ", False: "без ПДВ"}.get(t.vat_included, "")
        ws.append(
            [
                _naive(found_at, zone),
                t.tender_id,
                t.title,
                t.buyer,
                canonical_region(t.buyer_region) or t.buyer_region or "",
                t.amount,
                t.currency or "",
                vat,
                _naive(t.end_date, zone),
                cpv.cpv_id if cpv else "",
                cpv.cpv_description if cpv else "",
                "Prozorro",
            ]
        )
        r = ws.max_row
        link = ws.cell(row=r, column=len(COLUMNS))
        link.hyperlink = t.url
        link.font = Font(color="0563C1", underline="single")
        ws.cell(row=r, column=1).number_format = "dd.mm.yyyy hh:mm"
        ws.cell(row=r, column=6).number_format = "# ##0.00"
        ws.cell(row=r, column=9).number_format = "dd.mm.yyyy hh:mm"

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
