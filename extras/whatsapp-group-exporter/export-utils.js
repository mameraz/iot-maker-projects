/**
 * Shared helpers for the WhatsApp Group Member Exporter.
 * Works in the Chrome extension (content script + popup) and in Node tests.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.WaExportUtils = factory();
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  // International-ish phone written as text, e.g. "+1 214 555 0123", "(214) 555-0123".
  // Intentionally loose: WhatsApp may insert spaces, dashes, dots, or parentheses.
  const PHONE_CANDIDATE_RE = /\+?\d[\d\s().\-]{6,}\d/g;

  // WhatsApp JID on many row elements: "12145550123@c.us" (digits are the number).
  const CUS_JID_RE = /(?:^|[^\d])(\d{7,15})@c\.us/i;

  function extractPhoneCandidates(text) {
    if (text == null) return [];
    const matches = String(text).match(PHONE_CANDIDATE_RE);
    return matches ? matches.map(function (m) { return m.trim(); }) : [];
  }

  /**
   * Normalize a captured phone string to an E.164-like value: leading '+' and digits only.
   * Does not invent a country code if one is missing; it only prefixes '+'.
   */
  function normalizePhone(raw) {
    if (raw == null) return "";
    var s = String(raw).trim();
    if (!s) return "";
    var hasPlus = s.charAt(0) === "+";
    var hadIntlPrefix = /^(?:\+|00)/.test(s.replace(/\s/g, ""));
    var digits = s.replace(/\D/g, "");
    if (!digits) return "";
    // "00 1 214 ..." international prefix → drop 00 and treat as +digits
    if (!hasPlus && digits.indexOf("00") === 0 && digits.length > 8) {
      digits = digits.slice(2);
      return "+" + digits;
    }
    if (hasPlus || hadIntlPrefix || digits.length >= 7) {
      return "+" + digits;
    }
    return digits;
  }

  function isLikelyPhone(value) {
    var digits = String(value || "").replace(/\D/g, "");
    // E.164: 7–15 digits (ITU-T). Short leftovers are probably not numbers.
    return digits.length >= 7 && digits.length <= 15;
  }

  /**
   * Pull a phone from a WhatsApp data-id / JID string such as
   * "12145550123@c.us" or "true_12145550123@c.us_false".
   * "@lid" identifiers are deliberately ignored — they are not phone numbers.
   */
  function parseJidNumber(value) {
    if (value == null) return null;
    var m = String(value).match(CUS_JID_RE);
    if (!m) return null;
    var normalized = normalizePhone("+" + m[1]);
    return isLikelyPhone(normalized) ? normalized : null;
  }

  function firstLikelyPhoneInText(text) {
    var candidates = extractPhoneCandidates(text);
    for (var i = 0; i < candidates.length; i++) {
      var n = normalizePhone(candidates[i]);
      if (isLikelyPhone(n)) return n;
    }
    return null;
  }

  function escapeCsvField(value) {
    var s = value == null ? "" : String(value);
    if (/[",\r\n]/.test(s)) {
      return '"' + s.replace(/"/g, '""') + '"';
    }
    return s;
  }

  var DEFAULT_COLUMNS = ["group_name", "member_name", "phone_number", "number_source"];

  /**
   * Build a UTF-8 CSV string with BOM, CRLF line endings, and RFC-style quoting.
   * @param {Array<Object>} rows
   * @param {string[]} [columns]
   */
  function buildCsv(rows, columns) {
    var cols = columns || DEFAULT_COLUMNS;
    var lines = [cols.join(",")];
    var list = rows || [];
    for (var i = 0; i < list.length; i++) {
      var row = list[i] || {};
      lines.push(
        cols
          .map(function (c) {
            return escapeCsvField(row[c]);
          })
          .join(",")
      );
    }
    return "\uFEFF" + lines.join("\r\n") + "\r\n";
  }

  function sanitizeFilenamePart(name) {
    var s = String(name || "group")
      .normalize("NFKD")
      .replace(/[^\w\s.-]+/g, "")
      .replace(/\s+/g, "-")
      .replace(/-+/g, "-")
      .replace(/^-|-$/g, "")
      .slice(0, 60);
    return s || "group";
  }

  /**
   * @param {string} groupName
   * @param {Date|string|number} [date]
   */
  function buildFilename(groupName, date) {
    var d = date instanceof Date ? date : date ? new Date(date) : new Date();
    if (isNaN(d.getTime())) d = new Date();
    var yyyy = d.getFullYear();
    var mm = String(d.getMonth() + 1).padStart(2, "0");
    var dd = String(d.getDate()).padStart(2, "0");
    return "whatsapp-group-" + sanitizeFilenamePart(groupName) + "-" + yyyy + "-" + mm + "-" + dd + ".csv";
  }

  return {
    PHONE_CANDIDATE_RE: PHONE_CANDIDATE_RE,
    CUS_JID_RE: CUS_JID_RE,
    DEFAULT_COLUMNS: DEFAULT_COLUMNS,
    extractPhoneCandidates: extractPhoneCandidates,
    normalizePhone: normalizePhone,
    isLikelyPhone: isLikelyPhone,
    parseJidNumber: parseJidNumber,
    firstLikelyPhoneInText: firstLikelyPhoneInText,
    escapeCsvField: escapeCsvField,
    buildCsv: buildCsv,
    sanitizeFilenamePart: sanitizeFilenamePart,
    buildFilename: buildFilename,
  };
});
