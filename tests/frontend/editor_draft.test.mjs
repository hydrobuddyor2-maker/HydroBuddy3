import assert from "node:assert/strict";
import test from "node:test";
import { editorNumberDraft, editorNumberText } from "../../frontend/app/editor.js";

test("fertilizer editor redraw preserves invalid text rather than displaying absence", () => {
  for (const raw of ["0x10", "۱۲٫۳٫۴", "bad", "Infinity"]) {
    assert.equal(editorNumberDraft(raw, 100), raw);
    assert.equal(editorNumberText(editorNumberDraft(raw, 100), 100), raw);
    assert.equal(Number.isFinite(editorNumberDraft(raw)), false);
  }
  assert.equal(editorNumberDraft(""), null);
  assert.equal(editorNumberText(null), "");
  assert.equal(editorNumberDraft("۰"), 0);
  assert.equal(editorNumberText(0), "0");
  assert.equal(editorNumberDraft("۱۲٫۵", 100), 0.125);
  assert.equal(editorNumberText(0.125, 100), "12.5");
});
