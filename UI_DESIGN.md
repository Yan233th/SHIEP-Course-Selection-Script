# UI Design

In the [simulator](README.md#local-simulator), search for `no=GE101`. Both sections have the same title and different instructors. Keep the title and instructor together so students can tell the sections apart. During a run, keep each course in place so a student can glance away and find it again.

## Page hierarchy

Use the page names as navigation. The active link supplies the browser title. Reserve the rest of the header for the registrar host and port so students can always see where submissions will go.

Keep navigation links at the same weight on every page. Mark the current page with navy text and an underline. Place the blue running indicator in the gap after **Enrollment**. Reserve the scrollbar gutter so switching between short and long pages keeps every link in place.

| Page | Keep in view | Show on demand |
| --- | --- | --- |
| Catalog | Account, table, search, seats and course plan | Expand a course for its ID, number, type and enrollment |
| Enrollment | Accounts, tables, courses, progress and **Stop run** | Open a course for its result or expand **Run log** for recent events |
| Settings | Accounts, tables, verification results, Inquiry and Network | Open a dialog to edit an account. Enable **Use proxy** to reveal its address field |

Keep the page white. Separate groups with space and thin rules. Reserve shadows for popovers and dialogs. Use system sans-serif for catalog titles (16px), controls (14px) and supporting text (13px). Set section headings in serif and changing counts in tabular figures.

Expanding a catalog entry keeps its title, teacher, seat count and **Add** button in place. Wrap each ID with its label. Show **Check seats** results just below the run controls so they stay in view even with a long plan. Lead with the title and teacher and align counts on the right.

Place search and **Seats available** in the toolbar above both columns. Align **Courses** and **Course plan** on the same baseline. Keep both columns on the same account. When seat counts are off, omit the counts and link to Settings from the toolbar and the run preview.

Use the same column widths in Settings. List each account once on the left. Stack **Inquiry** and **Network** on the right with independent save actions. Group the account for seat counts with its project and semester IDs. Any account can supply seat counts, even without a table.

In the account editor, clear the **Cookie header** field as soon as the student pastes. Fill both masked fields together. An incomplete or ambiguous paste leaves both values untouched.

Keep **Fetch** next to **Add table** in the account editor. Append missing rows in place and report the number added. The existing Save and Cancel controls apply to fetched and manually entered rows alike.

At 840px and narrower, stack the columns and provide **View plan** to jump to the course plan. On the board, move table headings above their courses. Wrap the list and keep each course on one line.

Show **Group choices** next to a table name when it has at least two plan entries. Let students select alternatives in place. Preserve plan order and put the group at the first selected position. Keep group controls above the indented choices. **Ungroup** keeps every course.

Show one board strip per plan entry. A fallback group uses the same strip as its active choice changes. Keep the current position below it and show every choice in the details. Check seats for every option. When their credit values differ, show a range for the plan.

For a group skipped because of an earlier run, show the recorded choice in its actual position. Distinguish earlier enrollments in the summary. Show no attempt dots for a course that received no submission in this run.

In **Review plan**, label skipped entries **Previously enrolled** or **Unconfirmed**. Keep **Clear record** inside the course details. Ask the student to verify the course is absent in the portal. Clearing a record refreshes the preview without submitting anything.

## Controls and feedback

Use a filled navy button for the main action in a group, outlines for secondary actions and text buttons for **Verify** and **Edit**. Reserve red actions for **Stop run** and **Delete account**.

Keep feedback local to the control. A pointer passing over the board should never look like a change in enrollment.

| Interaction | Feedback |
| --- | --- |
| Hover over a course on the board | Add a 1px outline in the status color, offset by 2px. Keep the border and fill unchanged |
| Hover over other buttons | Darken a primary button, strengthen a secondary border or underline a text action |
| Press an enabled button | Apply `translateY(1px)` while pressed and release it instantly. No transition or layout shift |
| Navigate by keyboard | Show a 2px navy focus outline. For search, outline the whole field |

Use native links, buttons, `<details>`, popovers and `<dialog>`. Label icon buttons with the action and its target. Explain blocked actions nearby. When an account lacks cookies, **Open settings** takes the student to settings.

Reserve modal dialogs for editing and confirmation. A click outside cancels an untouched form. After an edit, keep the draft open until the student saves, chooses **Cancel** or presses Escape.

In the submission dialog, name the destination, list the selected accounts and counts, and focus **Cancel** first. A click outside cancels the confirmation. Once a save or submission starts, disable cancellation until the server replies.

## Corners

Keep horizontal and vertical radii **1:1** at every size. [style.css](shiep/webui/static/style.css) uses `corner-shape: superellipse(1.5)` to blend the curve into each straight edge. Browsers without that property retain ordinary rounded corners.

| Element | Radius based on the shorter side of its border box |
| --- | --- |
| Buttons, single-line fields, selects and search | Half the short side. A 42px search field gets a 21px radius |
| Multiline fields and course popovers | 12% of the short side, clamped to 18–24px |
| Dialogs | 10% of the short side, clamped to 32–48px |

For single-line controls, the browser reduces the shared `999px` radius to fit. For dialogs, textareas and open popovers, one `ResizeObserver` in [app.js](shiep/webui/static/app.js) supplies `--short-side` as a length. A percentage in `border-radius` resolves against width and height separately. On a 480 × 243px dialog, the clamped radius must be 32px on both axes.

## Run board

Group courses by account, then table. Keep plan order during retries. In each 38px strip, show only the title on the left and the teacher on the right. Use the course ID when the title is unavailable. Truncate long names with an ellipsis and show the full text in the course details.

Open details next to the strip. Prefer the space above it so the next row stays in view. If that covers **Stop run**, try below. Clicking the same strip again, clicking outside or pressing Escape closes the popover. Clicking another strip switches directly to that course. Keep the strip and its open details in place as results arrive or the stream reconnects. Browsers without anchored popovers expand details inline.

In the popover, keep the full title and teacher together. Give the remaining seats or current result a line of its own. List earlier attempts below it, newest first. Group consecutive identical results by attempt number. Keep the account, table and course ID below a thin rule.

**The 3px border shows the current state.** Mix 7% of the border color into white for the strip background. Keep previews, queued courses and stopped courses white. Pair the colors with a legend, an accessible button name and a result in the course details.

| Border | `data-tone` | Meaning |
| --- | --- | --- |
| Gray | `waiting` | Queued or stopped |
| Blue | `sending` | Submitting |
| Green | `success` | Selected or already enrolled |
| Amber | `retry` | Waiting for enrollment to open, a seat or another attempt |
| Red | `failed` | Unsuccessful or unable to submit |
| Purple | `unknown` | Outcome uncertain. Check the university system before trying again |

**The 6px dots below the strip record completed attempts.** Keep the latest 24 on one line, with `+N` for older attempts. Tighten the gaps as needed to keep the next row in place. A full course in **Keep trying** gets a red dot and an amber strip while it waits. Turning off **Show attempts** leaves the count and history available in the course details.

Serve local HTML, CSS and JavaScript modules without a build step. For live updates, follow [board.js](shiep/webui/static/board.js). Apply each server event to the affected course and summaries. Render the log only while it is open.

## Review with the simulator

1. Start a [fresh simulator](README.md#local-simulator) at phone width. Load the courses and add `g3` and `m1`. Check that **View plan** reaches both tables and that the long title of `g3` leaves room for the instructor on the board.
2. Run in standard mode. The first attempt for `g3` returns HTTP 503. After the retry, expect an amber dot, a green dot and a pale green strip. Open the course and check that the successful second attempt appears above the first.
3. Click each course in turn, then click the last one again to close its details. Tab to a course, press Enter to open it and Escape to return. Resize the window with a course popover or a tall account dialog open. Check that corners stay symmetric and the controls remain reachable.
4. Add `g1` and `g2`, choose **Group choices** and check both. Visit **Enrollment** and **Settings**. Starting a run and saving must be unavailable. Follow the **Catalog** link back to the checked choices. Press Escape to cancel, then repeat and click **Group**. Review should now show a single entry for the two alternatives.
5. In a fresh simulator, group `m2` and `m1` in that order. Start a standard run and wait for the fallback to enroll. Choose **New run** and check seats after five seconds. The first choice now has a seat, but the preview should still show the second choice as previously enrolled. Open it, click **Clear record** and cancel. **Start run** should stay disabled.
