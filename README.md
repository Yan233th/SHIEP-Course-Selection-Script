# SHIEP course selection

Use the browser or CLI to look up courses, check enrollment, validate login cookies and submit selections for one or more accounts. Both interfaces use the same Python client, scheduler and `config.toml`. The web interface has no frontend build step.

## Start locally

Install Python 3.12+ and `uv`, then run the demo from the project root. The first run prepares the environment from `uv.lock`.

```sh
uv run --frozen main.py --web --demo
```

Open [127.0.0.1:8765](http://127.0.0.1:8765/). **Local demo** means the app is using two sample accounts, temporary settings and a local HTTP registrar. Restarting resets the demo. Do not enter real credentials in the demo.

The demo keeps course titles and instructor names in Chinese. Search for `id=g3` and add it, then do the same for `id=m2`. Choose **Review**, enable **Keep trying** and click **Start run**.

Each account gets HTTP 503 on its first attempt at `g3`. For other courses with open seats, each account has a 20% chance of getting a single 503. The first time `m2` reports that it’s full, a student drops the course after a random delay of 1–5 seconds. Only one account can take that seat. The course `g4` stays full. Use **Stop run** to stop waiting.

### Connect to the university

```sh
uv run --frozen main.py --web --port 8766
```

Open [127.0.0.1:8766](http://127.0.0.1:8766/) and check for **University registrar**. You can omit `--port` to use 8765 when it is free. The machine running Python needs access to the campus network or VPN. Opening the page reads local configuration. Confirming a run sends actual course selections.

The server binds to `127.0.0.1`. For an SSH session, forward the port from your own computer, for example with `ssh -N -L 8766:127.0.0.1:8766 user@server`. The UI has no separate login. Use a trusted machine where other local users cannot access the port. Anyone who can reach the service can use the configured accounts. Keep it off public networks.

## Web workflow

1. **Settings** — Add an account, enter its cookies and use **Verify** or **Verify all**. Add tables to browse courses or make a plan. Under **Inquiry**, choose an existing account and enter the semester ID to enable seat counts for everyone.
2. **Catalog** — Choose an account and one or all tables. Click **Load courses**. Expand a course for its ID, number, category and enrollment. Search by title, instructor, number, ID or category, or use a field such as `no=GE101`, `credits=2` or `id=g1`. Check **Seats available** to hide full courses and those with unknown seat counts. **Export CSV** exports all filtered rows across pages.
3. **Course plan** — Add from the catalog or paste IDs separated by spaces or commas with **Add by ID**. Use the arrows to order courses within a table. Changes stay in the tab until you save. **Save plan** writes all changed tables across accounts. **Review** preselects the current account and includes all its nonempty tables.
4. **Enrollment** — Review the checked accounts and use **Check seats** for a fresh count. An unknown count is distinct from a full course. **Start run** opens a final confirmation. If there are pending edits, **Save and submit** saves all of them and runs only the checked accounts.
5. The board groups courses by account and table. Borders show status. Dots record attempts. Click a course for details or expand **Run log**. Reloading or closing the tab leaves the job running. Reopen the UI to see the latest run or stop it. Stopping waits for outstanding submissions and leaves confirmed courses in place.

A service restart clears run history and cached course titles. Saved plans remain in `config.toml`. Query the catalog again to match saved IDs to titles. Resolve any **Unconfirmed** result in the university system before trying that course again.

See [UI_DESIGN.md](UI_DESIGN.md) for layout, interaction and visual feedback.

## Configuration

The web UI creates `config.toml` in the working directory on the first save. To configure it manually, start with [config.toml.example](config.toml.example) and replace the sample values. Leave an existing file in place.

- **Cookies** — Sign in through the university portal. In browser developer tools, find the site cookies in Application or Storage. Copy the values of `JSESSIONID` and `SERVERNAME`. Update them after login expiry. Saved values are kept in plaintext on the server and omitted from the web API. Blank credential fields preserve existing values.
- **Tables and courses** — Look for `profileId` or `electionProfile.id` in the course table URL or its requests in the Network panel. Store one lesson ID per array entry in priority order, for example `course_ids = ["123", "456"]`. A course number and a lesson ID are different fields.
- **Inquiry** — Set `[INQUIRY].account` to the unique label of any account in `USER_CONFIGS`. This account can have no tables, empty tables or its own course plan. The web UI keeps the reference in sync when you rename an account. Deleting the referenced account turns seat counts off.
- **Seat counts** — Copy `semesterId` and check `projectId` (default `"1"`) in the `queryStdCount.action` request in the Network panel. Each lookup covers the whole project and semester. The catalog and plan always belong to the selected account. You can browse courses and submit a plan with seat counts off.
- **Network** — Leave `USE_PROXY` off for direct campus access. To use a proxy, enter its address as seen by the Python server, such as `socks5://127.0.0.1:1080` or `http://127.0.0.1:8080`. Turning it off keeps the saved address. Demo settings are temporary and the local registrar always connects directly. HTTPS verifies certificates and hostnames. For a private campus CA, set `SSL_CERT_FILE` to a trusted PEM CA bundle before launching Python.

The web UI saves the TOML file atomically and retains unrelated fields. The TOML writer removes comments and reformats the file. If you edit the file manually or save in another tab, refresh before saving or starting a run. Do not commit `config.toml`.

Older files are converted in memory and written in the new format on the next save. The old `INQUIRY_USER_DATA` entry becomes a regular account, reusing an existing login when the cookies match. Its profile IDs become tables with no new planned courses. The old `ENROLLMENT_DATA_API_PARAMS` move into `[INQUIRY]`. If the old file specified only count parameters, its first account remains the source of seat counts.

## CLI

The CLI reads `config.toml` without modifying it. Edit your plan in the web UI or directly in the file. Run `uv run --frozen main.py` with one command.

| Command | Action |
| --- | --- |
| `--web [--demo] [--port PORT]` | Start the local web server |
| `--inquire` | Choose an account, search its courses and optionally export the results to CSV |
| `--validate` | Check the configured logins |
| `--check` | Report available, full and unknown counts for saved courses |
| `--start [--endless]` | Submit every account with planned courses |
| `--help` | Show command help |

Use Ctrl+C to exit. The standard mode finishes after definitive results and bounded retries. `--endless` waits for opening and retries full courses. Conflicts, expired sessions and ambiguous submissions need attention. See [session and scheduling behavior](about_access_permissions.md) for details.

## Tests

Both commands use isolated temporary data and loopback HTTP servers.

```sh
uv run --frozen python -m unittest discover -s tests
uv run --frozen python -m demo.mock_eams
```
