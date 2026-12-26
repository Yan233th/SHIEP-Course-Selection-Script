"""Fictional equivalents of the portal's batch operator responses."""

ENROLLED = "virtualCost: 0, preElect: false, defaultElected: true, elected: true"
DECLINED = "preElect: false, defaultElected: false, elected: false"
DUPLICATE = "选课失败:你已经选过测试课程甲(1)"
CONFLICT = "选课失败:与以下课程冲突 :<dd>测试课程乙[0000002.01]</dd>"
PERCENT_LIMIT = "操作失败:目前人数已经达到本次选课的百分比上限"
NO_GROUP = "选课失败:匹配不到合适的授课对象组"
CLASS_ONLY = "选课失败:只开放给:班级:测试甲班 测试乙班的学生"


def batch_receipt(message, update, *, lesson_id=910001, operation=None, course="测试课程甲(1)[0000001.01]"):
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
            <td><div style="color:{color}">{course}{message}</br></div></td>
            <script type="text/javascript">
              if (window.electCourseTable) {{
                window.electCourseTable.lessons({{id: {lesson_id!r}}})
                    .update({{ {update} }});
                {counts}
              }}
            </script>
          </tr>
          <tr><td id="notice"></td></tr>
        </table>
    """
