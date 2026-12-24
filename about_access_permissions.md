# Sessions and scheduling

## Registrar requests

The CLI and the web server call the same code in [eams.py](shiep/eams.py). Each account has its own `aiohttp.ClientSession`. Redirects are disabled so that login redirects can be reported explicitly.

- Validation opens `stdElectCourse.action`.
- **Fetch** opens the entry and reads the account's `!innerIndex.action` page for project `1`. Only table IDs and names are extracted. Discovery is independent of Inquiry and does not follow links or load lesson lists.
- A catalog query opens the entry and activates each requested table with `!defaultPage.action` before reading `!data.action`.
- When available, the query reads `projectId` and `semesterId` from the `qr_script` URL in that same page. It never fetches the script. Different terms across tables suppress the suggestion. Only the saved Inquiry settings control seat requests.
- Catalog loads and direct seat checks each use the inquiry account for one `!queryStdCount.action` request across the whole project and semester. When the catalog belongs to that account, the client reuses its session. Each lookup replaces seat counts for all tables and plans in the tab. Missing counts become unknown. A failed lookup clears the counts and leaves the catalogs available.
- Selection opens the entry, activates a table on first use, and submits one lesson per `!batchOperator.action` request. The scheduler can work from saved IDs without downloading a catalog.
- [course_data.py](shiep/course_data.py) reads JSON and common JavaScript object literals without executing remote code. Numeric strings are accepted for enrollment counts. Missing or malformed counts are reported as unknown.

## Order and retry behavior

[selection.py](shiep/selection.py) runs accounts concurrently. Within an account it interleaves tables in configuration order, taking the first course from each table, then the second and so on. Submissions are sequential with a 200 ms gap after a response. A delayed course yields to other eligible courses.

| Result | Behavior |
| --- | --- |
| Confirmed or already selected | Finish that course |
| Full | Finish in standard mode. In continuous mode wait 2, 4, 8, 16 and then 30 seconds between attempts |
| Table closed | Finish that table in standard mode. In continuous mode wait five seconds before reactivation. Other open tables can proceed |
| Entry closed | Apply the opening policy to the account |
| HTTP 503 on submission | Defer that course with increasing delays. Standard mode allows three attempts |
| Rate limit | Pause the account with increasing delays and respect `Retry-After`. Standard mode stops after three consecutive responses |
| Expired login, including a session expiry page returned with HTTP 200 | Stop the account and report its pending courses. Update its cookies before retrying |
| Conflict or explicit enrollment restriction | Finish that course |
| Request error | Stop the affected request. A generic error does not establish that the course is unavailable |
| Timeout after submission, mixed success and refusal, or unclear receipt | Mark the result for manual confirmation. Never retry it or submit another choice automatically |

A fallback group occupies one queue position. Only its current choice can be submitted. A full course in standard mode, a conflict or a confirmed restriction advances that position to the next choice. Continuous mode waits on a full choice. A successful or already enrolled choice finishes the group. Request errors and uncertain results never advance it.

The client matches the entire reply against known confirmations and refusal messages. A notice about checking for conflicts or meeting requirements cannot trigger a fallback. Unrecognized results require a check in the university portal.

Before sending a selection, the scheduler records the lesson as unconfirmed in [local enrollment records](README.md#running-a-plan-again). A confirmation updates the record. A definite failure restores the prior value. An interruption or ambiguous reply leaves the record unconfirmed. A failed write before submission prevents the request. The file contains the server, account label, table ID, lesson ID and outcome. It never stores cookies.

On later runs, a recorded enrollment satisfies any group that includes that lesson. An unresolved submission also prevents trying the other choices. Skipped groups generate no requests or attempt dots. Renewing cookies preserves these records. A web account rename copies the current server's records to the new label and keeps the original records in case the configuration save fails.

For a retryable course, a floating-point penalty starts at 1 and is multiplied by 1.2 on each deferral. The integer part determines the insertion index in the remaining queue, capped at the queue length. A closed table does not increase the penalty. The scheduler waits until a course is eligible or a stop is requested.

## Web lifecycle

The browser sends a configuration revision, selected account labels and the chosen mode. The server reads a fresh plan and rejects stale revisions or duplicate starts. One job runs at a time. Stop targets a specific run ID. It interrupts cooldowns and allows in-flight submissions to return.

The browser subscribes to server-sent events. A new connection receives a snapshot, then changes to individual courses. The service retains the last run, up to 160 log lines and the latest 24 receipts per course, with the total attempt count. Slow connections receive a fresh snapshot when the pending event queue fills. Closing a browser tab does not cancel a job.

The simulator can launch the unmodified application with a temporary TOML file and a local HTTP service from [simulator/server.py](simulator/server.py). Its sample responses cover success, duplicate selection, missing counts, full courses and a transient failure. Live behavior still depends on the campus network, login state and the university's current responses.
