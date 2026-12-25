# UI Design

In the [simulator](README.md#local-simulator), search for `no=GE101`. Both sections have the same title and different instructors. Keep the title and instructor together so students can tell the sections apart. During a run, keep each course in place so a student can glance away and find it again.

## Page hierarchy

Use the page names as navigation. The active link supplies the browser title. Show the registrar host and port in the header and account editor only when the destination differs from the university default.

Keep navigation links at the same weight on every page. Mark the current page with navy text and an underline. Place the blue running indicator in the gap after **Enrollment**. Reserve the scrollbar gutter so switching between short and long pages keeps every link in place.

| Page | Keep in view | Show on demand |
| --- | --- | --- |
| Catalog | Account, table, search, seats and course plan | Expand a course for its ID, number, type and enrollment |
| Enrollment | Accounts, tables, courses, progress and **Stop run** | Open a course for its result or expand **Run log** for recent events |
| Settings | Accounts, tables, verification results, Inquiry, Enrollment and Network | Open a dialog to edit an account |

Keep the page white. Separate groups with space and thin rules. Reserve shadows for popovers and dialogs. Use system sans-serif for catalog titles (16px), controls (14px) and supporting text (13px). Set section headings in serif and changing counts in tabular figures.

Expanding a catalog entry keeps its title, teacher, seat count and **Add** button in place. Wrap each ID with its label. Put **Expand all** beside **Export CSV**. Both act on the filtered results across pages. Switch to **Collapse all** when every matching course is open.

Show **Check seats** results just below the run controls so they stay in view even with a long plan. Lead with the title and teacher and align counts on the right.

Place search and **Seats available** in the toolbar above both columns. Align **Courses** and **Course plan** on the same baseline. Keep both columns on the same account. When seat counts are off, omit the counts and link to Settings from the toolbar and the run preview.

Use the same column widths in Settings. List each account once on the left. Stack **Inquiry**, **Enrollment** and **Network** on the right with independent save actions. Group the account for seat counts with its project and semester IDs. Any account can supply seat counts, even without a table. Show the standard attempt limit beside its label. Give **Network** a single proxy address field. Leave it empty for a direct connection.

Keep the account name and **Course tables** visible in both modes. The tabs change only how cookies are entered. Give both panels the same grid cell so the taller panel sets the height and switching tabs keeps the dialog and its controls in place.

Open the editor on **Paste cookies** with the paste box focused. After a complete paste, clear the raw text, show the cookie count and focus the name if it is empty. An incomplete or ambiguous paste leaves both values untouched.

Keep a **?** button beside the cookie tabs in both modes. Name the configured registrar in the instructions so students can find the right site in DevTools. Show how to copy the cookie table first, then the request header. Place help beside the dialog when there is room, or above or below the button on smaller screens.

In **Manual**, replace the count with one eye button that reveals or masks both draft values. Start masked. Returning to **Paste cookies** hides the values and keeps the draft. Reopening the editor clears the draft and leaves saved cookies on the server.

Keep **Fetch** next to **Add table** in the account editor. Append missing rows in place and report the number added. The existing Save and Cancel controls apply to fetched and manually entered rows alike.

At 840px and narrower, stack the columns and provide **View plan** to jump to the course plan. On the board, move table headings above their courses. Wrap the list and keep each course on one line.

In **Course plan**, align the handle and remove button with the first line of the title. Below it, show the instructor, credits, course number and remaining seats in one left-aligned line separated by middle dots. Let the text wrap on narrow screens and keep the number selectable for copying. Use the same layout for each fallback choice. Keep expandable details in **Courses**. When the catalog is unavailable, identify the course by ID.

Show **Group choices** next to a table name when it has at least two plan entries. Let students select alternatives in place. Preserve plan order and put the group at the first selected position. Keep group controls above the indented choices. **Ungroup** keeps every course.

Use one six-dot handle on the left of each movable row. Keeping the drag target separate from the title leaves room for long names and lets students scroll by swiping the text. The group handle moves the whole entry within its table. Indented handles change only the order of choices within that group.

Place a **?** button beside the course plan count. A handle suggests dragging, but its click action is easy to miss. Show the same six dots in the help and explain grouping, dragging and picking a position. On wide screens, open help to the left so students can still see the controls. On narrow screens, use the space above or below the button.

Keep rows still during a drag so a tall group cannot shift the target under the pointer. Tint the source and mark the insertion point with a thin navy line. Dropping outside the list or pressing Escape cancels the move. A click or tap offers a position picker. With the handle focused, Up and Down move one place. Home and End move to the first and last positions. Keep focus on the moved item.

Show one board strip per plan entry. A fallback group uses the same strip as its active choice changes. Keep the current position below it and show every choice in the details. Check seats for every option. When their credit values differ, show a range for the plan.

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

Place **Test run** beside **Start run** as a separate secondary button. Both labels end in *run* because the actions share the same plan and board. Leading with *Test* signals practice in plain English, even to students unfamiliar with the term *dry run*.

When the plan has unsaved changes, label the test button **Save and test** and the live confirmation **Save and submit**. Both actions start from the saved plan so reloading after a test keeps the courses the student just checked.

Students may reopen the board hours later. Keep **Test run** and **No courses submitted** visible through completion and reload so a green strip cannot be mistaken for enrollment. In a test, green means every ID in the entry was found. Use amber dots for simulated conflicts and full courses so red still flags a real check failure. Label simulated attempts in the details and keep the latest seat counts intact.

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

**The 3px border shows the current state.** Mix 7% of the border color into white for the strip background. Keep previews, queued courses and stopped courses white. Pair the colors with a legend, an accessible button name and a result in the course details. The table below describes a live run.

| Border | `data-tone` | Meaning |
| --- | --- | --- |
| Gray | `waiting` | Queued or stopped |
| Blue | `sending` | Submitting |
| Green | `success` | Selected or already enrolled |
| Amber | `retry` | Waiting for enrollment to open, a seat or another attempt |
| Red | `failed` | Unsuccessful or unable to submit |
| Purple | `unknown` | Outcome uncertain. Check the university system before trying again |

**The 6px dots below the strip record completed attempts.** Keep the latest 24 on one line, with `+N` for older attempts. Tighten the gaps as needed to keep the next row in place. During a live run, a full course gets a red dot and an amber strip while it waits. A closed reply gets an amber dot without using an attempt toward the limit. Entry and activation requests add no dots. Turning off **Show attempts** leaves the count and history available in the course details.

Serve local HTML, CSS and JavaScript modules without a build step. For live updates, follow [board.js](shiep/webui/static/board.js). Apply each server event to the affected course and summaries. Render the log only while it is open.

## Review with the simulator

1. Start a [fresh simulator](README.md#local-simulator) at phone width. Load the courses and add `g3` and `m1`. Check that **View plan** reaches both tables and that the long title of `g3` leaves room for the instructor on the board. Choose **Save and test**. After the test, reload and open **Review plan**. Both courses should remain and the button should read **Test run**.
2. Run in standard mode. The first attempt for `g3` returns HTTP 503. After the retry, expect an amber dot, a green dot and a pale green strip. Open the course and check that the successful second attempt appears above the first.
3. Click each course in turn, then click the last one again to close its details. Tab to a course, press Enter to open it and Escape to return. Resize the window with a course popover or a tall account dialog open. Check that corners stay symmetric and the controls remain reachable.
4. Add `g1` and `g2`, choose **Group choices** and check both. Visit **Enrollment** and **Settings**. Starting a run and saving must be unavailable. Follow the **Catalog** link back to the checked choices. Press Escape to cancel, then repeat and click **Group**. Review should now show a single entry for the two alternatives.
5. In **Course plan**, check that the two sections show `GE101.01` and `GE101.02` between their credits and seat counts. Drag the group above `g3`, then drag `g2` above `g1` inside it. Try dropping `g2` outside its group. The first entry should still be the group with `g2` first. Save the plan, reload and confirm the order in **Review**.
6. In **Settings → Add account**, paste `JSESSIONID=demo-student; SERVERNAME=demo-node`. Open **?** and check that it names the simulator host. Press Escape, switch to **Manual** and reveal both values. Open and dismiss help again. The draft and the dialog size should stay the same.
