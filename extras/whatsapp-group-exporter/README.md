# WhatsApp Group Member Exporter

A Manifest V3 Chrome extension that runs on [WhatsApp Web](https://web.whatsapp.com/) and exports the display names and phone numbers of the members of the **currently open group** to a CSV file on your computer.

This is not affiliated with WhatsApp or Meta. WhatsApp Web’s page layout changes often, so extraction uses defensive heuristics (see Limitations). **This extension has not been tested against a live WhatsApp Web session in the environment where it was built.**

## Privacy

- Use this only for groups **you belong to**.
- All reading happens in your browser tab. The extension makes **no external network calls** and does not upload names, numbers, or the CSV.
- The file is saved locally through Chrome’s download prompt (or a same-tab download fallback).
- Respect other people’s consent and **local privacy laws** before collecting, storing, or sharing phone numbers. Being in a group does not automatically mean you may publish or reuse members’ numbers.

## Install (Load unpacked)

1. Open Chrome and go to `chrome://extensions`.
2. Turn on **Developer mode** (toggle in the top right).
3. Click **Load unpacked**.
4. Select this folder (`whatsapp-group-exporter`), which contains `manifest.json`.
   - If you only have the zip: unzip `whatsapp-group-exporter.zip` first, then select the unzipped folder (the one that contains `manifest.json`, not a parent directory).
5. Pin the extension if you want the icon always visible on the toolbar.

To update after changing files, click **Reload** on the extension card, then refresh the WhatsApp Web tab.

## Usage

1. Open [https://web.whatsapp.com](https://web.whatsapp.com) and sign in.
2. Open the **group** whose members you want to export (not a 1:1 chat).
3. Click the **group name** at the top of the chat to open **group info**, so the **participants / members list** is visible.
4. If WhatsApp shows **View all** or **N more**, you can click it (the extension also tries to click that expander).
5. Click the extension icon, then **Export group members to CSV**.
6. Choose where to save the file. The default name looks like `whatsapp-group-<groupname>-<yyyy-mm-dd>.csv`.

The popup shows progress and a final count (how many members, how many with a phone number).

## CSV format

UTF-8 with a BOM (opens cleanly in Excel), comma-separated, fields quoted when needed.

| Column          | Meaning |
|-----------------|---------|
| `group_name`    | Title of the open group |
| `member_name`   | Display name as shown in the list (or the number, if that is all WhatsApp shows) |
| `phone_number`  | E.164-like value (`+` followed by digits). Blank if no number was found |
| `number_source` | `text` (number visible in the row), `data-id` (parsed from a WhatsApp JID such as `1214555xxxx@c.us`), or `not_found` |

Rows with no number are still exported: `phone_number` is blank and `number_source` is `not_found`.

## How extraction works

With the group info panel open, the content script:

1. Finds the participants section (by heading text such as “245 participants” / “participantes”, not brittle CSS class names).
2. Clicks a **View all** / **N more** control if one is present.
3. Locates the scrollable list and **scrolls it incrementally** so virtualized rows are loaded.
4. For each unique row, captures a display name and, if possible, a phone number using:
   - A phone regex on visible text and `title` attributes (for unsaved contacts, WhatsApp often shows e.g. `+1 214 555 0123`).
   - `data-id` and other attributes containing a `digits@c.us` JID (the digits before `@c.us` are treated as the number).
   - Role/ARIA hooks and `span[title]` as fallbacks.

If WhatsApp changes its DOM, start by editing the `SELECTORS` object at the top of `content.js`. Shared phone/CSV helpers live in `export-utils.js`.

## Limitations

- **Not tested on live WhatsApp Web** in the build environment. Selectors are deliberately defensive, but Meta can change the page at any time and extraction may miss people or fail until `SELECTORS` is updated.
- You must have the **group info panel** open with the **member list visible**. The chat transcript is not used (to avoid scraping message senders).
- **Saved contacts** usually show a name, not a number. The number is exported only if it still appears in the DOM (for example in a `data-id` JID). If WhatsApp only exposes a `@lid` identifier, there is **no phone number in the page**, and the row is exported with a blank `phone_number`.
- Your own row may appear as “You” / “Tú” without a number.
- Very large groups depend on scrolling to load every virtualized row; a few members can still be missed if WhatsApp does not render them.
- Community announcement channels, broadcast lists, and 1:1 chats are not the same UI as a group and may not export.
- Admin / “Add member” / “Invite via link” chrome is filtered out, but leftover UI labels can occasionally appear as rows.
- The Sense of a number is only as good as what WhatsApp rendered. This is not a WhatsApp API client and does not bypass any access control: it only reads what you can already see as a member of the group.

## Permissions

- `activeTab` and `scripting` — talk to the open WhatsApp Web tab and inject the content script if the page was already open before you installed the extension.
- `downloads` — save the CSV through Chrome’s download UI (with a link-click fallback).
- `host_permissions` for `https://web.whatsapp.com/*` only.

## Development checks

From this folder:

```bash
python3 -c "import json; json.load(open('manifest.json'))" && echo "manifest.json: valid JSON"
node --check export-utils.js && node --check content.js && node --check popup.js && echo "JS syntax: ok"
node test/test-utils.js
```

Regenerate icons (optional):

```bash
python3 generate-icons.py
```
