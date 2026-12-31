const vscode = require("vscode");
const assert = require("node:assert/strict");
const path = require("node:path");
const fs = require("node:fs");
exports.run = async function () {
  const ext = vscode.extensions.getExtension("tokenwise-local.tokenwise");
  assert.ok(ext);
  await ext.activate();
  const commands = await vscode.commands.getCommands(true);
  for (const c of [
    "open",
    "ask",
    "fix",
    "explain",
    "suggest",
    "project",
    "inline",
    "reject",
  ])
    assert.ok(commands.includes("tokenwise." + c), c);
  const file = path.join(
    vscode.workspace.workspaceFolders[0].uri.fsPath,
    "demo.py",
  );
  const doc = await vscode.workspace.openTextDocument(file);
  const ed = await vscode.window.showTextDocument(doc);
  ed.selection = new vscode.Selection(0, 0, 1, doc.lineAt(1).text.length);
  const { Panel } = require("../dist/extension.js");
  const receive=Panel.prototype.receive;
  let ready=false;
  Panel.prototype.receive=function(m){
    if(m.type==="ready")ready=true;
    return receive.call(this,m);
  };
  await vscode.commands.executeCommand("tokenwise.explain");
  for(let n=0;n<100&&!ready;n++)await new Promise(resolve=>setTimeout(resolve,100));
  Panel.prototype.receive=receive;
  assert.ok(ready,"Webview script must send ready");
  const sent = [],
    updates = [];
  const api = {
    write: async (p, body) => {
      updates.push({ p, body });
      return { id: 7, name: "Demo", instructions: "", share: false };
    },
    get: async (p) =>
      p === "/api/config"
        ? { provider: "openai", hasKey: false }
        : { tokens: 0, usd: 0 },
    stream: async (body, signal, delta) => {
      sent.push(body);
      delta("def add(a, b):\n    return a + b");
      return {
        id: sent.length,
        model: "fake",
        editorAction: "fix",
        mode: "local",
        reason: "Test",
        cost: 0,
      };
    },
  };
  const panel = new Panel({}, api, { show() {} });
  try {
    await panel.attach("fix", false, ed);
    await panel.receive({ type: "mode", mode: "local" });
    await panel.receive({ type: "send", text: "Fix this" });
    assert.equal(sent[0].editor.code, ed.document.getText(ed.selection));
    assert.equal(sent[0].project_id, 7);
    assert.equal(sent[0].model, "local");
    await panel.receive({
      type: "apply",
      id: 1,
      text: "def add(a, b):\n    return a + b  # edited",
    });
    assert.ok(doc.getText().includes("# edited"));
    assert.equal(updates.at(-1).body.rating, 1);
    assert.ok(updates.at(-1).body.answer.includes("# edited"));
    await panel.attach("fix", true, ed);
    await panel.receive({ type: "send", text: "Fix again" });
    await ed.edit((e) => e.insert(new vscode.Position(0, 0), "# changed\n"));
    await assert.rejects(
      panel.receive({ type: "apply", id: 2, text: "bad" }),
      /changed/,
    );
    assert.ok(doc.getText().startsWith("# changed"));
    await panel.receive({ type: "feedback", id: 2, rating: -1 });
    assert.equal(updates.at(-1).body.rating, -1);
    console.log("TOKENWISE_HOST_OK", vscode.version);
    fs.writeFileSync(
      path.join(path.dirname(file), "result.txt"),
      "OK " + vscode.version,
    );
  } finally {
    panel.dispose();
    await vscode.commands.executeCommand("workbench.action.files.revert");
  }
};
