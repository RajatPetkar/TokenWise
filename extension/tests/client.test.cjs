const { test } = require("node:test");
const assert = require("node:assert/strict");
const {
  consume,
  protectedFile,
  saved,
  replacement,
  inlineWindow,
} = require("../dist/client");
function stream(data) {
  const bytes = new TextEncoder().encode(data);
  return new ReadableStream({
    start(c) {
      for (const b of bytes) c.enqueue(Uint8Array.of(b));
      c.close();
    },
  });
}
test("streams split UTF-8 and keeps final metadata", async () => {
  let answer = "";
  const meta = await consume(
    stream(
      'data: {"choices":[{"delta":{"content":"✓x"}}]}\r\n\r\ndata: {"tokenwise":{"id":8}}\n\ndata: [DONE]\n\n',
    ),
    (s) => (answer += s),
  );
  assert.equal(answer, "✓x");
  assert.equal(meta.id, 8);
});
test("missing finish or errors cannot be applied as replies", async () => {
  await assert.rejects(
    consume(stream('data: {"tokenwise":{"id":1}}\n'), () => {}),
    /Incomplete/,
  );
  await assert.rejects(
    consume(stream('data: {"error":{"message":"Disconnected"}}\n'), () => {}),
    /Disconnected/,
  );
});
test("one replacement only", () => {
  assert.equal(replacement("Fixed\n```python\nprint(1)\n```"), "print(1)");
  assert.equal(replacement("```py\nx\n```\n```py\ny\n```"), "");
  assert.equal(replacement("plain text"), "plain text");
});
test("savings never invent money", () => {
  assert.equal(saved({ usd: null, tokens: null }), "—");
  assert.equal(saved({ usd: 0, tokens: 35, unpriced: 1 }), "35 tokens");
  assert.equal(saved({ usd: 0.1, tokens: 30 }), "$0.10");
});
test("filters credential filenames and bounds source", () => {
  for (const name of [
    ".env",
    ".env.local",
    ".npmrc",
    "server.pem",
    "id_rsa",
    "app.p12",
  ])
    assert.ok(protectedFile(name));
  assert.equal(protectedFile("routes.ts"), false);
  const w = inlineWindow("a".repeat(4000), "b".repeat(500));
  assert.equal(w.prefix.length, 1400);
  assert.equal(w.suffix.length, 400);
});
