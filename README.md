# SHIEP course selection

Use the browser or CLI to look up courses, check enrollment, validate login cookies and submit selections for one or more accounts. Both interfaces use the same Python client, scheduler and `config.toml`. The web interface has no frontend build step.

## Start locally

Install Python 3.12+ and `uv`, then run from the project root.

```sh
uv run --frozen main.py --web
```

Open [127.0.0.1:8765](http://127.0.0.1:8765/). The default registrar is `https://jw.shiep.edu.cn`. The machine running Python needs campus network or VPN access. Opening the UI reads local configuration. The header shows the host only for a custom registrar. Check the destination in the confirmation dialog before submitting a run.

The server binds to `127.0.0.1`. For an SSH session, forward the port from your own computer, for example with `ssh -N -L 8765:127.0.0.1:8765 user@server`. The UI has no separate login. Use a trusted machine where other local users cannot access the port. Anyone who can reach the service can use the configured accounts. Keep it off public networks.

## Web workflow

1. **Settings** — Choose **Add account**, paste your cookies or switch to **Manual**, then enter an account name. Click **Fetch** to find course tables. Save the account and use **Verify** or **Verify all**. After loading courses, choose an account under **Inquiry** and review the detected IDs to enable seat counts for everyone.
2. **Catalog** — Choose an account and one or all tables. Click **Load courses**. Expand a course for its ID, number, category and enrollment. Search by title, instructor, number, ID or category, or use a field such as `no=GE101`, `credits=2` or `id=g1`. Check **Seats available** to hide full courses and those with unknown seat counts. **Expand all**, **Collapse all** and **Export CSV** apply to all matching courses across pages.
3. **Course plan** — Add from the catalog or paste IDs separated by spaces or commas with **Add by ID**. Drag the six-dot handle to set priority within a table. You can also click it to choose a position or focus it and use the arrow keys. To try alternatives in order, click **Group choices**, select the courses and click **Group**. Drag the group handle to move them together or an indented handle to reorder the choices. **Ungroup** restores independent courses. **Save plan** writes all changed tables across accounts. **Review** preselects the current account and includes all its nonempty tables.
4. **Enrollment** — Review the checked accounts. Use **Check seats** for a fresh count or **Test run** to check access and course IDs. **Start run** opens a final confirmation. If you have pending edits, choose **Save and test** or confirm with **Save and submit**. Both save changes for all accounts and run only the checked ones.
5. The board groups courses by account and table. Borders show status. Dots record attempts. Click a course for details or expand **Run log**. Reloading or closing the tab leaves the job running. Reopen the UI to see the latest run or stop it. Stopping waits for outstanding submissions and leaves confirmed courses in place.

Each run starts from the first choice in every group. Earlier results do not block submissions. If you run the same plan again, check your enrollments first to avoid taking another course from the same group.

A service restart clears the run board and cached course titles. Saved plans remain in `config.toml`. Query the catalog again to match saved IDs to titles.

See [UI_DESIGN.md](UI_DESIGN.md) for layout, interaction and visual feedback.

### Test run

An account can pass **Verify** even if you pasted a course ID into the wrong table. If the registrar makes course lists available before enrollment opens, you can catch that mistake early with **Test run**.

Test runs and live runs read the same plan from `config.toml`. If saving fails, the run won’t start. Course lists can differ by account, so each selected account reads its own tables from the configured registrar. On the board, **Verified** means the account could open the table and find every ID in that entry, including fallbacks. Open a failed entry to see what needs attention.

Once an account disconnects, random local replies let you see how the scheduler retries a full course or switches to a fallback after a conflict. Two tests of the same plan can show different attempts. These replies cannot predict eligibility, seat availability or whether a submission will succeed.

**Test run** never submits courses. Choose **Review plan** to return. Starting a real run still requires **Start run** and confirmation.

## Configuration

The web UI creates `config.toml` in the working directory on the first save. To configure it manually, start with [config.toml.example](config.toml.example) and replace the sample values. Leave an existing file in place.

- **Cookies** — Sign in through the university portal. Under **Paste cookies**, paste the registrar's Cookie request header from **Network** (with or without `Cookie:`) or select all rows in **Application → Cookies** for the registrar and paste them together. The browser reads only `JSESSIONID` and `SERVERNAME` and clears the paste box. Table rows must start with the name and value separated by a tab. In **Manual**, use the eye button to check both values before saving. Blank fields keep previously saved values. Saved cookies are stored in plaintext on the server and omitted from API responses.
- **Course tables** — Click **Fetch** in the account editor to append all tables visible to that account. New cookie values work before you save. Existing IDs, names and plans stay intact. Review the rows and save or cancel. If the index is unavailable, use **Add table** with the `profileId` or `electionProfile.id` from the table URL or Network panel.
- **Courses** — In **Course plan**, use the instructor, credits and course number (**No.**) to identify a section. Expand the course to see its **Course ID**, the registrar’s lesson ID used by **Add by ID** and `course_ids`. Store these IDs in priority order. In `course_ids = ["123", ["456", "789"]]`, request 123 independently. Try 789 if 456 conflicts, is explicitly rejected or reaches the limit for full replies. Each group counts as one planned course. Use each ID only once per table.
- **Attempts** — Set **Settings → Enrollment → Attempts per choice** or edit `MAX_ATTEMPTS` at the top of the file. Use a positive integer (default `10`, including the first attempt). Each choice counts full replies and request errors separately. Errors alone never select a fallback. **Keep trying** removes both limits. Both modes wait for enrollment to open without using attempts or changing the order.
- **Inquiry** — Set `[INQUIRY].account` to the unique label of any account in `USER_CONFIGS`. This account can have no tables, empty tables or its own course plan. The web UI keeps the reference in sync when you rename an account. Deleting the referenced account turns seat counts off.
- **Seat counts** — **Load courses** can detect the project and semester from a table page. In **Inquiry**, review the suggestions, choose an account and save. Loading again preserves your account choice and manually entered IDs. Select **Use detected** to replace existing IDs. If detection is unavailable, copy `semesterId` and check `projectId` (default `"1"`) in the `queryStdCount.action` request in the Network panel. Each lookup covers the whole project and semester. You can browse and submit with seat counts off. CLI `--inquire` prints detected IDs without saving them.
- **Proxy** — In **Settings → Network**, enter a proxy address reachable from the Python server, such as `socks5h://127.0.0.1:1080`. Both `socks5h://` and `socks5://` let the proxy resolve the registrar hostname. HTTP proxies use `http://`. Clear the field and save to connect directly. The UI sets `USE_PROXY` and `proxies.all` together. Saved proxy credentials stay on the server while the address is unchanged. Loopback requests always connect directly.
- **TLS** — HTTPS verifies certificates and hostnames. For a private campus CA, set `SSL_CERT_FILE` to a trusted PEM CA bundle before launching Python.

The web UI saves the TOML file atomically and retains unrelated fields. The TOML writer removes comments and reformats the file. If you edit the file manually or save in another tab, refresh before saving or starting a run. Do not commit `config.toml`.

Older files are converted in memory and written in the new format on the next save. The old `INQUIRY_USER_DATA` entry becomes a regular account, reusing an existing login when the cookies match. Its profile IDs become tables with no new planned courses. The old `ENROLLMENT_DATA_API_PARAMS` move into `[INQUIRY]`. If the old file specified only count parameters, its first account remains the source of seat counts.

## CLI

The CLI reads `config.toml` without modifying it. Edit your plan in the web UI or directly in the file. Run `uv run --frozen main.py` with one command.

| Command | Action |
| --- | --- |
| `--web [--port PORT]` | Start the local web server |
| `--inquire` | Choose an account, search its courses and optionally export the results to CSV |
| `--validate` | Check the configured logins |
| `--check` | Report available, full and unknown counts for saved courses |
| `--start [--endless]` | Submit every account with planned courses |
| `--help` | Show command help |

Use Ctrl+C to exit. Both modes wait for enrollment to open. `--endless` works like **Keep trying** in the browser. See [session and scheduling behavior](about_access_permissions.md) for details.

## Local simulator

Developers use the simulator to test the full submission process. **Start run** sends enrollment requests to a local registrar with sample accounts. To check your own account and plan, use [**Test run**](#test-run) with your usual configuration.

```sh
uv run --frozen python -m simulator --web
```

This runs the same UI on port 8765 with an isolated, temporary configuration and two sample accounts. Only forward the UI port over SSH. Use sample credentials only. Restarting discards changes. Choose **Load courses**, add `g3` and `m2`, then choose **Review**, **Keep trying** and **Start run**.

Each account gets HTTP 503 on its first attempt at `g3`. For other courses with open seats, each account has a 20% chance of getting a single 503. The first time `m2` reports that it’s full, a student drops the course after a random delay of 1–5 seconds. Only one account can take that seat. The course `g4` stays full. Use **Stop run** to stop waiting.

For a standalone registrar, run `uv run --frozen python -m simulator`. Both commands accept `--port`. To use the standalone registrar on its default port, put `EAMS_ORIGIN = "http://127.0.0.1:8766"` at the top of a separate test `config.toml` with the [sample accounts and term](simulator/server.py).

The CLI and web UI send the cookies in that file to the configured registrar. Use only trusted HTTPS origins without a path. HTTP is allowed on loopback only.

Add `--opens-in 90` to either command to delay enrollment for 90 seconds from startup. You can fetch tables, load courses and check counts immediately. Start a run before opening to watch the first choice wait in place. The same run continues when the simulator opens. Without this option, enrollment opens immediately.

## Tests

The suite runs the CLI and web server against temporary local fixtures.

```sh
uv run --frozen python -m unittest discover -s tests
```
