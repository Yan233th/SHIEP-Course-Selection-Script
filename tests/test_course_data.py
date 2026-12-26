import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from aiohttp_socks import ProxyError, ProxyTimeoutError

from shiep.course_data import (
    course_info,
    filter_courses,
    parse_course_json,
    parse_profiles,
    parse_term,
    profile_ids,
    seat_counts,
)
from shiep.eams import EamsError, Registrar, check_response, retry_after
from shiep.selection import Selection


DECLINED = "preElect: false, defaultElected: false, elected: false"
DUPLICATE = "选课失败:你已经选过测试课程甲(1)"
CONFLICT = "选课失败:与以下课程冲突 :<dd>测试课程乙[0000002.01]</dd>"
PERCENT_LIMIT = "操作失败:目前人数已经达到本次选课的百分比上限"


def batch_receipt(message, update, *, lesson_id=910001, operation=None):
    """Synthetic EAMS markup with fictional course data, independent of the simulator."""
    notice = ""
    if operation:
        notice = f"""
          <tr>
            <td><div style="color:red">{operation}</br></div></td>
            <script type="text/javascript">if (window.electCourseTable) {{}}</script>
          </tr>"""
    failed = message.startswith("选课失败")
    color = "red" if failed else "green"
    counts = "" if failed else 'jQuery("#elected-910002").html("2");'
    return f"""
        <table>
          {notice}
          <tr>
            <td><div style="color:{color}">测试课程甲(1)[0000001.01]{message}</br></div></td>
            <script type="text/javascript">
              if (window.electCourseTable) {{
                window.electCourseTable.lessons({{id: {lesson_id}}})
                    .update({{ {update} }});
                {counts}
              }}
            </script>
          </tr>
          <tr><td id="notice"></td></tr>
        </table>
    """


class CourseDataTests(unittest.TestCase):
    def test_detect_term_without_following_the_script(self):
        def page(query):
            return f'<script src="/counts?{query}" id="qr_script"></script>'

        self.assertEqual(
            parse_term(page("semesterId=38%36&amp;other=x&amp;projectId=2")),
            {"projectId": "2", "semesterId": "386"},
        )
        for html in ("<p>Open</p>", page("semesterId=1"), page("projectId=1&semesterId=bad%20id"),
                     page("projectId=1&semesterId=2&semesterId=3")):
            self.assertIsNone(parse_term(html))

    def test_table_names_follow_their_links(self):
        index = """
            <h2>Unavailable</h2>
            <a href="/other?id=17">Other</a>
            <h2>Arts &amp; <em>Science</em></h2>
            <a href="table?x=1&amp;electionProfile.id=01">Enter</a>
            <a href="?electionProfile.id=01">Again</a>
            <a href="?electionProfile.id=bad%20id">Bad link</a>
            <h2>Arts &amp; Science</h2><a href="?electionProfile.id=2">Enter</a>
        """
        self.assertEqual(parse_profiles(index), [
            {"profileId": "01", "name": "Arts & Science"},
            {"profileId": "2", "name": "Arts & Science"},
        ])
        self.assertEqual(parse_profiles("<p>No open tables</p>"), [])

    def test_legacy_js_and_nested_punctuation(self):
        rows = parse_course_json(
            r"""var a = []; var lessonJSONs = [{id:123,name:'O\'Hare, "A:B"',teachers:'甲',credits:'2',
                schedules:[{day:2}]}]; doNotEvaluate([])""",
            list,
        )
        data = parse_course_json("var count = {123:{sc:'02',lc:5}};", dict)
        row = course_info(rows[0])
        self.assertEqual(row["name"], 'O\'Hare, "A:B"')
        self.assertEqual(row["id"], "123")
        self.assertEqual(seat_counts(data)[row["id"]], {"enrolled": 2, "limit": 5})
        self.assertEqual(filter_courses([row], "teacher=甲"), [row])
        self.assertEqual(filter_courses([row], "HARE"), [row])

    def test_unknown_enrollment(self):
        for value in (None, -1, False, "N/A", "3.4"):
            data = {"1": {"sc": value, "lc": "0", "extra": "ignored"}}
            self.assertEqual(seat_counts(data), {"1": {"enrolled": None, "limit": 0}})
        self.assertEqual(seat_counts({"1": {}}), {"1": {"enrolled": None, "limit": None}})

    def test_profiles(self):
        self.assertEqual(profile_ids({}), [])
        tables = [{"profileId": pid} for pid in (8, 2, "8")]
        self.assertEqual(profile_ids({"tables": tables}), ["8", "2"])
        self.assertEqual(filter_courses(tables, "profileId=2"), [tables[1]])

    def test_login_and_throttle_are_distinct(self):
        for status, text, code in [
            (302, "", "expired"),
            (200, '<input type="password">', "expired"),
            (200, "<div>您的会话已经被过期，请再次登录</div>", "expired"),
            (200, "会话已过期", "expired"),
            (429, "", "limited"),
            (200, "过快点击", "limited"),
            (503, "", "unavailable"),
            (400, "Bad request", "error"),
            (408, "", "unavailable"),
            (500, "", "unavailable"),
            (502, "", "unavailable"),
            (504, "", "unavailable"),
        ]:
            with self.assertRaises(EamsError) as caught:
                check_response(status, text, 2, submitting=True)
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(retry_after("12"), 12)
        self.assertEqual(retry_after("invalid"), 0)


