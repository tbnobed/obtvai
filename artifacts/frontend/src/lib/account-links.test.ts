import assert from "node:assert/strict";
import { test } from "node:test";
import { usernameError, passwordError, tokenFromHash, stripHash, apiError, isValidEmail, utf8Bytes } from "./account-links.ts";

test("username rules", () => {
  assert.equal(usernameError("ab"), "3–64 characters: letters, numbers, dot, underscore or hyphen");
  assert.equal(usernameError("Jane.Doe_1-x"), null);
  assert.notEqual(usernameError("bad name"), null);
  assert.notEqual(usernameError("é".repeat(4)), null);
  assert.equal(usernameError("a".repeat(64)), null);
  assert.notEqual(usernameError("a".repeat(65)), null);
});

test("password rules: 12+ chars, <=72 utf8 bytes, confirmation", () => {
  assert.notEqual(passwordError("short", "short"), null);
  assert.equal(passwordError("twelve-chars", "twelve-chars"), null);
  assert.equal(passwordError("twelve-chars", "nope"), "Passwords don't match");
  const multi = "é".repeat(37); // 74 bytes
  assert.equal(utf8Bytes(multi), 74);
  assert.match(passwordError(multi, multi) ?? "", /maximum 72 bytes/);
  assert.equal(passwordError("a".repeat(72), "a".repeat(72)), null);
  const emoji = "\u{1F600}".repeat(11); // 11 code points, 22 UTF-16 units
  assert.match(passwordError(emoji, emoji) ?? "", /at least 12/);
  const emoji12 = "\u{1F600}".repeat(12); // 48 bytes
  assert.equal(passwordError(emoji12, emoji12), null);
});

test("token fragment parsing and stripping", () => {
  assert.equal(tokenFromHash("#token=abc.DEF-1"), "abc.DEF-1");
  assert.equal(tokenFromHash(""), null);
  assert.equal(tokenFromHash("#other=1"), null);
  assert.equal(stripHash("https://x.test/app/reset-password#token=s3cret"), "https://x.test/app/reset-password");
  assert.equal(stripHash("https://x.test/a"), "https://x.test/a");
});

test("error mapping prefers FastAPI detail", () => {
  assert.equal(apiError({ status: 400, data: { detail: "Link already used" } }), "Link already used");
  assert.match(apiError({ status: 410 }), /expired/);
  assert.match(apiError({ status: 503 }), /no message was sent/);
  assert.equal(apiError(null, "x"), "x");
  assert.equal(isValidEmail("a@b.co"), true);
  assert.equal(isValidEmail("nope"), false);
});

test("invitation controls by status", async () => {
  const { invitationActions } = await import("./account-links.ts");
  assert.deepEqual(invitationActions("pending"), { canResend: true, canRevoke: true });
  assert.deepEqual(invitationActions("failed"), { canResend: true, canRevoke: true });
  assert.deepEqual(invitationActions("expired"), { canResend: true, canRevoke: true });
  assert.deepEqual(invitationActions("used"), { canResend: false, canRevoke: false });
  assert.deepEqual(invitationActions("revoked"), { canResend: false, canRevoke: false });
});
