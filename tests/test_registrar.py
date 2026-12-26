"""Replay representative registrar exchanges over loopback, using only invented data."""

import unittest

from aiohttp import web
from aiohttp.test_utils import TestServer

from shiep.course_data import course_info, parse_term
from shiep.eams import EamsError, Registrar
from tests.receipts import CLASS_ONLY, CONFLICT, DECLINED, DUPLICATE, ENROLLED, NO_GROUP, PERCENT_LIMIT, batch_receipt


BASE = "/eams/stdElectCourse"
COOKIES = {"JSESSIONID": "test-session", "SERVERNAME": "test-node"}
FULL = {910004, 910005, 910028}
INDEX = "".join(
    f'<div id="electIndexNotice{i}" class="ajax_container">'
    f'<h2>2098-2099学年2学期 测试轮次{i}</h2>'
    '选课开放时间: 2099-01-10 09:00 - 2099-01-10 11:00<br>'
    '退课开放时间: 2099-01-10 09:00 - 2099-01-10 11:00<br>'
    f'<a href="{BASE}!defaultPage.action?electionProfile.id={9801 + i}" target="_blank">进入选课>>>></a></div>'
    for i in range(4)
)


def table_page(held):
    """Only electedIds establishes enrollment, even when other maps contain the same IDs."""
    eligible = "".join(f'electableIds["l{n}"] = "self";\n' for n in range(910001, 910028))
    elected = "".join(f'electedIds["l{n}"] = true;\n' for n in held)
    return f"""
<script>global.qrScriptSrc = "{BASE}!queryStdCount.action?projectId=1&semesterId=386";</script>
<script id="qr_script" type="text/javascript" src="{BASE}!queryStdCount.action?projectId=1&semesterId=386"></script>
<script type="text/javascript" src="{BASE}!data.action?profileId=9801"></script>
<script type="text/javascript">
    jQuery(function(){{
        jQuery("#electFloatBar").trigger("initStdElectCourseDefaultPage",new function(){{
            var electableIds = {{}};
            var preElectIds = {{}};
            var electedIds = {{}};
            var hasOrderTextbookLessonIds = {{}};
            var unWithdrawableLessonIds = {{}};
            var hisCourses = {{}};
            hisCourses["c92001"]=true;
            hisCourses["c92002"]=false;
            var courseSubstitutions=[];
            courseSubstitutions[0] = {{origins:{{}},substitutes:{{}}}};
            courseSubstitutions[0].origins["c92001"]=1;
            courseSubstitutions[0].substitutes["c92002"]=1;
            {eligible}
            {elected}
            return ["/eams", "9801", electableIds, electedIds, preElectIds,
                    hasOrderTextbookLessonIds, unWithdrawableLessonIds,
                    {{1:"星期一",2:"星期二",3:"星期三",4:"星期四",5:"星期五",6:"星期六",7:"星期日"}},
                    {{conflictTimeCount:0,checkType:true,isContinuous:true}}, false,
                    hisCourses, courseSubstitutions, false, {{checkMax:true,checkMin:false}}, false, false];
        }});
        jQuery("#electFloatBar").unbind("initStdElectCourseDefaultPage");
    }})
</script>"""


def lesson(lesson_id, number, name, days):
    meetings = ",".join(
        f"{{weekDay:{day},weekState:'01111111111111111000000000000000000000000000000000000',"
        "startUnit:1,endUnit:2,weekStateDigest:'1-16',rooms:'测试楼101'}"
        for day in days
    )
    code = number.split(".")[0]
    return (
        f"{{id:{lesson_id},no:'{number}',name:'{name}',code:'{code}',credits:2.0,"
        f"courseId:{92000 + int(code)},stdCount:{30 if lesson_id in FULL else 18},limitCount:30.0,startWeek:1,endWeek:16,"
        "courseTypeId:9001,courseTypeName:'测试选修课',courseTypeCode:'901',"
        "lessonTypeId:9,lessonTypeName:'测试',lessonTypeCode:'09',"
        f"scheduled:{'true' if days else 'false'},hasTextBook:false,period:32,weekHour:2,"
        "withdrawable:true,textbooks:'null',teachers:'测试教师甲,测试教师乙',"
        "campusCode:'9001',campusName:'测试校区',remark:'',"
        f"arrangeInfo:[{meetings}]}}"
    )


LESSONS = "var lessonJSONs = [" + ",".join([
    lesson(910001, "0000001.01", "测试课程甲(1)", [1]),
    lesson(910002, "0000001.02", "测试课程甲(1)", []),
    lesson(910003, "0000002.01", "测试课程乙", [2, 4]),
    lesson(910004, "0000004.01", "测试课程丁", [2, 3]),
    lesson(910005, "0000005.01", "测试课程戊", [3, 5]),
]) + "];"

# The seat endpoint returns the whole term, including lessons missing from this catalog.
COUNTS = "/*sc 当前人数, lc 人数上限*/\nwindow.lessonId2Counts={" + ",".join(
    f"'{n}':{{sc:{30 if n in FULL else 19},lc:30}}" for n in range(910001, 910001 + 2776)
) + "}"


class RegistrarReplayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.requests = []
        self.headers = []
        self.replies = []

        async def reply(request):
            self.requests.append((request.method, request.raw_path, await request.text()))
            self.headers.append((dict(request.cookies), request.headers.get("Origin"), request.headers.get("Referer"),
                                 request.headers.get("X-Requested-With"), request.headers.get("Content-Type")))
            script = request.path.endswith(("!data.action", "!queryStdCount.action"))
            mime = "text/javascript" if script else "text/html"
            return web.Response(body=self.replies.pop(0).encode(), headers={"Content-Type": f"{mime};charset=UTF-8"})

        app = web.Application()
        app.router.add_route("*", "/{path:.*}", reply)
        server = await self.enterAsyncContext(TestServer(app))
        self.origin = str(server.make_url("/")).rstrip("/")

    async def open_table(self, client, held):
        self.replies.extend([INDEX, INDEX, table_page(held), LESSONS])
        await client.enter()
        self.assertEqual(await client.tables(), [
            {"profileId": str(9801 + i), "name": f"2098-2099学年2学期 测试轮次{i}"} for i in range(4)
        ])
        term = parse_term(await client.activate("9801"))
        self.assertEqual(term, {"projectId": "1", "semesterId": "386"})
        rows = await client.lessons("9801")
        self.assertEqual([r["id"] for r in rows], [910001, 910002, 910003, 910004, 910005])
        self.assertEqual([len(r["arrangeInfo"]) for r in rows], [1, 0, 2, 2, 2])
        self.assertEqual(course_info(rows[0]), {
            "id": "910001", "no": "0000001.01", "name": "测试课程甲(1)", "credits": 2.0,
            "type": "测试选修课", "teacher": "测试教师甲,测试教师乙",
        })
        return term

    async def test_enrollment_across_table_snapshots(self):
        config = {"EAMS_ORIGIN": self.origin}
        user = {"cookies": COOKIES}
        held = [910002, *range(910010, 910018)]
        async with Registrar(config, user) as client:
            await self.open_table(client, held)
            self.replies.extend([
                batch_receipt("选课成功", ENROLLED, lesson_id=910003, course="测试课程乙[0000002.01]"),
                batch_receipt(DUPLICATE, DECLINED),
            ])
            self.assertEqual(await client.select("9801", "910003"), ("selected", "Enrolled"))
            with self.assertRaises(EamsError) as other:
                await client.select("9801", "910001")
            self.assertEqual(other.exception.code, "rejected")
            self.assertEqual(str(other.exception), "Already enrolled in a different section")

        # A new session must recognize the held lesson from the table alone.
        async with Registrar(config, user) as client:
            term = await self.open_table(client, [*held, 910003])
            self.replies.extend([
                batch_receipt("选课失败:你已经选过测试课程乙", DECLINED, lesson_id=910003, course="测试课程乙[0000002.01]"),
                batch_receipt(CONFLICT, DECLINED, lesson_id=910004, course="测试课程丁[0000004.01]", operation=PERCENT_LIMIT),
                COUNTS,
                batch_receipt(NO_GROUP, DECLINED, lesson_id=910005, course="测试课程戊[0000005.01]", operation=PERCENT_LIMIT),
                batch_receipt(CLASS_ONLY, DECLINED, lesson_id=910028, course="测试课程丙[0000003.01]", operation=PERCENT_LIMIT),
            ])
            self.assertEqual(await client.select("9801", "910003"), ("already", "Already enrolled"))
            with self.assertRaises(EamsError) as conflict:
                await client.select("9801", "910004")
            self.assertEqual(conflict.exception.code, "conflict")

            counts = await client.enrollments(term["projectId"], term["semesterId"])
            self.assertEqual(len(counts), 2776)
            self.assertEqual(counts["910003"], {"enrolled": 19, "limit": 30})
            for lesson_id in ("910005", "910028"):
                with self.subTest(lesson_id=lesson_id):
                    self.assertEqual(counts[lesson_id], {"enrolled": 30, "limit": 30})
                    with self.assertRaises(EamsError) as restricted:
                        await client.select("9801", lesson_id)
                    self.assertEqual(restricted.exception.code, "rejected")
                    self.assertEqual(str(restricted.exception), "Enrollment declined. Check the course requirements")

        opening = [
            ("GET", BASE + ".action", ""),
            ("GET", BASE + "!innerIndex.action?projectId=1", ""),
            ("GET", BASE + "!defaultPage.action?electionProfile.id=9801", ""),
            ("GET", BASE + "!data.action?profileId=9801", ""),
        ]
        submit = BASE + "!batchOperator.action?profileId=9801"
        self.assertEqual(self.requests, [
            *opening,
            ("POST", submit, "optype=true&operator0=910003%3Atrue%3A0"),
            ("POST", submit, "optype=true&operator0=910001%3Atrue%3A0"),
            *opening,
            ("POST", submit, "optype=true&operator0=910003%3Atrue%3A0"),
            ("POST", submit, "optype=true&operator0=910004%3Atrue%3A0"),
            ("GET", BASE + "!queryStdCount.action?projectId=1&semesterId=386", ""),
            ("POST", submit, "optype=true&operator0=910005%3Atrue%3A0"),
            ("POST", submit, "optype=true&operator0=910028%3Atrue%3A0"),
        ])
        self.assertEqual(self.replies, [])
        for headers in self.headers:
            self.assertEqual(headers, (
                COOKIES, self.origin, self.origin + BASE + "!defaultPage.action",
                "XMLHttpRequest", "application/x-www-form-urlencoded; charset=UTF-8",
            ))
