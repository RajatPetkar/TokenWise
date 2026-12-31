# TokenWise for VS Code and Cursor

Open a trusted local folder with the TokenWise backend running on the same computer. Install `tokenwise.vsix` with **Extensions → Install from VSIX…**. Select the TokenWise icon or run **TokenWise: Open Chat**. The extension uses its own chat and inline provider. It does not replace native Cursor or Copilot features.

## Workflow

- Ask a question or use **Ctrl+Alt+W** (Cmd+Alt+W on macOS) on selected text. Right-click a selection to explain or fix it. **+ File** attaches the active file. **+ Folder** lets you select workspace files as read-only context. Attachments are limited to 24,000 characters.
- Choose Auto, Local or Cloud. Preview Auto before sending. A native confirmation is required for any chat that could reach a configured cloud provider. **Use Local** keeps that request local. A cloud fallback includes the attached code and the conversation. The API keys stay in the backend.
- Review the replacement and edit it before choosing **Apply edit**. TokenWise refuses stale edits. Applying changes the editor buffer as one undoable operation. **Create file** asks for a workspace path and confirms before writing generated code. TokenWise never runs generated code. **Helpful** and **Reject** send feedback.
- **Ask cloud instead** on a local answer retries with the configured cloud model after a confirmation. The original editor context is included when it is still available in the current session.
- Turn **Agent** on to let TokenWise list, search and read source files in the open workspace. It can propose creating or editing a workspace file. Every write opens a preview and waits for your confirmation. It cannot run shell commands or access files outside the workspace.
- The nearest Git root inside the open folder identifies a project. Without Git the workspace folder is used. A folder name and a fingerprint of its URI identify the checkout. The first request links a separate project. Use **TokenWise: Link Project** to select an existing one. **Instructions** edits project conventions. **History** opens saved conversations in Local. Start a new chat when switching repositories.
- **TokenWise: Suggest Code Here** (Ctrl+Alt+Space or Cmd+Alt+Space) asks Ollama for an inline insertion. Enable automatic local suggestions in the sidebar if desired. With editor inline suggestions enabled, Tab accepts a visible suggestion and Escape dismisses it. Other extensions or keymaps may change these bindings.
- Inline requests use up to 1,400 preceding and 400 following characters. The server does not save inline source or count speculative suggestions as savings. The sidebar shows explicit acceptances, dismissals and edits overlapping an accepted suggestion within 30 seconds. Feedback tracking follows the Memory switch. The status bar shows global chat savings from TokenWise. A star marks partial token counts.

## Data and scope

The extension only connects to 127.0.0.1 on port 8000 or the machine setting `tokenwise.port`. Use the server with trusted local users only. Do not expose the server publicly. Common credential files are excluded. Review source before sending, since filters cannot recognize every secret.

The server saves chat text and model replies. An attachment is sent for that request only. A reply or an approved edit can itself contain code and may be reused as memory. Project instructions stay local unless you enable cloud sharing. Automatic inline suggestions are off by default.

## Build

With Node and npm installed, run `npm ci`, `npm test` and `npm run package` from this folder. The extension has no production npm dependencies. The VSIX contains compiled JavaScript and local assets. The optional host test in `tests/host.cjs` requires a disposable workspace with a two-line demo.py file.

