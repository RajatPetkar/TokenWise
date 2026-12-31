import * as v from "vscode";
import { basename } from "node:path";
import { Client, inlineWindow, protectedFile, Suggestion } from "./client";

type RecordInfo = {
  id: string;
  model: string;
  language: string;
  project_id: number;
  uri: string;
  offset: number;
  text: string;
};
export function installInline(
  ctx: v.ExtensionContext,
  api: Client,
  project: (d: v.TextDocument) => Promise<number>,
  refresh: () => void,
) {
  const enabled = () =>
    !!v.workspace.getConfiguration("tokenwise").get("inlineSuggestions");
  let active: RecordInfo | undefined, accepted: RecordInfo | undefined;
  let forced: string | undefined,
    last = 0;
  let flight: AbortController | undefined;
  function setActive(r?: RecordInfo) {
    active = r;
    void v.commands.executeCommand(
      "setContext",
      "tokenwise.suggestionActive",
      !!r,
    );
  }
  async function track(
    r: RecordInfo,
    outcome: "accepted" | "edited" | "rejected",
  ) {
    const { id, model, language, project_id } = r;
    try {
      await api.write("/api/editor/outcome", {
        id,
        model,
        language,
        project_id,
        outcome,
      });
      refresh();
    } catch {
      void v.window.showWarningMessage(
        "TokenWise could not record inline feedback.",
      );
    }
  }
  const command = (name: string, fn: (...args: any[]) => any) =>
    ctx.subscriptions.push(v.commands.registerCommand("tokenwise." + name, fn));
  command("inline", async () => {
    await v.workspace
      .getConfiguration("tokenwise")
      .update("inlineSuggestions", !enabled(), v.ConfigurationTarget.Global);
    if (!enabled()) {
      flight?.abort();
      setActive();
    }
    refresh();
    void v.window.showInformationMessage(
      "TokenWise automatic local suggestions " +
        (enabled() ? "enabled." : "disabled."),
    );
  });
  command("suggest", async () => {
    const ed = v.window.activeTextEditor;
    if (
      !ed ||
      ed.document.uri.scheme !== "file" ||
      protectedFile(basename(ed.document.fileName))
    ) {
      return v.window.showInformationMessage(
        "Open a regular source file to request a suggestion.",
      );
    }
    forced = ed.document.uri.toString();
    await v.commands.executeCommand("editor.action.inlineSuggest.trigger");
  });
  command("accepted", (r: RecordInfo) => {
    setActive();
    accepted = r;
    void track(r, "accepted");
    setTimeout(() => {
      if (accepted === r) accepted = undefined;
    }, 30000);
  });
  command("reject", () => {
    const r = active;
    setActive();
    if (r && v.window.activeTextEditor?.document.uri.toString() === r.uri)
      void track(r, "rejected");
    void v.commands.executeCommand("editor.action.inlineSuggest.hide");
  });
  ctx.subscriptions.push(
    v.window.onDidChangeActiveTextEditor(() => {
      setActive();
      accepted = undefined;
      flight?.abort();
    }),
    v.workspace.onDidChangeTextDocument((e) => {
      const uri = e.document.uri.toString();
      if (active?.uri === uri) setActive();
      const r = accepted;
      if (!r || r.uri !== uri) return;
      // Count only an actual change overlapping the accepted span. Typing after it is neutral.
      if (
        e.contentChanges.some(
          (x) =>
            x.rangeOffset < r.offset + r.text.length &&
            x.rangeOffset + x.rangeLength >= r.offset,
        )
      ) {
        accepted = undefined;
        void track(r, "edited");
      } else if (e.contentChanges.some((x) => x.rangeOffset < r.offset))
        accepted = undefined;
    }),
    v.languages.registerInlineCompletionItemProvider(
      { scheme: "file" },
      {
        async provideInlineCompletionItems(doc, pos, _context, token) {
          const uri = doc.uri.toString(),
            manual = forced === uri;
          forced = undefined;
          if (!manual && !enabled()) return [];
          if (
            protectedFile(basename(doc.fileName)) ||
            (doc.languageId === "plaintext" && !manual)
          )
            return [];
          const offset = doc.offsetAt(pos),
            version = doc.version;
          if (!offset) return [];
          const { prefix, suffix } = inlineWindow(
            doc.getText(
              new v.Range(doc.positionAt(Math.max(offset - 1400, 0)), pos),
            ),
            doc.getText(new v.Range(pos, doc.positionAt(offset + 400))),
          );
          if (
            !prefix.trim() ||
            (!manual && doc.lineAt(pos.line).text.slice(pos.character).trim())
          )
            return [];
          flight?.abort();
          const ctl = new AbortController();
          flight = ctl;
          const disposable = token.onCancellationRequested(() => ctl.abort());
          try {
            if (!manual)
              await new Promise((resolve) => setTimeout(resolve, 450));
            if (
              token.isCancellationRequested ||
              ctl.signal.aborted ||
              doc.version !== version
            )
              return [];
            if (!manual && Date.now() - last < 850) return [];
            const project_id = await project(doc);
            if (ctl.signal.aborted) return [];
            last = Date.now();
            const result = await api.write<Suggestion>(
              "/api/editor/inline",
              { project_id, language: doc.languageId, prefix, suffix },
              "POST",
              ctl.signal,
            );
            if (!result.text || ctl.signal.aborted || doc.version !== version)
              return [];
            const r = {
              ...result,
              uri,
              offset,
              language: doc.languageId,
              project_id,
            };
            setActive(r);
            return [
              new v.InlineCompletionItem(result.text, new v.Range(pos, pos), {
                command: "tokenwise.accepted",
                title: "Accept local completion",
                arguments: [r],
              }),
            ];
          } catch (err) {
            if (manual && !ctl.signal.aborted)
              void v.window.showWarningMessage((err as Error).message);
            return [];
          } finally {
            disposable.dispose();
            if (flight === ctl) flight = undefined;
          }
        },
      },
    ),
    {
      dispose() {
        flight?.abort();
      },
    },
  );
}
