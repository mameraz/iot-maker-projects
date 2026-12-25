#!/usr/bin/env node
"use strict";

/**
 * Unit-ish tests for phone regex / normalization and the CSV builder.
 * These do not talk to WhatsApp Web.
 */

const assert = require("assert");
const path = require("path");
const utils = require(path.join(__dirname, "..", "export-utils.js"));

let passed = 0;
function check(name, fn) {
  fn();
  passed += 1;
  console.log("  ok  " + name);
}

console.log("Phone extraction & normalization");

check("matches an international number with spaces", function () {
  const found = utils.extractPhoneCandidates("Call +1 214 555 0123 please");
  assert.ok(found.some(function (m) { return m.includes("214"); }));
  assert.strictEqual(utils.normalizePhone("+1 214 555 0123"), "+12145550123");
  assert.strictEqual(utils.firstLikelyPhoneInText("Call +1 214 555 0123 please"), "+12145550123");
});

check("matches parentheses and dashes", function () {
  assert.strictEqual(utils.normalizePhone("(214) 555-0123"), "+2145550123");
  assert.ok(utils.isLikelyPhone(utils.normalizePhone("(214) 555-0123")));
});

check("matches dotted numbers and a leading plus", function () {
  assert.strictEqual(utils.normalizePhone("+52.81.1234.5678"), "+528112345678");
});

check("treats 00 international prefix as +", function () {
  assert.strictEqual(utils.normalizePhone("00 44 20 7946 0958"), "+442079460958");
});

check("strips leftover punctuation", function () {
  assert.strictEqual(utils.normalizePhone("+1 (214) 555-0123."), "+12145550123");
});

check("rejects empty or non-numeric input", function () {
  assert.strictEqual(utils.normalizePhone(""), "");
  assert.strictEqual(utils.normalizePhone("   "), "");
  assert.strictEqual(utils.normalizePhone("not a number"), "");
  assert.strictEqual(utils.firstLikelyPhoneInText("hello world"), null);
});

check("isLikelyPhone enforces E.164 length", function () {
  assert.strictEqual(utils.isLikelyPhone("+123"), false);
  assert.strictEqual(utils.isLikelyPhone("+123456"), false);
  assert.strictEqual(utils.isLikelyPhone("+1234567"), true);
  assert.strictEqual(utils.isLikelyPhone("+" + "1".repeat(15)), true);
  assert.strictEqual(utils.isLikelyPhone("+" + "1".repeat(16)), false);
});

console.log("JID / data-id parsing");

check("parses a bare @c.us JID", function () {
  assert.strictEqual(utils.parseJidNumber("12145550123@c.us"), "+12145550123");
});

check("parses a JID buried in a data-id string", function () {
  assert.strictEqual(utils.parseJidNumber("true_12145550123@c.us_false"), "+12145550123");
  assert.strictEqual(utils.parseJidNumber("12145550123@c.us_528112345678@c.us"), "+12145550123");
});

check("ignores @lid identifiers (they are not phone numbers)", function () {
  assert.strictEqual(utils.parseJidNumber("123456789012345@lid"), null);
  assert.strictEqual(utils.parseJidNumber("abc@g.us"), null);
});

check("ignores too-short or too-long digit runs in a JID", function () {
  assert.strictEqual(utils.parseJidNumber("123456@c.us"), null);
  assert.strictEqual(utils.parseJidNumber("1234567890123456@c.us"), null);
});

console.log("CSV builder");

check("writes a UTF-8 BOM and header", function () {
  const csv = utils.buildCsv([]);
  assert.strictEqual(csv.charCodeAt(0), 0xfeff);
  assert.ok(csv.indexOf("group_name,member_name,phone_number,number_source") !== -1);
});

check("quotes commas, quotes, and newlines (RFC-style)", function () {
  const csv = utils.buildCsv([
    {
      group_name: "Family, TX",
      member_name: 'Juan "Apodaca"',
      phone_number: "+12145550123",
      number_source: "text",
    },
    {
      group_name: "Line\nBreaks",
      member_name: "Ana",
      phone_number: "",
      number_source: "not_found",
    },
  ]);
  assert.ok(csv.indexOf('"Family, TX"') !== -1, "comma field should be quoted");
  assert.ok(csv.indexOf('"Juan ""Apodaca"""') !== -1, "embedded quotes should be doubled");
  assert.ok(csv.indexOf('"Line\nBreaks"') !== -1, "newline field should be quoted");
  assert.ok(csv.indexOf(",Ana,") !== -1);
  // Rows with no number still export the name and a blank phone column
  assert.ok(/,Ana,,not_found/.test(csv.replace(/\r\n/g, "\n")), "blank phone should stay empty between commas");
});

check("uses CRLF record separators after the BOM", function () {
  const csv = utils.buildCsv([
    { group_name: "G", member_name: "A", phone_number: "+1", number_source: "text" },
  ]);
  const body = csv.slice(1); // drop BOM
  assert.ok(body.indexOf("\r\n") !== -1);
  assert.ok(!/(?<!\r)\n/.test(body), "should not have bare LF");
});

check("escapes a single field", function () {
  assert.strictEqual(utils.escapeCsvField("plain"), "plain");
  assert.strictEqual(utils.escapeCsvField("a,b"), '"a,b"');
  assert.strictEqual(utils.escapeCsvField('say "hi"'), '"say ""hi"""');
  assert.strictEqual(utils.escapeCsvField(null), "");
});

console.log("Filenames");

check("builds a dated, sanitized filename", function () {
  const when = new Date(2026, 11, 3); // Dec 3, 2026 local
  assert.strictEqual(
    utils.buildFilename("Family Reunion / Dallas", when),
    "whatsapp-group-Family-Reunion-Dallas-2026-12-03.csv"
  );
});

check("falls back when the group name is empty or symbol-only", function () {
  const when = new Date(2026, 0, 9);
  assert.strictEqual(utils.buildFilename("", when), "whatsapp-group-group-2026-01-09.csv");
  assert.strictEqual(utils.buildFilename("///", when), "whatsapp-group-group-2026-01-09.csv");
});

console.log("\n" + passed + " checks passed.");
