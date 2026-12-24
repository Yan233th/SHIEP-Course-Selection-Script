# SHIEP course selection

Use the browser or CLI to look up courses, check enrollment, validate login cookies and submit selections for one or more accounts. Both interfaces use the same Python client, scheduler and `config.toml`. The web interface has no frontend build step.

## Start locally

Install Python 3.12+ and `uv`, then run from the project root.

```sh
uv run --frozen main.py --web
```

Open [127.0.0.1:8765](http://127.0.0.1:8765/) and check the registrar address in the header. The default is `jw.shiep.edu.cn`. The machine running Python needs campus network or VPN access. Opening the UI reads local configuration. Confirming a run sends selections to the configured server. To try a temporary setup first, see [Local simulator](#local-simulator).

The server binds to `127.0.0.1`. For an SSH session, forward the port from your own computer, for example with `ssh -N -L 8765:127.0.0.1:8765 user@server`. The UI has no separate login. Use a trusted machine where other local users cannot access the port. Anyone who can reach the service can use the configured accounts. Keep it off public networks.

## Web workflow

1. **Settings** — Add an account, paste its Cookie header and click **Fetch** to find its course tables. Save the account and use **Verify** or **Verify all**. After loading courses, choose an account under **Inquiry** and review the detected IDs to enable seat counts for everyone.
2. **Catalog** — Choose an account and one or all tables. Click **Load courses**. Expand a course for its ID, number, category and enrollment. Search by title, instructor, number, ID or category, or use a field such as `no=GE101`, `credits=2` or `id=g1`. Check **Seats available** to hide full courses and those with unknown seat counts. **Export CSV** exports all filtered rows across pages.
3. **Course plan** — Add from the catalog or paste IDs separated by spaces or commas with **Add by ID**. Use the arrows to order courses within a table. To enroll in at most one of several courses, click **Group choices**, select the alternatives and click **Group**. You can reorder the group or its choices. **Ungroup** restores independent courses. **Save plan** writes all changed tables across accounts. **Review** preselects the current account and includes all its nonempty tables.
4. **Enrollment** — Review the checked accounts and use **Check seats** for a fresh count. An unknown count is distinct from a full course. **Start run** opens a final confirmation. If there are pending edits, **Save and submit** saves all of them and runs only the checked accounts.
5. The board groups courses by account and table. Borders show status. Dots record attempts. Click a course for details or expand **Run log**. Reloading or closing the tab leaves the job running. Reopen the UI to see the latest run or stop it. Stopping waits for outstanding submissions and leaves confirmed courses in place.

A service restart clears the run board and cached course titles. Saved plans remain in `config.toml`. Query the catalog again to match saved IDs to titles.

### Running a plan again

The CLI and web UI share a private `config.enrollments.toml` beside the configuration. If an earlier run enrolled a choice, later runs skip its group even if the first choice opens up. An unconfirmed submission blocks that lesson and any group containing it. Independent courses with confirmed results can still be submitted again.

**Review plan** marks skipped courses. If you have dropped a course or received an unclear reply, check the university portal. Once you verify that you are not enrolled, open the course in the preview and choose **Clear record**. This clears only that local entry. You still need to start and confirm a new run.

Seat counts cannot identify your enrollments. Records cover only submissions made with this configuration, server, account label and table. Keep the file with your plan, use one runner at a time and avoid changing labels by hand. If you enrolled elsewhere, remove the corresponding group from this plan.

See [UI_DESIGN.md](UI_DESIGN.md) for layout, interaction and visual feedback.

## Configuration

The web UI creates `config.toml` in the working directory on the first save. To configure it manually, start with [config.toml.example](config.toml.example) and replace the sample values. Leave an existing file in place.

- **Cookies** — Sign in through the university portal. In the Network panel of browser developer tools, copy the Cookie request header for the registrar. Paste it into **Cookie header** with or without the `Cookie:` prefix. The browser extracts only `JSESSIONID` and `SERVERNAME` and clears the paste field. You can also enter the two values separately. Update them after login expiry. Saved values are kept in plaintext on the server and omitted from API responses. Blank credential fields preserve existing values.
- **Course tables** — Click **Fetch** in the account editor to append all tables visible to that account. New cookie values work before you save. Existing IDs, names and plans stay intact. Review the rows and save or cancel. If the index is unavailable, use **Add table** with the `profileId` or `electionProfile.id` from the table URL or Network panel.
- **Courses** — Store lesson IDs in priority order. In `course_ids = ["123", ["456", "789"]]`, request 123 independently and try 789 only if 456 is full or explicitly rejected. **Keep trying** waits on a full choice. A conflict or eligibility restriction advances to the next choice in both modes. Each group has at least two IDs and counts as one planned course. Use each ID only once per table. A course number and a lesson ID are different fields.
- **Inquiry** — Set `[INQUIRY].account` to the unique label of any account in `USER_CONFIGS`. This account can have no tables, empty tables or its own course plan. The web UI keeps the reference in sync when you rename an account. Deleting the referenced account turns seat counts off.
- **Seat counts** — **Load courses** can detect the project and semester from a table page. In **Inquiry**, review the suggestions, choose an account and save. Loading again preserves your account choice and manually entered IDs. Select **Use detected** to replace existing IDs. If detection is unavailable, copy `semesterId` and check `projectId` (default `"1"`) in the `queryStdCount.action` request in the Network panel. Each lookup covers the whole project and semester. You can browse and submit with seat counts off. CLI `--inquire` prints detected IDs without saving them.
- **Server** — Under **Settings → Network**, enter a trusted HTTPS origin without a path. HTTP is allowed only on loopback. Switching servers in the UI requires confirmation to clear saved cookies and keeps all plans. When editing `EAMS_ORIGIN` manually at the top of the file, replace the cookies yourself. Both interfaces send them to the configured server.
- **Network** — Leave `USE_PROXY` off for direct campus access. To use a proxy, enter its address as seen by the Python server, such as `socks5://127.0.0.1:1080` or `http://127.0.0.1:8080`. Turning it off keeps the saved address. Loopback requests always connect directly. HTTPS verifies certificates and hostnames. For a private campus CA, set `SSL_CERT_FILE` to a trusted PEM CA bundle before launching Python.

The web UI saves the TOML file atomically and retains unrelated fields. The TOML writer removes comments and reformats the file. If you edit the file manually or save in another tab, refresh before saving or starting a run. Keep both TOML files out of version control.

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

Use Ctrl+C to exit. The standard mode finishes after definitive results and bounded retries. `--endless` waits for opening and retries full courses. Conflicts, expired sessions and ambiguous submissions need attention. See [session and scheduling behavior](about_access_permissions.md) for details.

## Local simulator

```sh
uv run --frozen python -m simulator --web
```

This runs the same UI on port 8765 with an isolated, temporary configuration and two sample accounts. Only forward the UI port over SSH. Use sample credentials only. Restarting discards changes. Choose **Load courses**, add `g3` and `m2`, then choose **Review**, **Keep trying** and **Start run**.

Each account gets HTTP 503 on its first attempt at `g3`. For other courses with open seats, each account has a 20% chance of getting a single 503. The first time `m2` reports that it’s full, a student drops the course after a random delay of 1–5 seconds. Only one account can take that seat. The course `g4` stays full. Use **Stop run** to stop waiting.

For a standalone registrar, run `uv run --frozen python -m simulator`. It listens at `http://127.0.0.1:8766`. Both commands accept `--port`. Use a separate TOML file with this origin and the [sample accounts and term](simulator/server.py).

## Tests

The suite runs the CLI and web server against temporary local fixtures.

```sh
uv run --frozen python -m unittest discover -s tests
```
