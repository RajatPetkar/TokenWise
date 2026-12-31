import * as v from "vscode";
import { basename, resolve, sep } from "node:path";
import { existsSync, realpathSync } from "node:fs";
import { Client, Meta, Mode, Project, protectedFile } from "./client";

type Tool = { name: string; path?: string; query?: string; content?: string };
const OMIT = "**/{.git,node_modules,.venv,venv,dist,build,out,coverage}/**,**/.env*,**/*.pem,**/*.key,**/credentials.json";
const within = (root: string, target: string) => target === root || target.startsWith(root + sep);

function safeUri(folder: v.WorkspaceFolder, name: string) {
  const rel = name.replace(/\\/g, "/");
  if (!rel || rel.startsWith("/") || /^[a-zA-Z]:/.test(rel) || rel.split("/").some((part) => !part || part === ".." || part === "."))
    throw Error("Use a relative path inside the open workspace.");
  if (rel.split("/").some((part) => part.startsWith(".") && part !== ".well-known") || protectedFile(basename(rel)))
    throw Error("TokenWise will not read or write hidden or credential files.");
  const root = resolve(folder.uri.fsPath);
  const target = resolve(root, rel);
  if (!within(root, target)) throw Error("That path is outside the workspace.");
  let existing = target;
  while (!existsSync(existing) && existing !== root) existing = resolve(existing, "..");
  if (!within(realpathSync(root), realpathSync(existing)))
    throw Error("Symlinks outside the workspace are blocked.");
  if (existsSync(target) && !within(realpathSync(root), realpathSync(target)))
    throw Error("Symlinks outside the workspace are blocked.");
  return v.Uri.file(target);
}

async function runTool(tool: Tool, folder: v.WorkspaceFolder, signal: AbortSignal, report: (text: string) => void) {
  if (signal.aborted) throw Error("Stopped.");
  const root = resolve(folder.uri.fsPath);
  if (tool.name === "list_files") {
    const base = tool.path ? safeUri(folder, tool.path) : folder.uri;
    const include = tool.query || "**/*";
    const files = await v.workspace.findFiles(new v.RelativePattern(base, include), OMIT, 100);
    return files.map((u) => v.workspace.asRelativePath(u)).join("\n") || "No matching files.";
  }
  if (!tool.path) throw Error("This tool needs a relative path.");
  const uri = safeUri(folder, tool.path);
  if (tool.name === "read_file") {
    if (!existsSync(uri.fsPath)) throw Error("File not found.");
    if (signal.aborted) throw Error("Stopped.");
    const bytes = await v.workspace.fs.readFile(uri);
    if (bytes.includes(0)) throw Error("Binary files cannot be read as source context.");
    return Buffer.from(bytes).toString("utf8").slice(0, 10000);
  }
  if (tool.name === "search_text") {
    if (!tool.query?.trim()) throw Error("Provide a search query.");
    const files = existsSync(uri.fsPath) && (await v.workspace.fs.stat(uri)).type === v.FileType.File
      ? [uri]
      : await v.workspace.findFiles(new v.RelativePattern(uri, "**/*"), OMIT, 180);
    const found: string[] = [];
    for (const file of files) {
      if (signal.aborted) throw Error("Stopped.");
      if (protectedFile(basename(file.fsPath))) continue;
      const bytes = await v.workspace.fs.readFile(file);
      if (bytes.includes(0)) continue;
      const lines = Buffer.from(bytes).toString("utf8").split(/\r?\n/);
      lines.forEach((line, i) => {
        if (line.toLowerCase().includes(tool.query!.toLowerCase()) && found.length < 40)
          found.push(`${v.workspace.asRelativePath(file)}:${i + 1}: ${line.slice(0, 300)}`);
      });
      if (found.length >= 40) break;
    }
    return found.join("\n") || "No matches.";
  }
  if (tool.name === "create_file" || tool.name === "edit_file") {
    if (tool.content == null || tool.content.length > 24000) throw Error("File content is missing or exceeds 24,000 characters.");
    if (tool.name === "edit_file" && !existsSync(uri.fsPath)) throw Error("File to edit does not exist.");
    if (tool.name === "create_file" && existsSync(uri.fsPath)) throw Error("File already exists. Use edit_file.");
    if (signal.aborted) throw Error("Stopped.");
    const isEdit = tool.name === "edit_file";
    const doc = isEdit ? await v.workspace.openTextDocument(uri) : undefined;
    const version = doc?.version;
    if (doc) {
      const proposed = await v.workspace.openTextDocument({ language: doc.languageId, content: tool.content });
      await v.commands.executeCommand("vscode.diff", doc.uri, proposed.uri, "TokenWise proposed edit · " + tool.path);
    } else {
      const proposed = await v.workspace.openTextDocument({ language: "plaintext", content: tool.content });
      await v.window.showTextDocument(proposed, { preview: true });
    }
    const choice = await v.window.showWarningMessage(
      `${isEdit ? "Apply proposed edit to" : "Create"} ${tool.path}? Review the open editor or diff first.`,
      { modal: true },
      isEdit ? "Apply edit" : "Create file",
    );
    if (signal.aborted || choice !== (isEdit ? "Apply edit" : "Create file")) return "User declined this write.";
    if (isEdit) {
      const current = await v.workspace.openTextDocument(uri);
      if (current.version !== version) throw Error("The file changed during review. Ask the agent to read it again.");
      const edit = new v.WorkspaceEdit();
      edit.replace(uri, new v.Range(current.positionAt(0), current.positionAt(current.getText().length)), tool.content);
      if (!(await v.workspace.applyEdit(edit))) throw Error("Editor refused the edit.");
      await v.window.showTextDocument(uri);
    } else {
      if (existsSync(uri.fsPath)) throw Error("The file appeared during review. No data was overwritten.");
      const parent = resolve(uri.fsPath, "..");
      if (!within(root, parent)) throw Error("Target is outside the workspace.");
      await v.workspace.fs.createDirectory(v.Uri.file(parent));
      await v.workspace.fs.writeFile(uri, Buffer.from(tool.content, "utf8"));
      await v.window.showTextDocument(uri);
    }
    report(`${isEdit ? "Updated" : "Created"} ${tool.path}.`);
    return `${isEdit ? "Edit applied" : "File created"}: ${tool.path}`;
  }
  throw Error("Unsupported workspace action.");
}

