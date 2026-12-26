# Sessions and scheduling

## Registrar requests

The CLI and the web server call the same code in [eams.py](shiep/eams.py). Each account has its own `aiohttp.ClientSession`. Redirects are disabled so that login redirects can be reported explicitly.

- Validation opens `stdElectCourse.action`.
- **Fetch** opens the entry and reads the account's `!innerIndex.action` page for project `1`. Only table IDs and names are extracted. Discovery is independent of Inquiry and does not follow links or load lesson lists.
- A catalog query opens the entry and activates each requested table with `!defaultPage.action` before reading `!data.action`.
- When available, the query reads `projectId` and `semesterId` from the `qr_script` URL in that same page. It never fetches the script. Different terms across tables suppress the suggestion. Only the saved Inquiry settings control seat requests.
- Catalog loads and direct seat checks each use the inquiry account for one `!queryStdCount.action` request across the whole project and semester. When the catalog belongs to that account, the client reuses its session. Each lookup replaces seat counts for all tables and plans in the tab. Missing counts become unknown. A failed lookup clears the counts and leaves the catalogs available.
- Selection opens the entry, then activates each nonempty table in configuration order before submitting any courses. With multiple tables, it waits 200 ms after each activation, including the last. Each `!batchOperator.action` POST submits one lesson with a 1.5 s timeout. Selection does not fetch a catalog or seat counts.
- A [test run](shiep/rehearsal.py) uses each selected account to open the entry and read each planned table and its lesson list once. It checks every choice against that table, including fallbacks. An inaccessible table or a missing ID is reported immediately. After the account session closes, the [scheduler](shiep/selection.py) calls `simulate` for each attempt. This lets retries and fallbacks follow the same rules as live enrollment without contacting the registrar again. No enrollment or seat-count requests are sent. The check cannot establish eligibility or whether the registrar would accept a submission.
- [course_data.py](shiep/course_data.py) reads JSON and common JavaScript object literals without executing remote code. Numeric strings are accepted for enrollment counts. Missing or malformed counts are reported as unknown.

## Order and retry behavior

Opening the entry and each table prepares the server-side session even before enrollment opens. Notices on those pages do not delay activation. Only a submission can put the scheduler into a wait for opening, for example when the registrar returns HTTP 200 with an HTML receipt reading `操作失败:当前选课不开放`. Run the [local simulator](README.md#local-simulator) with `--opens-in 90` to exercise this transition.

EAMS displays a confirmation such as `信号与系统[EE321.01]选课成功`. The brackets contain the course number. When the response also updates the enrollment table, the client checks that the update names the submitted lesson ID and sets `elected` to `true`. It never executes the script. A withdrawal, a different lesson ID or a conflicting update cannot confirm enrollment.

For `信号与系统[EE321.02]选课失败:你已经选过信号与系统`, EAMS sets `elected` to `false` for the failed attempt even when the student already holds that section. The client checks the requested lesson ID against the account's `electedIds` from that table's activation page. A match completes the group as already enrolled. If the table lists other enrollments and omits this lesson, the duplicate refers to a different section and the next choice can proceed.

The client reads each result row separately and excludes course titles and the list of conflicting courses. A confirmation can include instructions such as `请查看课表`. A queued request such as `操作成功，正在排队` leaves the group unconfirmed. Wishes and conditional instructions alone cannot confirm enrollment.

A failed check takes priority over the rule it mentions, so `检查课程冲突时发生错误` retries the request. A passed check such as `冲突检查通过` says nothing about enrollment. If the same response reports `名额已满`, the class is full.

A batch percentage cap on its own means the class is full. A lesson's own failure takes precedence over that notice regardless of row order. Conflicts, eligibility restrictions and credit limits take priority over seat limits even if the seat limit appears first. In `2学分，选课人数已达上限` the class is full, while `名额已满，学分达到上限` rules out the choice.

Questions, negated conflicts and mixed success and failure messages leave the group unconfirmed. The absence of an error never proves enrollment. A 503 error page served with HTTP 200 counts as a request error and respects `Retry-After`.

[selection.py](shiep/selection.py) runs accounts concurrently. Each account submits one course at a time with a 200 ms gap after each response. Tables interleave in plan order. Two tables with two entries each start as A1, B1, A2, B2.

A fallback group occupies one queue position. Only its current choice can be submitted. Standard mode counts full replies and request errors separately for each choice. Each limit is `MAX_ATTEMPTS` (default 10, including the first attempt). For example, a timeout followed by nine full replies leaves one more chance for a seat. **Keep trying** (`--endless`) removes both limits.

| Result | Action |
| --- | --- |
| Submission reports enrollment is closed | Retry the same lesson in place until enrollment opens or the run stops. No penalty or attempt limit applies |
| Enrolled or already enrolled | Finish the group |
| Conflict, credit limit or eligibility restriction | Immediately move to the next choice, or finish if none remains |
| Full | Defer the choice. At the limit, move to the next choice or finish |
| Timeout, connection loss, HTTP 408, 5xx or other request error | Defer the choice. At the limit, finish the group without submitting a fallback |
| Rate limit | Count a request error and pause the account. Consecutive limits extend the pause from 1 to 2, 4, 8, 16 and then 32 seconds |
| Expired login, invalid credentials, TLS or proxy configuration error | Stop the account and report its pending courses |
| Mixed or unrecognized result | Leave the group unconfirmed. Check the university portal |

On each deferral, multiply the choice's penalty by 1.2, starting at 1. The integer part is the number of remaining courses to let through, capped at the queue length. The first three deferrals each let one course through. The fourth lets two through. Switching choices resets the penalty and both counters.

Entry and activation retry temporary connection, server and rate-limit errors in place with a separate limit for each page. An entry failure stops that account. A failed table can be skipped while other activated tables proceed. A server-specified `Retry-After` delays the whole account, even when the current choice has exhausted its attempts.

SOCKS5 replies reporting an unreachable network or host, a refused connection or an expired TTL count as network errors. HTTP `CONNECT` replies 502, 503 and 504 follow the same retry rules. Proxy authentication and policy denials stop the account even with **Keep trying**.

A connection loss or a server error can hide a successful enrollment. This invalidates the table's saved list of enrolled lessons. If a subsequent submission reports a duplicate by course title, the client reads that table again once before deciding whether to advance. The extra read never counts as an enrollment attempt. If the list is missing, unreadable or empty, the group stays unconfirmed. Check the portal after an interrupted or uncertain run.

## Web lifecycle

The browser saves any pending plan changes before starting either kind of run. It sends the resulting configuration revision, selected account labels and run options to `/api/rehearsals` or `/api/runs`. Both endpoints read the plan from `config.toml` and reject inline edits, stale revisions and duplicate starts. Only `/api/runs` starts a live selection. One job runs at a time. Stop targets a specific run ID. It interrupts waits and allows in-flight submissions to return.

The browser subscribes to server-sent events. A new connection receives a snapshot, then changes to individual courses. The service retains the last run, up to 160 log lines and the latest 24 receipts per course, with the total attempt count. Slow connections receive a fresh snapshot when the pending event queue fills. Closing a browser tab does not cancel a job.

The [local simulator](simulator/server.py) can launch the unmodified application with a temporary TOML file. Its entry and index list the same tables. Invalid sessions redirect to a local login page. The lesson and seat endpoints return JavaScript assignments using the registrar's literal syntax. The sample data includes a numeric lesson ID, counts for a class outside the visible tables, and an unavailable count. All courses and credentials are fictional.
