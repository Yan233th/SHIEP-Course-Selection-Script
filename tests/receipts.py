"""Recreate the portal's batch responses with fictional titles, IDs and groups."""

from textwrap import indent

ENROLLED = "virtualCost : 0, preElect : false, defaultElected : true, elected : true"
WITHDRAWN = "virtualCost : null, preElect : false, defaultElected : false, elected : false"
DECLINED = "preElect : false, defaultElected : false, elected : false"
DUPLICATE = "选课失败:你已经选过测试课程甲(1)"
CONFLICT = "选课失败:与以下课程冲突 :<dd>测试课程乙[0000002.01]</dd>"
PERCENT_LIMIT = "操作失败:目前人数已经达到本次选课的百分比上限"
NO_GROUP = "选课失败:匹配不到合适的授课对象组"
CLASS_ONLY = "选课失败:只开放给:班级:测试甲01 测试甲02的学生"


def _row(message, color, script=""):
    # EAMS uses a closing br tag and puts the script outside the table cell.
    return (
        '\t<tr style="padding-left:20%">\n'
        '\t\t<td style="text-align:center;">\n'
        f'\t\t\t<div style="width:85%;color:{color};text-align:left;margin:auto;">\n'
        f'\t\t\t\t{message}</br>\n'
        '\t\t\t</div>\n'
        '\t\t</td>\n'
        '\t\t\t<script type="text/javascript">\n'
        '\t\t\tif(window.electCourseTable){\n'
        f'{script}'
        '\t\t\t}\n'
        '\t\t\t</script>\n'
        '\t</tr>\n'
    )


def _counters(groups):
    # Both enrollment and withdrawal update three plan counters and four per group.
    fields = ("termCreditsCons", "totalCreditsCons", "termCourseCountCons", "totalCourseCountCons")
    plan = [f'jQuery("#plan-{field}-elected").html("0");\n' for field in fields[:3]]
    by_group = [
        f'\tjQuery("#{group}-{field}-elected").html("0");\n'
        for group in range(93001, 93001 + groups)
        for field in fields
    ]
    return indent("".join(plan + by_group), "\t" * 7)


def batch_receipt(message, update, *, lesson_id=910001, operation=None, course="测试课程甲(1)[0000001.01]", groups=19):
    """The two browser captures have 17 and 19 counter groups respectively."""
    failed = message.startswith("选课失败")
    fields = update.replace(", ", ",\n\t\t")
    script = (
        f"window.electCourseTable.lessons({{id:{lesson_id!r}}})\n"
        "\t.update({\n"
        f"\t\t{fields}\n"
        "\t});\n"
    )
    script = indent(script, "\t" * (6 if failed else 5))
    if not failed:
        script += _counters(groups)
    notice = _row(operation, "red") if operation else ""
    lesson = _row(course + message, "red" if failed else "green", script)
    return (
        '\n<table  width="100%" align="center">\n'
        f'{notice}{lesson}'
        '\t<tr align="center">\n'
        '\t\t<td id="timeElapsed"></td>\n'
        '\t</tr>\n'
        '</table>\n'
    )
