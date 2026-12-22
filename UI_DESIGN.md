# UI Design

In the [demo](README.md#start-locally), 沈清 and 周遥 both teach **建筑与城市阅读**. Keep the title and teacher together so students can tell the sections apart. During a run, keep each course in place so a student can glance away and find it again.

## Page hierarchy

Use the page names as navigation. The active link supplies the browser title. Reserve the rest of the header for **本地模拟教务** or **学校教务** so students can always see where submissions will go.

| Page | Keep in view | Show on demand |
| --- | --- | --- |
| 课程目录 | Account, table, search, seats and shortlist | Expand a course for its ID, number, type and enrollment |
| 选课运行 | Accounts, tables, courses, progress and **停止运行** | Open a course for its result or expand **运行记录** for recent events |
| 账号与设置 | Accounts, tables, validation results and network settings | Open a dialog to edit an account. Enable **使用代理** to reveal its address field |

Keep the page white. Separate groups with space and thin rules. Reserve shadows for popovers and dialogs. Use system sans-serif for catalog titles (16px), controls (14px) and supporting text (13px). Set section headings in serif and changing counts in tabular figures.

Expanding a catalog entry keeps its title, teacher, seat count and **加入** button in place. Wrap each ID with its label. Show **检查余量** results just below the run controls so they stay in view even with a long plan. Lead with the title and teacher and align counts on the right.

At 840px and narrower, move the shortlist below the catalog and provide **查看待选** to jump to it. On the board, move table headings above their courses. Wrap the list and keep each course on one line.

## Controls and feedback

Use a filled navy button for the main action in a group, outlines for secondary actions and text buttons for **验证** and **编辑**. Reserve red actions for **停止运行** and **删除账号**.

Keep feedback local to the control. A pointer passing over the board should never look like a change in enrollment.

| Interaction | Feedback |
| --- | --- |
| Hover over a course on the board | Add a 1px outline in the status color, offset by 2px. Keep the border and fill unchanged |
| Hover over other buttons | Darken a primary button, strengthen a secondary border or underline a text action |
| Press an enabled button | Apply `translateY(1px)` while pressed and release it instantly. No transition or layout shift |
| Navigate by keyboard | Show a 2px navy focus outline. For search, outline the whole field |

Use native links, buttons, `<details>`, popovers and `<dialog>`. Label icon buttons with the action and its target. Explain blocked actions nearby. When an account lacks cookies, **去填写** takes the student to settings.

Reserve modal dialogs for editing and confirmation. A click outside cancels an untouched form. After an edit, keep the draft open until the student saves, chooses **取消** or presses Escape.

In the submission dialog, name the destination, list the selected accounts and counts, and focus **取消** first. A click outside cancels the confirmation. Once a save or submission starts, disable cancellation until the server replies.

## Corners

Keep horizontal and vertical radii **1:1** at every size. [style.css](webui/static/style.css) uses `corner-shape: superellipse(1.5)` to blend the curve into each straight edge. Browsers without that property retain ordinary rounded corners.

| Element | Radius based on the shorter side of its border box |
| --- | --- |
| Buttons, single-line fields, selects and search | Half the short side. A 42px search field gets a 21px radius |
| Multiline fields and course popovers | 12% of the short side, clamped to 18–24px |
| Dialogs | 10% of the short side, clamped to 32–48px |

For single-line controls, the browser reduces the shared `999px` radius to fit. For dialogs, textareas and open popovers, one `ResizeObserver` in [app.js](webui/static/app.js) supplies `--short-side` as a length. A percentage in `border-radius` resolves against width and height separately. On a 480 × 243px dialog, the clamped radius must be 32px on both axes.

## Run board

Group courses by account, then table. Keep plan order during retries. In each 38px strip, show only the title on the left and the teacher on the right. Use the course ID when the title is unavailable. Truncate long names with an ellipsis and show the full text in the course details.

Open details next to the strip. Prefer the space above it so the next row stays in view. If that covers **停止运行**, try below. Clicking the same strip again, clicking outside or pressing Escape closes the popover. Clicking another strip switches directly to that course. Keep the strip and its open details in place as results arrive or the stream reconnects. Browsers without anchored popovers expand details inline.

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

**The 6px dots below the strip record completed attempts.** Keep the latest 24 on one line, with `+N` for older attempts. Tighten the gaps as needed to keep the next row in place. A full course in **持续抢课** gets a red dot and an amber strip while it waits. Turning off **显示尝试次数** leaves the count and history available in the course details.

Serve local HTML, CSS and JavaScript modules without a build step. For live updates, follow [board.js](webui/static/board.js). Apply each server event to the affected course and summaries. Render the log only while it is open.

## Review in the demo

1. Start a [fresh demo](README.md#start-locally) at phone width. Add 陆川’s course and **电力系统分析**. Check that **查看待选** reaches both tables and that the long title leaves room for 陆川 on the board.
2. Run in standard mode. The first attempt for 陆川’s course returns HTTP 503. After the retry, expect an amber dot, a green dot and a pale green strip. Open the course and check that the successful second attempt appears above the first.
3. Click each course in turn, then click the last one again to close its details. Tab to a course, press Enter to open it and Escape to return. Resize the window with a course popover or a tall account dialog open. Check that corners stay symmetric and the controls remain reachable.
