"use strict";

const WA_ORIGIN = "https://web.whatsapp.com";

const exportBtn = document.getElementById("exportBtn");
const statusEl = document.getElementById("status");

function setStatus(text, kind) {
  statusEl.textContent = text;
  statusEl.classList.remove("is-error", "is-ok", "is-busy");
  if (kind) statusEl.classList.add("is-" + kind);
}

function isWhatsAppUrl(url) {
  if (!url) return false;
  try {
    const u = new URL(url);
    return u.origin === WA_ORIGIN;
  } catch (_e) {
    return false;
  }
}

async function getActiveTab() {
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  return tabs && tabs[0] ? tabs[0] : null;
}

async function pingOrInject(tabId) {
  try {
    const res = await chrome.tabs.sendMessage(tabId, { type: "WA_EXPORT_PING" });
    if (res && res.ok) return;
  } catch (_e) {
    // Content script may not be injected yet (page was open before install).
  }
  await chrome.scripting.executeScript({
    target: { tabId: tabId },
    files: ["export-utils.js", "content.js"],
  });
}

function downloadCsv(filename, csvText) {
  const blob = new Blob([csvText], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);

  function fallbackAnchor() {
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.rel = "noopener";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () {
      URL.revokeObjectURL(url);
    }, 2000);
  }

  if (!chrome.downloads || !chrome.downloads.download) {
    fallbackAnchor();
    return Promise.resolve();
  }

  return new Promise(function (resolve, reject) {
    chrome.downloads.download(
      {
        url: url,
        filename: filename,
        saveAs: true,
        conflictAction: "uniquify",
      },
      function (downloadId) {
        const err = chrome.runtime.lastError;
        if (err || downloadId == null) {
          try {
            fallbackAnchor();
            resolve();
          } catch (e) {
            URL.revokeObjectURL(url);
            reject(e || err);
          }
          return;
        }
        setTimeout(function () {
          URL.revokeObjectURL(url);
        }, 15000);
        resolve(downloadId);
      }
    );
  });
}

function onProgress(msg) {
  if (!msg || msg.type !== "WA_EXPORT_PROGRESS") return;
  const parts = [msg.message || "Working…"];
  if (typeof msg.count === "number") {
    // message often already includes the count; leave as-is if so
  }
  setStatus(parts.join(" "), "busy");
}

chrome.runtime.onMessage.addListener(onProgress);

exportBtn.addEventListener("click", function () {
  runExport().catch(function (err) {
    setStatus(err && err.message ? err.message : String(err), "error");
    exportBtn.disabled = false;
  });
});

async function runExport() {
  const Utils = window.WaExportUtils;
  if (!Utils) {
    setStatus("Extension utilities failed to load. Reload the extension.", "error");
    return;
  }

  exportBtn.disabled = true;
  setStatus("Checking the current tab…", "busy");

  const tab = await getActiveTab();
  if (!tab || !tab.id) {
    throw new Error("Could not find the active tab. Open WhatsApp Web and try again.");
  }
  if (!isWhatsAppUrl(tab.url)) {
    throw new Error(
      "The active tab is not WhatsApp Web. Open https://web.whatsapp.com, sign in, open a group, then try again."
    );
  }

  setStatus("Connecting to the WhatsApp Web tab…", "busy");
  try {
    await pingOrInject(tab.id);
  } catch (err) {
    throw new Error(
      "Could not reach WhatsApp Web in this tab. Refresh https://web.whatsapp.com, wait for it to finish loading, and try again. (" +
        ((err && err.message) || err) +
        ")"
    );
  }

  setStatus("Reading the group member list…", "busy");
  let response;
  try {
    response = await chrome.tabs.sendMessage(tab.id, { type: "WA_EXPORT_RUN" });
  } catch (err) {
    throw new Error(
      "The page script did not respond. Refresh WhatsApp Web, open the group info panel, and try again. (" +
        ((err && err.message) || err) +
        ")"
    );
  }

  if (!response || !response.ok) {
    throw new Error((response && response.error) || "Export failed for an unknown reason.");
  }

  const result = response.result || {};
  const members = result.members || [];
  if (!members.length) {
    throw new Error("No members were returned. Open the group info panel so the member list is visible.");
  }

  const csv = Utils.buildCsv(members);
  const filename = Utils.buildFilename(result.groupName || "group", new Date());

  setStatus("Saving " + filename + "…", "busy");
  await downloadCsv(filename, csv);

  const missing = members.length - (result.withNumbers || 0);
  let summary =
    "Exported " +
    members.length +
    " member" +
    (members.length === 1 ? "" : "s") +
    " from “" +
    (result.groupName || "group") +
    "”. " +
    (result.withNumbers || 0) +
    " with a phone number";
  if (missing > 0) {
    summary +=
      ", " +
      missing +
      " without (saved contacts often hide the number; those rows are still in the CSV with number_source=not_found)";
  }
  summary += ". File: " + filename;
  setStatus(summary, "ok");
  exportBtn.disabled = false;
}
