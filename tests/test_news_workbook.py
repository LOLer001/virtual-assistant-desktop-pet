from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zoneinfo import ZoneInfo

from openpyxl import load_workbook

from desktop_pet.news_workbook import write_news_workbook


class NewsWorkbookTests(unittest.TestCase):
    def test_writes_chinese_headlines_and_external_hyperlinks(self):
        article = "https://news.cctv.com/2026/12/09/example.shtml?edition=1&language=zh"
        headline = {
            "posted": datetime(2026, 12, 9, 1, 30, tzinfo=timezone.utc),
            "title": "中文新闻标题",
            "source": "央视网",
            "link": article,
        }
        with TemporaryDirectory() as temporary:
            report = Path(temporary) / "reports" / "news.xlsx"
            write_news_workbook(report, [headline], ZoneInfo("Asia/Shanghai"))
            workbook = load_workbook(report)
            self.addCleanup(workbook.close)
            sheet = workbook["中文新闻"]
            self.assertEqual([cell.value for cell in sheet[1]], ["发布时间", "标题", "来源", "原文链接"])
            self.assertEqual(sheet["A2"].value, datetime(2026, 12, 9, 9, 30))
            self.assertEqual(sheet["B2"].value, "中文新闻标题")
            self.assertEqual(sheet["C2"].value, "央视网")
            self.assertEqual(sheet["D2"].value, "打开原文")
            self.assertEqual(sheet["D2"].hyperlink.target, article)
            self.assertEqual(sheet.freeze_panes, "A2")
            self.assertTrue(sheet["B2"].alignment.wrap_text)

    def test_keeps_untrusted_text_literal_and_rejects_unsafe_hyperlinks(self):
        unsafe = (
            "file:///C:/private.txt", "javascript:alert(1)", "//example.com/",
            "https://user:password@example.com/", "\nhttps://example.com/", "https://example.com/\x00",
            "https://example.com\\@elsewhere.example/", "https://[malformed/", "https://example.com:invalid/",
        )
        headline = {
            "posted": datetime(2026, 12, 9, tzinfo=timezone.utc),
            "title": '=HYPERLINK("danger")\x00',
            "source": "#N/A",
        }
        with TemporaryDirectory() as temporary:
            report = Path(temporary) / "news.xlsx"
            write_news_workbook(report, [{**headline, "link": link} for link in unsafe], timezone.utc)
            workbook = load_workbook(report)
            self.addCleanup(workbook.close)
            for _, title, source, link in tuple(workbook.active.rows)[1:]:
                self.assertEqual((title.data_type, title.value), ("s", '=HYPERLINK("danger")'))
                self.assertEqual((source.data_type, source.value), ("s", "#N/A"))
                self.assertIsNone(link.hyperlink)
                self.assertEqual(link.value, "链接不可用")
