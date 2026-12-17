"""Exercise the real wire encoding with only an in-memory account center."""

from email.parser import BytesParser
from email.policy import default
from io import BytesIO
import json
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from PIL import Image

from desktop_pet import connectors as c
from desktop_pet.bili_profile import BiliProfile, ProfileIssue


class BiliProfileTests(TestCase):
    def setUp(self):
        self.client = c.BiliClient("unused", mention_uid=123)
        self.cookies = {"SESSDATA": "session-marker", "DedeUserID": "456", "bili_jct": "csrf-marker"}
        self.enterContext(patch.object(self.client, "_cookies", return_value=self.cookies))
        opener = Mock()
        opener.open.side_effect = self.open
        self.enterContext(patch.object(c, "build_opener", return_value=opener))
        self.profile = BiliProfile(self.client)
        self.login = {"isLogin": True, "mid": 456, "face": "https://i0.hdslb.com/old.jpg"}
        self.user = {"mid": 456, "uname": "旧名字", "sign": "签名&+ 保留", "sex": "保密",
                     "birthday": "0000-00-00", "nick_free": False, "handle": "@keep"}
        self.rules = {"allow": True, "realname_or_tel": True, "uname_message": "本周可改1次",
                      "confirm_message": "7天后可再改", "bind_tel": "private-marker"}
        self.writes = []
        self.response = {"code": 0}
        self.sync = True
        stream = BytesIO()
        Image.new("RGB", (192, 192), "blue").save(stream, "PNG")
        self.png = stream.getvalue()

    def open(self, request, timeout):
        url = urlsplit(request.full_url)
        self.assertEqual((url.scheme, url.netloc), ("https", "api.bilibili.com"))
        self.assertIn("SESSDATA=session-marker", request.get_header("Cookie"))
        if request.get_method() == "GET":
            data = {"/x/web-interface/nav": self.login, "/x/member/web/account": self.user,
                    "/x/member/uname/update/message": self.rules}[url.path]
            payload = {"code": 0, "data": data}
        else:
            self.assertEqual(request.get_header("Origin"), "https://account.bilibili.com")
            self.writes.append(request)
            if isinstance(self.response, Exception):
                raise self.response
            if self.sync:
                if url.path == "/x/member/web/update":
                    self.user["uname"] = parse_qs(request.data.decode())["uname"][0]
                elif url.path == "/x/member/web/face/update":
                    self.login["face"] = "https://i0.hdslb.com/new.jpg"
                else:
                    self.fail(url.path)
            payload = self.response
        return BytesIO(json.dumps(payload).encode())

    def test_plan_rename_and_preserve_profile_fields(self):
        mid, text = self.profile.plan_name("小鱼")
        self.assertEqual(mid, 456)
        self.assertIn("本周可改1次", text)
        self.assertIn("7天后可再改", text)
        self.assertNotIn("private-marker", text)
        self.assertFalse(self.writes)
        self.user["sign"] = "更新后的签名&+ 保留"
        self.assertIn("已改成", self.profile.set_name("小鱼", mid))
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(parse_qs(self.writes[0].data.decode()), {
            "uname": ["小鱼"], "usersign": [self.user["sign"]], "sex": ["保密"],
            "birthday": ["0000-00-00"], "source": ["profile_web"], "csrf": ["csrf-marker"],
        })
        with self.assertRaises(ProfileIssue):
            self.profile.set_name("小鱼", mid)
        self.assertEqual(len(self.writes), 1)

    def test_expired_wrong_name_or_changed_terms_cannot_consume_quota(self):
        with patch("desktop_pet.bili_profile.time.monotonic", side_effect=[5, 306]):
            self.profile.plan_name("小鱼")
            with self.assertRaises(ProfileIssue):
                self.profile.set_name("小鱼", 456)
        self.profile.plan_name("小鱼")
        with self.assertRaises(ProfileIssue):
            self.profile.set_name("小龙", 456)
        self.profile.plan_name("小鱼")
        self.rules["confirm_message"] = "需要6枚硬币"
        with self.assertRaises(ProfileIssue):
            self.profile.set_name("小鱼", 456)
        self.assertFalse(self.writes)

    def test_recheck_account_and_protect_mention_recipient(self):
        self.profile.plan_name("小鱼")
        self.cookies["DedeUserID"] = "789"
        self.login["mid"] = self.user["mid"] = 789
        with self.assertRaises(ProfileIssue):
            self.profile.set_name("小鱼", 456)
        self.client.mention_uid = 789
        with self.assertRaises(ProfileIssue):
            self.profile.plan_name("小鱼")
        with self.assertRaises(ProfileIssue):
            self.profile.set_avatar(self.png)
        self.client.mention_uid = 123
        self.login["mid"] = 456
        with self.assertRaises(ProfileIssue):
            self.profile.set_avatar(self.png)
        self.assertFalse(self.writes)

    def test_block_same_name_private_inputs_missing_data_or_unverified_account(self):
        for name in ("旧名字", "手机号13800000000", "[已隐藏]", "邮箱@host.com"):
            with self.subTest(name=name), self.assertRaises(ProfileIssue):
                self.profile.plan_name(name)
        for rule in ({"allow": False}, {"realname_or_tel": False}, {"uname_message": "https://example.org"}):
            with patch.dict(self.rules, rule), self.assertRaises(ProfileIssue):
                self.profile.plan_name("小鱼")
        del self.user["sign"]
        with self.assertRaises(ProfileIssue):
            self.profile.plan_name("小鱼")
        self.assertFalse(self.writes)

    def test_suggestion_or_verification_is_not_success(self):
        for result in ({"code": 0, "data": {"code": 40014, "name_list": ["private-marker"]}},
                       {"code": 61002, "message": "private-marker"}):
            self.response = result
            self.sync = False
            self.profile.plan_name("小鱼")
            with self.assertRaises(ProfileIssue) as caught:
                self.profile.set_name("小鱼", 456)
            self.assertNotIn("private-marker", str(caught.exception))
        self.assertEqual(len(self.writes), 2)

    def test_uncertain_delivery_never_retries_and_leaks_no_secrets(self):
        self.response = TimeoutError("session-marker")
        self.profile.plan_name("小鱼")
        with self.assertRaisesRegex(ProfileIssue, "没有确认") as caught:
            self.profile.set_name("小鱼", 456)
        self.assertNotIn("marker", str(caught.exception))
        with self.assertRaises(ProfileIssue):
            self.profile.set_name("小鱼", 456)
        self.assertEqual(len(self.writes), 1)

    def test_submission_while_readback_is_stale(self):
        self.sync = False
        self.profile.plan_name("小鱼")
        self.assertIn("还没核实", self.profile.set_name("小鱼", 456))
        self.assertIn("还没看到", self.profile.set_avatar(self.png))
        self.assertEqual(len(self.writes), 2)

    def test_multipart_avatar_and_confirmed_readback(self):
        self.assertIn("头像地址也更新", self.profile.set_avatar(self.png))
        self.assertEqual(len(self.writes), 1)
        request = self.writes[0]
        self.assertEqual(parse_qs(urlsplit(request.full_url).query), {"csrf": ["csrf-marker"]})
        mime = b"Content-Type: " + request.get_header("Content-type").encode() + b"\r\n\r\n" + request.data
        form = BytesParser(policy=default).parsebytes(mime)
        parts = {part.get_param("name", header="content-disposition"): part for part in form.iter_parts()}
        self.assertEqual(parts["dopost"].get_content(), "save")
        self.assertEqual(parts["DisplayRank"].get_content(), "10000")
        self.assertEqual(parts["face"].get_content_type(), "image/png")
        self.assertEqual(parts["face"].get_content(), self.png)

    def test_cdn_url_variation_does_not_count_as_a_new_avatar(self):
        self.login["face"] = "https://i1.hdslb.com/new.jpg@90w?cache=1"
        self.assertIn("还没看到", self.profile.set_avatar(self.png))
        self.assertEqual(len(self.writes), 1)

    def test_bad_upload_and_unexpected_methods_never_send(self):
        for payload in (b"", b"some text", self.png + bytes(2 * 1024 * 1024)):
            with self.assertRaises(ProfileIssue):
                self.profile.set_avatar(payload)
        with self.assertRaises(ValueError):
            c._http(c._API, "/x/member/web/account", form={"uname": "bad"})
        with self.assertRaises(ValueError):
            c._http(c._API, "/x/member/web/face/update")
        with self.assertRaises(ValueError):
            c._http(c._API, "/x/member/web/update", form=self.png)
        self.assertFalse(self.writes)
