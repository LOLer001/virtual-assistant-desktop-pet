from datetime import UTC, datetime
from email.message import Message
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from desktop_pet import codex_reset


def _event(event_id, at, **kwargs):
    return {
        "id": event_id,
        "announced_at": at,
        "type": "reset",
        "group": "reset",
        "scope": "global",
        "confirmed": True,
        "preview": False,
        "url": f"https://x.com/thsottiaux/status/{event_id}",
        **kwargs,
    }


class CodexResetTests(TestCase):
    def fetch(self, events, **forecast):
        with patch.object(codex_reset, "_read_json",
                          side_effect=[{"events": events}, {"official_signal": None, **forecast}]):
            return codex_reset.fetch_reset_updates()

    def test_confirmed_global_resets_only_and_in_publication_order(self):
        updates = self.fetch([
            _event("11111", "2026-12-11T08:00:00+08:00"),
            _event("22222", "2026-12-11T00:00:01Z"),
            _event("33333", "2026-12-12T00:00:00Z", confirmed=False),
            _event("44444", "2026-12-12T00:00:00Z", scope="individual"),
            _event("55555", "2026-12-12T00:00:00Z", type="credits", group="credits"),
            _event("66666", "2026-12-12T00:00:00Z", preview=True),
            _event("77777", "2026-12-12T00:00:00"),
        ], probabilities={"rounded_24h": 100}, teased_window={"target_at": "2026-12-12T01:00:00Z"})
        self.assertEqual([update.key for update in updates], ["reset:22222", "reset:11111"])
        self.assertEqual(updates[1].published_at, datetime(2026, 12, 11, tzinfo=UTC))

    def test_alert_uses_actual_confirmation_and_deduplicates_original_post(self):
        updates = self.fetch([
            _event("11111", "2026-12-12T04:00:02Z"),
            _event("22222", "2026-12-12T04:09:55Z"),
        ], latest_alert={
            "id": "11111",
            "kind": "reset",
            "state": "confirmed",
            "source_at": "2026-12-12T04:00:02Z",
            "confirmed_at": "2026-12-12T04:09:55Z",
            "confirmation_url": "https://x.com/thsottiaux/status/22222",
        })
        self.assertEqual(updates, (codex_reset.ResetUpdate(
            "reset:11111", datetime(2026, 12, 12, 4, 9, 55, tzinfo=UTC), None,
            "reset", "https://x.com/thsottiaux/status/22222",
        ),))

    def test_documented_announcement_state_works_without_optional_fields(self):
        updates = self.fetch([{
            "id": "11111", "type": "reset", "group": "reset", "announcement_state": "announced",
            "announced_at": "2026-12-12T04:09:55Z",
        }])
        self.assertEqual(updates[0].kind, "reset")

    def test_official_deadline_is_separate_from_a_confirmed_reset(self):
        updates = self.fetch([], official_signal={
            "tweet_id": "11111",
            "at": "2026-12-12T04:09:55Z",
            "url": "https://x.com/thsottiaux/status/11111",
            "signal_type": "dated_commitment",
            "window": {
                "start_at": "2026-12-12T04:09:55Z", "end_at": "2026-12-12T07:00:00Z",
                "target_kind": "deadline", "target_at": "2026-12-12T07:00:00Z",
            },
        })
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0].key, "announced:11111")
        self.assertEqual(updates[0].scheduled_for, datetime(2026, 12, 12, 7, tzinfo=UTC))
        self.assertEqual(updates[0].schedule_kind, "deadline")

    def test_only_explicit_source_signals_become_announcements(self):
        signal = {
            "tweet_id": "11111", "at": "2026-12-12T04:09:55Z",
            "url": "https://x.com/thsottiaux/status/11111", "signal_type": "promise",
        }
        promised, = self.fetch([], official_signal=signal)
        self.assertEqual(promised.kind, "announced")
        self.assertIsNone(promised.scheduled_for)
        for bad_signal in (
            {**signal, "signal_type": "hint"},
            {**signal, "signal_type": []},
            {**signal, "url": "https://x.com.evil.test/thsottiaux/status/11111"},
            {**signal, "url": "https://x.com/thsottiaux/status/22222"},
        ):
            self.assertFalse(self.fetch([], official_signal=bad_signal))

    def test_untrusted_links_never_leave_the_json_source(self):
        update, = self.fetch([_event("11111", "2026-12-11T00:00:00Z", url="https://untrusted.test/")])
        self.assertEqual(update.source_url, "https://codex-reset.com/timeline/")

    def test_transport_is_bounded_identified_and_rejects_invalid_json(self):
        with patch.object(codex_reset, "build_opener") as make_opener:
            opener = make_opener.return_value
            response = opener.open.return_value.__enter__.return_value
            response.headers = Message()
            response.headers["Content-Type"] = "application/json"
            response.read.return_value = b""
            with self.assertRaises(codex_reset.ResetFeedError):
                codex_reset._read_json("https://codex-reset.com/api/timeline")
            request = opener.open.call_args.args[0]
            self.assertEqual(request.get_method(), "GET")
            self.assertEqual(request.get_full_url(), "https://codex-reset.com/api/timeline")
            self.assertEqual(request.get_header("User-agent"), codex_reset._USER_AGENT)
            response.read.assert_called_once_with(codex_reset._MAX_BYTES + 1)
            self.assertIsNone(make_opener.call_args.args[0].redirect_request(
                None, None, 302, "", {}, "https://untrusted.test/",
            ))
            opener.open.side_effect = URLError("temporarily unavailable")
            with self.assertRaises(OSError):
                codex_reset._read_json("https://codex-reset.com/api/forecast")

    def test_http_rate_limit_preserves_retry_after(self):
        headers = Message()
        headers["Retry-After"] = "1800"
        url = "https://codex-reset.com/api/timeline"
        with patch.object(codex_reset, "build_opener") as make_opener:
            make_opener.return_value.open.side_effect = HTTPError(url, 429, "limited", headers, None)
            with self.assertRaises(codex_reset.ResetFeedError) as error:
                codex_reset._read_json(url)
        self.assertEqual(error.exception.retry_after, 1800)
