/**
 * Content script: extract members of the currently open WhatsApp Web group.
 *
 * WhatsApp Web frequently restyles and renames classes. Prefer the SELECTORS
 * block below if a future UI change breaks extraction — tweak those strings
 * and regexes first, before rewriting the rest of the file.
 *
 * This script never sends data off the device. It only reads the DOM and
 * returns results to the extension popup.
 */
(function () {
  "use strict";

  if (window.__waGroupExporterInjected) {
    return;
  }
  window.__waGroupExporterInjected = true;

  const Utils = (typeof WaExportUtils !== "undefined") ? WaExportUtils : null;
  if (!Utils) {
    console.warn("[WA Group Exporter] export-utils.js did not load");
  }

  /* ------------------------------------------------------------------ */
  /* SELECTORS — edit this block if WhatsApp Web's DOM changes          */
  /* ------------------------------------------------------------------ */
  const SELECTORS = {
    // App shell / main conversation pane
    app: "#app",
    main: "#main",

    // Group or chat title in the conversation header (often a span[title])
    headerTitle: [
      "#main header span[title]",
      "#main header [data-testid='conversation-info-header'] span[title]",
      "#main header span[dir='auto'][title]",
      "header span[title]",
    ],

    // Right-hand group-info / contact-info drawer (several historical hooks)
    drawer: [
      "[data-testid='drawer-right']",
      "[data-testid='group-info-drawer-body']",
      "div[data-animate-drawer-title='true']",
      "aside",
    ],

    // Heading or label that tells us the participants section is on screen.
    // EN / ES / PT / DE / FR / IT (WhatsApp follows the UI language).
    participantsHeading: /(?:\d[\d,]*)\s*(?:participants?|participantes?|teilnehmer|membres?|partecipanti|anggota|deelnemers|участник)/i,
    participantsWord: /^(?:participants?|participantes?|teilnehmer|membres?|partecipanti|members?)$/i,

    // "View all" / "N more" expander that opens the full member list
    viewAllText: /^(?:view\s+all|see\s+all|ver\s+todos|ver\s+todas|voir\s+tout|alle\s+anzeigen|vedi\s+tutti|lihat\s+semua|ver\s+tudo)|(?:\d+[\d,]*)\s+(?:more|más|mais|weitere|altri|lainnya)$/i,

    // Typical row containers inside the member list (tried in order)
    memberRow: [
      "[data-testid='cell-frame-container']",
      "div[role='listitem']",
      "div[role='button'][tabindex='0']",
      "div[role='button'][tabindex='-1']",
    ],

    // Name / secondary line often live in title attributes
    titled: "span[title], div[title]",

    // Ignore these rows — they are actions, not members
    ignoreRowText:
      /^(?:add\s+(?:group\s+)?(?:member|participants?)|add\s+participants?|invite\s+(?:to\s+group|via\s+link)|share\s+invite\s+link|search(?:\s+(?:contacts?|participants?|members?))?|añadir(?:\s+participantes?)?|agregar(?:\s+participantes?)?|invitar(?:\s+al\s+grupo)?|buscar|adicionar(?:\s+participantes?)?|convidar|hinzufügen|teilnehmer\s+hinzufügen|inviter)$/i,

    // The current user is often labelled "You" / "Tú" / "Vous" with no number
    selfLabel: /^(?:you|tú|tu|você|voce|vous|du|jij|ты|você)$/i,
  };

  const SLEEP_MS = {
    afterClick: 700,
    afterScroll: 280,
    settle: 350,
  };

  const MAX_SCROLL_STEPS = 500;

  /* ------------------------------------------------------------------ */
  /* Messaging                                                          */
  /* ------------------------------------------------------------------ */
  chrome.runtime.onMessage.addListener(function (msg, _sender, sendResponse) {
    if (!msg || !msg.type) return;

    if (msg.type === "WA_EXPORT_PING") {
      sendResponse({ ok: true, injected: true });
      return;
    }

    if (msg.type === "WA_EXPORT_RUN") {
      runExport()
        .then(function (result) {
          sendResponse({ ok: true, result: result });
        })
        .catch(function (err) {
          sendResponse({
            ok: false,
            error: (err && err.message) ? err.message : String(err),
          });
        });
      return true; // async sendResponse
    }
  });

  function reportProgress(message, extra) {
    var payload = Object.assign({ type: "WA_EXPORT_PROGRESS", message: message }, extra || {});
    try {
      chrome.runtime.sendMessage(payload, function () {
        void chrome.runtime.lastError;
      });
    } catch (_e) {
      // Popup may be closed; extraction can still finish.
    }
  }

  function sleep(ms) {
    return new Promise(function (resolve) {
      setTimeout(resolve, ms);
    });
  }

  function queryFirst(selectors, root) {
    var scope = root || document;
    for (var i = 0; i < selectors.length; i++) {
      try {
        var el = scope.querySelector(selectors[i]);
        if (el) return el;
      } catch (_e) {
        // invalid selector — skip
      }
    }
    return null;
  }

  function queryAll(selectors, root) {
    var scope = root || document;
    var found = [];
    var seen = new Set();
    for (var i = 0; i < selectors.length; i++) {
      var list;
      try {
        list = scope.querySelectorAll(selectors[i]);
      } catch (_e) {
        continue;
      }
      for (var j = 0; j < list.length; j++) {
        if (!seen.has(list[j])) {
          seen.add(list[j]);
          found.push(list[j]);
        }
      }
    }
    return found;
  }

  /* ------------------------------------------------------------------ */
  /* Panel / group name                                                 */
  /* ------------------------------------------------------------------ */
  function textOf(el) {
    if (!el) return "";
    return (el.innerText || el.textContent || "").replace(/\s+/g, " ").trim();
  }

  function getHeaderGroupName() {
    var el = queryFirst(SELECTORS.headerTitle, document);
    if (el) {
      var title = el.getAttribute("title") || textOf(el);
      if (title) return title.trim();
    }
    // Fallback: first reasonably long title in the main header
    var main = document.querySelector(SELECTORS.main);
    if (main) {
      var header = main.querySelector("header");
      if (header) {
        var titled = header.querySelector("[title]");
        if (titled && titled.getAttribute("title")) return titled.getAttribute("title").trim();
      }
    }
    return "";
  }

  function findParticipantsHeading() {
    var walk = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT, null);
    var node;
    while ((node = walk.nextNode())) {
      if (!node.childElementCount || node.childElementCount <= 3) {
        var t = textOf(node);
        if (!t || t.length > 80) continue;
        if (SELECTORS.participantsHeading.test(t) || SELECTORS.participantsWord.test(t)) {
          return node;
        }
      }
    }
    return null;
  }

  /**
   * Climb from the "N participants" heading to a likely group-info panel.
   */
  function findGroupInfoPanel() {
    for (var i = 0; i < SELECTORS.drawer.length; i++) {
      try {
        var drawers = document.querySelectorAll(SELECTORS.drawer[i]);
        for (var j = 0; j < drawers.length; j++) {
          var d = drawers[j];
          if (d.offsetParent === null && d.getClientRects().length === 0) continue;
          var txt = textOf(d);
          if (SELECTORS.participantsHeading.test(txt) || SELECTORS.participantsWord.test(txt)) {
            return d;
          }
        }
      } catch (_e) {
        // ignore
      }
    }

    var heading = findParticipantsHeading();
    if (!heading) return null;

    var el = heading;
    var best = heading;
    for (var up = 0; up < 12 && el && el !== document.body; up++) {
      var style = window.getComputedStyle(el);
      var w = el.getBoundingClientRect();
      var looksLikePanel =
        (el.scrollHeight > 200 || el.clientHeight > 200) &&
        w.width >= 260 &&
        w.width <= 720 &&
        w.height >= 160;
      if (looksLikePanel) best = el;
      // Prefer an overflow container
      if (/(auto|scroll|overlay)/.test(style.overflowY) && el.scrollHeight > el.clientHeight + 20) {
        return el.closest("[data-testid], aside, div") || el;
      }
      el = el.parentElement;
    }
    return best;
  }

  function findViewAllControl(root) {
    if (!root) return null;
    var clickables = root.querySelectorAll('button, div[role="button"], span[role="button"], a, [tabindex="0"]');
    for (var i = 0; i < clickables.length; i++) {
      var t = textOf(clickables[i]);
      if (t && SELECTORS.viewAllText.test(t)) return clickables[i];
    }
    return null;
  }

  function isScrollable(el) {
    if (!el || el.nodeType !== 1) return false;
    var style = window.getComputedStyle(el);
    var oy = style.overflowY;
    return (oy === "auto" || oy === "scroll" || oy === "overlay") && el.scrollHeight > el.clientHeight + 8;
  }

  /**
   * The members list is usually a virtualized, overflow-scrolling container
   * inside the group info panel (or the "all participants" sub-drawer).
   */
  function findMembersScrollContainer(panel) {
    if (!panel) return null;

    var heading = null;
    var all = panel.querySelectorAll("*");
    for (var i = 0; i < all.length; i++) {
      var t = textOf(all[i]);
      if (t && t.length < 80 && (SELECTORS.participantsHeading.test(t) || SELECTORS.participantsWord.test(t))) {
        heading = all[i];
        break;
      }
    }

    var start = heading || panel;
    var el = start;
    for (var up = 0; up < 10 && el && el !== document.body; up++) {
      if (isScrollable(el) && el.scrollHeight > 150) return el;
      el = el.parentElement;
    }

    // Largest scrollable descendant of the panel, preferring those below the heading
    var best = null;
    var bestScore = 0;
    var descendants = panel.querySelectorAll("div, ul, section");
    var headingTop = heading ? heading.getBoundingClientRect().top : -Infinity;
    for (var j = 0; j < descendants.length; j++) {
      var d = descendants[j];
      if (!isScrollable(d)) continue;
      var r = d.getBoundingClientRect();
      if (r.height < 80) continue;
      var below = !heading || r.top + 8 >= headingTop - 40 || heading.contains(d) || d.contains(heading);
      if (!below) continue;
      var score = d.scrollHeight + r.height;
      if (score > bestScore) {
        bestScore = score;
        best = d;
      }
    }
    return best || (isScrollable(panel) ? panel : null);
  }

  /* ------------------------------------------------------------------ */
  /* Row parsing                                                        */
  /* ------------------------------------------------------------------ */
  function collectAttributeValues(el, maxDepthUp, includeDescendants) {
    var values = [];
    var node = el;
    var up = 0;
    while (node && node.attributes && up <= maxDepthUp) {
      for (var i = 0; i < node.attributes.length; i++) {
        var v = node.attributes[i].value;
        if (v) values.push(v);
      }
      node = node.parentElement;
      up++;
    }
    if (includeDescendants && el.querySelectorAll) {
      var kids = el.querySelectorAll("*");
      // Cap to keep this cheap on huge lists
      var limit = Math.min(kids.length, 80);
      for (var k = 0; k < limit; k++) {
        if (!kids[k].attributes) continue;
        for (var a = 0; a < kids[k].attributes.length; a++) {
          var val = kids[k].attributes[a].value;
          if (val) values.push(val);
        }
      }
    }
    return values;
  }

  function phoneFromJidAttributes(el) {
    if (!Utils) return null;
    var values = collectAttributeValues(el, 5, true);
    for (var i = 0; i < values.length; i++) {
      var phone = Utils.parseJidNumber(values[i]);
      if (phone) return phone;
    }
    return null;
  }

  function titlesIn(el) {
    var out = [];
    if (!el) return out;
    if (el.getAttribute && el.getAttribute("title")) out.push(el.getAttribute("title").trim());
    var nodes = el.querySelectorAll(SELECTORS.titled);
    for (var i = 0; i < nodes.length; i++) {
      var t = (nodes[i].getAttribute("title") || "").trim();
      if (t) out.push(t);
    }
    var img = el.querySelector("img[alt]");
    if (img) {
      var alt = (img.getAttribute("alt") || "").trim();
      if (alt && alt.toLowerCase() !== "avatar") out.push(alt);
    }
    return out;
  }

  function pickName(titles, rowText, phone) {
    var candidates = titles.slice();
    // First non-empty line of visible text often is the display name
    if (rowText) {
      var lines = String(rowText)
        .split(/\n+/)
        .map(function (s) { return s.replace(/\s+/g, " ").trim(); })
        .filter(Boolean);
      for (var i = 0; i < lines.length; i++) candidates.push(lines[i]);
    }

    var phoneDigits = phone ? phone.replace(/\D/g, "") : "";
    for (var c = 0; c < candidates.length; c++) {
      var name = candidates[c];
      if (!name) continue;
      if (SELECTORS.ignoreRowText.test(name)) continue;
      if (/^(?:group admin|admin(?:istrador(?:a)?)?|superadmin)$/i.test(name)) continue;
      // Skip values that are only the phone number
      if (phone && Utils) {
        var asPhone = Utils.normalizePhone(name);
        if (asPhone && asPhone === phone) continue;
        if (phoneDigits && name.replace(/\D/g, "") === phoneDigits) continue;
      }
      // Skip very long blobs (whole row dumped as one title)
      if (name.length > 80) continue;
      return name;
    }
    // Fall back to the phone itself so the row is still useful
    return phone || "";
  }

  function looksLikeMemberRow(el) {
    if (!el || el.nodeType !== 1) return false;
    // Must have some identity: avatar, title, or a JID / phone
    var hasAvatar = !!(el.querySelector("img, [role='img'], [data-testid='avatar']"));
    var hasTitle = titlesIn(el).length > 0;
    var txt = textOf(el);
    if (!txt && !hasAvatar && !hasTitle) return false;
    if (txt && SELECTORS.ignoreRowText.test(txt)) return false;
    // Action rows sometimes have no avatar and very short chrome text
    if (!hasAvatar && !hasTitle && txt.length < 2) return false;
    return hasAvatar || hasTitle || (Utils && Utils.firstLikelyPhoneInText(txt));
  }

  function parseMemberRow(el) {
    var txt = textOf(el);
    if (txt && SELECTORS.ignoreRowText.test(txt)) return null;

    var titles = titlesIn(el);
    var phone = null;
    var source = "not_found";

    // 1) Visible / title text (unsaved contacts usually show "+1 214 …")
    if (Utils) {
      var blobs = titles.concat([txt]);
      for (var i = 0; i < blobs.length; i++) {
        var found = Utils.firstLikelyPhoneInText(blobs[i]);
        if (found) {
          phone = found;
          source = "text";
          break;
        }
      }
    }

    // 2) data-id / JID (saved contacts often hide the number in the label)
    var fromJid = phoneFromJidAttributes(el);
    if (!phone && fromJid) {
      phone = fromJid;
      source = "data-id";
    }

    var name = pickName(titles, txt, phone);
    if (!name && !phone) return null;
    if (!name) name = phone;

    // Drop rows that are clearly UI chrome
    if (name && SELECTORS.ignoreRowText.test(name) && !phone) return null;

    return {
      member_name: name,
      phone_number: phone || "",
      number_source: phone ? source : "not_found",
    };
  }

  function rowKey(member) {
    if (member.phone_number) return "p:" + member.phone_number;
    return "n:" + String(member.member_name || "").toLowerCase();
  }

  function harvestRows(scope, collected) {
    var rows = queryAll(SELECTORS.memberRow, scope);
    // If generic selectors over-matched, filter to plausible member rows
    var used = 0;
    for (var i = 0; i < rows.length; i++) {
      var el = rows[i];
      if (!looksLikeMemberRow(el)) continue;
      // Skip nested matches: prefer the outer row
      var parentIsRow = false;
      for (var p = el.parentElement; p && p !== scope; p = p.parentElement) {
        if (rows.indexOf(p) !== -1) {
          parentIsRow = true;
          break;
        }
      }
      if (parentIsRow) continue;

      var member = parseMemberRow(el);
      if (!member) continue;
      var key = rowKey(member);
      if (!collected.has(key)) {
        collected.set(key, member);
      } else {
        // Upgrade a name-only entry if we later find a number
        var existing = collected.get(key);
        if (!existing.phone_number && member.phone_number) {
          collected.set(key, member);
        } else if (existing.number_source === "not_found" && member.number_source !== "not_found") {
          collected.set(key, member);
        }
      }
      used++;
    }
    return used;
  }

  /* ------------------------------------------------------------------ */
  /* Scrolling the virtualized list                                     */
  /* ------------------------------------------------------------------ */
  async function collectByScrolling(container, collected) {
    if (!container) return;

    container.scrollTop = 0;
    await sleep(SLEEP_MS.settle);
    harvestRows(container, collected);
    reportProgress("Collecting members…", { count: collected.size });

    var stableRounds = 0;
    var lastCount = collected.size;
    var lastScrollTop = -1;

    for (var step = 0; step < MAX_SCROLL_STEPS; step++) {
      var before = container.scrollTop;
      var delta = Math.max(Math.floor(container.clientHeight * 0.75), 100);
      container.scrollTop = before + delta;
      await sleep(SLEEP_MS.afterScroll);

      harvestRows(container, collected);

      if (collected.size !== lastCount) {
        lastCount = collected.size;
        stableRounds = 0;
        if (step % 3 === 0) {
          reportProgress("Collecting members… " + collected.size + " found", { count: collected.size });
        }
      } else {
        stableRounds++;
      }

      if (container.scrollTop === before || container.scrollTop === lastScrollTop) {
        // Reached the bottom (or can't scroll further)
        harvestRows(container, collected);
        break;
      }
      // No new members for several steps and near the bottom
      if (stableRounds >= 6 && container.scrollTop + container.clientHeight >= container.scrollHeight - 8) {
        break;
      }
      lastScrollTop = container.scrollTop;
    }

    // One last pass at the top and bottom in case virtualization dropped edges
    container.scrollTop = 0;
    await sleep(SLEEP_MS.settle);
    harvestRows(container, collected);
    container.scrollTop = container.scrollHeight;
    await sleep(SLEEP_MS.settle);
    harvestRows(container, collected);
  }

  function notOnWhatsApp() {
    return !/web\.whatsapp\.com$/i.test(location.hostname);
  }

  function pageLooksReady() {
    return !!(document.querySelector(SELECTORS.app) || document.querySelector(SELECTORS.main));
  }

  /* ------------------------------------------------------------------ */
  /* Main export                                                        */
  /* ------------------------------------------------------------------ */
  async function runExport() {
    if (notOnWhatsApp()) {
      throw new Error("This tab is not WhatsApp Web. Open https://web.whatsapp.com and try again.");
    }
    if (!Utils) {
      throw new Error("Extension utilities failed to load. Reload the extension and refresh WhatsApp Web.");
    }
    if (!pageLooksReady()) {
      throw new Error("WhatsApp Web is still loading. Wait until your chats appear, then try again.");
    }

    var groupName = getHeaderGroupName();

    reportProgress("Looking for the group info panel…");
    var panel = findGroupInfoPanel();
    if (!panel) {
      throw new Error(
        "The group info panel does not appear to be open. Open the group, click the group name at the top so the member list is visible, then click Export again."
      );
    }

    // Expand "View all" / "N more" when present — the full list is often a new drawer.
    var viewAll = findViewAllControl(panel);
    if (viewAll) {
      reportProgress("Opening the full member list…");
      try {
        viewAll.click();
      } catch (_e) {
        viewAll.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window }));
      }
      await sleep(SLEEP_MS.afterClick);
      var expanded = findGroupInfoPanel() || panel;
      panel = expanded;
    }

    var scrollContainer = findMembersScrollContainer(panel) || panel;
    var collected = new Map();

    reportProgress("Scrolling the member list to load everyone…", { count: 0 });
    await collectByScrolling(scrollContainer, collected);

    // Also harvest from the panel itself in case some rows sit outside the scroller
    harvestRows(panel, collected);

    if (collected.size === 0) {
      throw new Error(
        "No members were found. Confirm this is a group (not a 1:1 chat), open group info so the participants list is visible, and try again. WhatsApp may have changed its page layout — see SELECTORS in content.js."
      );
    }

    var members = [];
    collected.forEach(function (m) {
      members.push({
        group_name: groupName || "",
        member_name: m.member_name,
        phone_number: m.phone_number,
        number_source: m.number_source,
      });
    });

    // Stable-ish order: names with numbers first, then alphabetical
    members.sort(function (a, b) {
      if (!!a.phone_number !== !!b.phone_number) return a.phone_number ? -1 : 1;
      return String(a.member_name).localeCompare(String(b.member_name), undefined, { sensitivity: "base" });
    });

    var withNumbers = members.filter(function (m) { return !!m.phone_number; }).length;

    reportProgress("Found " + members.length + " members (" + withNumbers + " with phone numbers).", {
      count: members.length,
      withNumbers: withNumbers,
    });

    return {
      groupName: groupName || "group",
      members: members,
      total: members.length,
      withNumbers: withNumbers,
    };
  }
})();
