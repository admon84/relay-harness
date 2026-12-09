# Queue

Relay reads only the checkbox lines at the start of a line and the indented
lines under them. Any other text in this file is ignored, so you can keep
notes here.

Items run from top to bottom. Put an item after the items that it needs.

An indented line that starts with "relay:" sets an option of its item. The
usage document of Relay lists the options.

- [ ] Add a dark mode toggle to the settings page
      Save the choice in local storage. Follow the system theme by default.
      The toggle must work without a page reload.
- [ ] Add debug logging to the export date filter
      relay: profile=quick
      relay: pause=after
      Log the filter values and the row count before and after filtering.
- [ ] Fix: the export button ignores the date filter
      Repro: set a filter, click Export. The CSV holds all rows.
      Expected: the CSV holds only the rows that match the filter.
- [ ] Add pagination to the users table
      25 rows for each page. Keep the page number in the URL query string.
      Do not change the API. Page in the browser.
- [ ] Show the export row count in the export dialog
      relay: group=export-polish
      Depends on the date filter fix above. Show "N rows will be exported".
- [ ] Align the export dialog buttons
      relay: group=export-polish
      Put Cancel and Export on one row, with Export on the right.

## Done

Relay marks a finished item `[x]` where it stands. After you test the items, run
`/relay:clean`. It moves every `[x]` item, from anywhere in this file, to
`.relay/queue-archive.md`. New items are added above this heading.

- [x] Rename "Workspace" to "Project" in the UI  <!-- id: 2026-12-01-rename-workspace -->
