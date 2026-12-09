"""Write a local Excel report with links to the original news articles."""

from datetime import tzinfo
from pathlib import Path
import re
from urllib.parse import urlsplit

from openpyxl import Workbook
from openpyxl.cell.cell import Cell
from openpyxl.styles import Alignment, Font, PatternFill


_ILLEGAL_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_UNSAFE_URL = re.compile(r"[\s\x00-\x1f\x7f\\]")


def _set_text(cell: Cell, value: str) -> None:
    cell.value = _ILLEGAL_XML.sub("", value)
    cell.data_type = "s"


def _article_url(value: object) -> str | None:
    if not isinstance(value, str) or _UNSAFE_URL.search(value) or _ILLEGAL_XML.search(value):
        return None
    try:
        url = urlsplit(value)
        if url.scheme in {"http", "https"} and url.hostname and url.username is None and url.port != 0:
            return value
    except ValueError:
        pass
    return None


def write_news_workbook(path: Path, headlines: list[dict], display_zone: tzinfo) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "中文新闻"
    sheet.freeze_panes = "A2"
    sheet.append(("发布时间", "标题", "来源", "原文链接"))
    sheet.row_dimensions[1].height = 24
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill(fill_type="solid", fgColor="1F3A58")
        cell.alignment = Alignment(vertical="center")
    for column, width in {"A": 25, "B": 76, "C": 24, "D": 15}.items():
        sheet.column_dimensions[column].width = width

    row_alignment = Alignment(vertical="center", wrap_text=True)
    for index, entry in enumerate(headlines, start=2):
        posted = sheet.cell(index, 1, entry["posted"].astimezone(display_zone).replace(tzinfo=None))
        posted.number_format = "yyyy-mm-dd hh:mm"
        _set_text(sheet.cell(index, 2), entry["title"])
        _set_text(sheet.cell(index, 3), entry["source"])
        link = sheet.cell(index, 4)
        target = _article_url(entry["link"])
        if target:
            link.value = "打开原文"
            link.hyperlink = target
            link.style = "Hyperlink"
        else:
            link.value = "链接不可用"
        for cell in sheet[index]:
            cell.alignment = row_alignment

    sheet.auto_filter.ref = sheet.dimensions
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