export async function runWorkspaceAgent(
  api: Client, mode: Mode, project: Project, prompt: string, signal: AbortSignal,
  allowCloud: boolean, report: (text: string) => void,
) : Promise<{ final: string; context: string; meta: Meta }> {
  const folder = v.workspace.workspaceFolders?.[0];
  if (!folder || folder.uri.scheme !== "file") throw Error("Open a local workspace folder first.");
  const instructions = `You are TokenWise Agent working in a local project. You can request tools only by outputting a line in exactly this format: <tokenwise-tool>{"name":"read_file","path":"relative/path"}</tokenwise-tool>. Available tools are list_files(path?,query?), read_file(path), search_text(path?,query), create_file(path,content), edit_file(path,content). Paths are relative to the workspace. Never request secrets, hidden files, binaries, commands, network, or actions outside the workspace. Read files before editing. Ask for only a few relevant files. For writes, return a complete proposed file in the tool call. The user will review a diff and confirm every write. After tool results, continue reasoning and request more tools only when needed. When done, answer normally without a tool tag. Keep the final answer concise. Project instructions: ${project.instructions || "None"}`;
  const messages: { role: "system" | "user" | "assistant"; content: string }[] = [
    { role: "system", content: instructions },
    { role: "user", content: prompt },
  ];
  let final = "";
  let finalMeta: Meta | undefined;
  for (let round = 0; round < 8; round++) {
    if (signal.aborted) throw Error("Stopped.");
    const config = await api.get<any>("/api/config");
    const content: string[] = [];
    const meta = await api.stream({
      model: mode,
      project_id: project.id,
      stream: true,
      messages,
      expected_provider: config.provider,
      use_memory: false,
      allow_cloud: allowCloud,
    }, signal, (part) => content.push(part));
    const answer = content.join("");
    const calls = [...answer.matchAll(/<tokenwise-tool>([\s\S]*?)<\/tokenwise-tool>/g)];
    if (!calls.length) { final = answer; finalMeta = meta; break; }
    messages.push({ role: "assistant", content: answer });
    for (const match of calls.slice(0, 4)) {
      let tool: Tool;
      try { tool = JSON.parse(match[1]); }
      catch { messages.push({ role: "user", content: "Tool error: invalid JSON. Use the documented tool format." }); continue; }
      report(`Agent requested ${tool.name}${tool.path ? " · " + tool.path : ""}`);
      try {
        const result = await runTool(tool, folder, signal, report);
        messages.push({ role: "user", content: `Tool result for ${tool.name}:\n${result}` });
      } catch (err) {
        messages.push({ role: "user", content: `Tool error for ${tool.name}: ${err instanceof Error ? err.message : String(err)}` });
      }
    }
  }
  if (!final) throw Error("Agent reached its 8-step limit. Ask a narrower question or continue in chat.");
  const context = messages.slice(2).map((m) => `${m.role.toUpperCase()}\n${m.content}`).join("\n\n");
  if (!finalMeta) throw Error("Agent did not return a final model response.");
  return { final, context: context.slice(-24000), meta: finalMeta };
}