class PortalTests(unittest.IsolatedAsyncioTestCase):
    async def test_enrollment_receipt_identifies_the_submitted_lesson(self):
        enrolled = "virtualCost: 0, preElect: false, defaultElected: true, elected: true"
        withdrawn = "virtualCost: null, preElect: false, defaultElected: false, elected: false"
        receipt = batch_receipt("选课成功", enrolled)
        dropped = batch_receipt("退课成功", withdrawn)

        registrar = Registrar({"EAMS_ORIGIN": "https://registrar.invalid"}, {})
        registrar.session = MagicMock()
        response = registrar.session.request.return_value.__aenter__.return_value
        response.status = 200
        response.headers = {"Content-Type": "text/html; charset=utf-8"}
        response.text.return_value = receipt
        self.assertEqual(await registrar.select("8", "910001"), ("selected", "Enrolled"))
        request = registrar.session.request.call_args
        self.assertEqual(request.args, ("POST", registrar.base + "!batchOperator.action"))
        self.assertEqual(request.kwargs["params"], {"profileId": "8"})
        self.assertEqual(request.kwargs["data"], {"optype": "true", "operator0": "910001:true:0"})

        response.text.return_value = f"<!--{dropped}-->{receipt}"
        self.assertEqual((await registrar.select("8", "910001"))[0], "selected")
        response.text.return_value = batch_receipt("选课成功，请查看课表", enrolled)
        self.assertEqual((await registrar.select("8", "910001"))[0], "selected")
        for page in (
            dropped,
            batch_receipt("选课成功", enrolled, lesson_id=910002),
            batch_receipt("选课成功，请查看课表", withdrawn),
            batch_receipt("选课失败:名额已满，请稍后再试", enrolled),
            batch_receipt("选课成功", "virtualCost: 0, preElect: false, defaultElected: true, elected: false"),
            batch_receipt("退课成功", enrolled),
            batch_receipt("未选课成功", enrolled),
            batch_receipt("选课成功，学分已达上限", enrolled),
        ):
            with self.subTest(page=page):
                response.text.return_value = page
                with self.assertRaises(EamsError) as caught:
                    await registrar.select("8", "910001")
                self.assertEqual(caught.exception.code, "unknown")

    async def test_inconsistent_duplicate_receipts_are_unconfirmed(self):
        registrar = Registrar({}, {})
        registrar.request = AsyncMock()
        for page in (
            batch_receipt("选课失败:你已经选过测试课程甲(1)续篇", DECLINED),
            batch_receipt(DUPLICATE, DECLINED, lesson_id=910002),
            batch_receipt(DUPLICATE, "defaultElected: true, elected: true"),
            batch_receipt("选课失败:你已经选过测试课程乙", DECLINED),
            batch_receipt("选课失败:你已经选过该课程", DECLINED),
            f"测试课程甲(1)[0000001.01]{DUPLICATE}",
        ):
            with self.subTest(page=page):
                registrar.request.return_value = page, 0
                with self.assertRaises(EamsError) as caught:
                    await registrar.select("8", "910001")
                self.assertEqual(caught.exception.code, "unknown")

    async def test_duplicate_submission_stops_after_one_attempt_in_either_section(self):
        user = {
            "cookies": {"JSESSIONID": "example", "SERVERNAME": "example"},
            "tables": [{"profileId": "8", "course_ids": ["910001"]}],
        }
        # The same failure update sets elected:false even when the requested section is held.
        for held, message in (
            ("910001", DUPLICATE),
            ("910002", DUPLICATE),
            ("910002", DUPLICATE + "了，请勿重复选课"),
            ("910002", "选课失败:您已选过了《测试课程甲(1)》"),
        ):
            page = f'<script>var electedIds = {{}}; electedIds["l{held}"] = true;</script>'
            replies = {
                ".action": "<p>Entry</p>",
                "!defaultPage.action": page,
                "!batchOperator.action": batch_receipt(message, DECLINED),
            }
            with self.subTest(held=held, message=message), patch.object(Registrar, "request") as request:
                request.side_effect = lambda suffix, **kwargs: (replies[suffix], 0)
                job = Selection({"MAX_ATTEMPTS": 2}, [user])
                await job.run(lambda item: None)
                course, = job.courses
                self.assertEqual(course.attempts, 1)
                self.assertNotEqual(course.status, "selected")
                if held != course.course_id:
                    self.assertEqual(course.status, "rejected")

    async def test_conflict_and_combined_refusals_do_not_confirm_enrollment(self):
        registrar = Registrar({}, {})
        registrar.request = AsyncMock()
        for operation, message in (
            (None, CONFLICT),
            (PERCENT_LIMIT, CONFLICT),
            (PERCENT_LIMIT, "选课失败:匹配不到合适的授课对象组"),
            (PERCENT_LIMIT, "选课失败:只开放给:班级:测试甲班 测试乙班的学生"),
        ):
            with self.subTest(operation=operation, message=message):
                registrar.request.return_value = batch_receipt(message, DECLINED, operation=operation), 0
                with self.assertRaises(EamsError) as caught:
                    await registrar.select("8", "910001")
                if not operation:
                    self.assertEqual(caught.exception.code, "conflict")

    async def test_proxy_destination_failures_retry_but_access_denials_stop(self):
        registrar = Registrar({}, {})
        registrar.session = Mock()
        for reply, code in (
            (0x03, "network"), (0x04, "network"), (0x05, "network"), (0x06, "network"),
            (502, "network"), (503, "network"), (504, "network"),
            (0x02, "proxy"), (407, "proxy"), (None, "proxy"),
        ):
            with self.subTest(reply=reply):
                registrar.session.request.side_effect = ProxyError("proxy reply", error_code=reply)
                with self.assertRaises(EamsError) as caught:
                    await registrar.select("8", "10")
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(caught.exception.transient, code == "network")

    async def test_incomplete_proxy_handshake_is_retryable_at_entry(self):
        registrar = Registrar({}, {})
        registrar.session = Mock()
        registrar.session.request.side_effect = asyncio.IncompleteReadError(b"", 4)
        with self.assertRaises(EamsError) as caught:
            await registrar.enter()
        self.assertEqual(caught.exception.code, "proxy")
        self.assertTrue(caught.exception.transient)

    async def test_submission_network_errors_are_retryable_and_use_the_short_deadline(self):
        registrar = Registrar({}, {})
        for error in (TimeoutError, ProxyTimeoutError, ConnectionResetError, asyncio.IncompleteReadError(b"", 4)):
            registrar.session = Mock()
            registrar.session.request.side_effect = error
            with self.subTest(error=error):
                with self.assertRaises(EamsError) as caught:
                    await registrar.select("8", "10")
                self.assertEqual(caught.exception.code, "network")
                self.assertTrue(caught.exception.transient)
                self.assertEqual(registrar.session.request.call_args.kwargs["timeout"].total, 1.5)

    async def test_blank_pages_are_not_valid_sessions(self):
        registrar = Registrar({}, {})
        registrar.request = AsyncMock(return_value=("  ", 0))
        with self.assertRaises(EamsError):
            await registrar.enter()
        with self.assertRaises(EamsError):
            await registrar.activate("123")
