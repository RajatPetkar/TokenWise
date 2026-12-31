# TokenWise

TokenWise is a single-user chat app for a trusted local machine. The FastAPI server serves the built React UI and a text chat API. Keep it bound to loopback. There is no login or API authentication. Chat data is stored as plaintext in `backend/tokenwise.sqlite3`.

## Run

Use Python 3.11+, uv, Node 22.12+ and npm. From the project root, install dependencies and build the UI once.

```sh
cd frontend
npm ci
npm run build
cd ../backend
uv sync
cp -n .env.example .env
```

From the backend directory run

```sh
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000. For frontend development, also run `npm run dev` from frontend and use the Vite URL. Rebuild the frontend before serving changes through FastAPI.

## Connections

Open **Connections** from the sidebar or select the model below the composer. The server applies saved changes immediately. Use one backend process. Environment variables set by the shell take precedence over the server's .env file at startup.

- **Ollama** — Select **Install and connect** on Linux x86-64 with tar and zstd. The installer downloads the official [v0.40.26 archive](https://github.com/ollama/ollama/releases/tag/v0.40.26), verifies its pinned SHA-256 digest and unpacks it under `~/.local/share/tokenwise`. Reserve 10 GB for setup plus space for models. An existing local server is detected at port 11434. If Ollama is installed but stopped, choose **Start and connect**. The backend stops servers it launches on graceful shutdown. For other platforms use the [official installer](https://ollama.com/download) and refresh the connection.
- **Local model** — Choose an installed chat model or browse **Available to download**. Search by family or tag and filter by maximum size. Click **Download** beside a variant, wait for completion and select **Save changes**. The exact tag field remains available for variants outside the browser.
- **Cloud** — Choose a provider, enter its API key and select **Load models**. Pick a model from the returned list, then use **Use provider**, **Save changes** or **Save & test**. Loading models sends the key to that provider through the backend without persisting it. Saving writes it to the owner-only backend .env file. The browser never receives stored keys.
- **Refresh** — With a saved key, the catalog reloads when you open the Cloud tab, change provider, return to the browser tab or keep the panel open for five minutes. **Refresh** requests an immediate update. The selected model stays fixed until you choose another. Provider catalogs can list models that require a different endpoint or additional permissions. The app filters known non-chat model types where possible. Save & test checks model visibility without generating a reply.
- **Provider accounts** — Each provider has its own key, selected model and optional pricing. Only the active cloud provider receives cloud chat requests. Switching to a different model clears the price fields. Selecting **Remove key** and **Confirm removal** deletes the selected provider's stored key.
- **Cloud pricing** — Enter both USD rates per million tokens or choose the [GPT-4.1 mini standard preset](https://developers.openai.com/api/docs/models/gpt-4.1-mini) and save. No key is needed for pricing. Changing models clears the draft rates. Saving prices affects future requests.

### Provider references

Model catalogs come from [OpenAI](https://developers.openai.com/api/reference/resources/models/methods/list), [Google Gemini](https://ai.google.dev/api/models), [Anthropic Claude](https://platform.claude.com/docs/en/api/models/list), [xAI Grok](https://docs.grok.com/developers/rest-api-reference/inference/models) and [DeepSeek](https://api-docs.deepseek.com/api/list-models). The backend uses [Claude Messages streaming](https://platform.claude.com/docs/en/build-with-claude/streaming) and OpenAI-compatible chat endpoints for the other providers. The web app requests lists through `POST /api/cloud/models`. The external API aliases are `local`, `cloud` and `auto`.

Ollama lists installed models from [the local tags endpoint](https://docs.ollama.com/api/tags) and checks chat capabilities. Embedding-only models remain available to Memory. The download browser reads public [Ollama library](https://ollama.com/library) pages on demand and caches them in memory for an hour. Each page shows up to six families, ordered by variant size. Sizes are published full package estimates. Previously downloaded layers and resumed transfers can reduce network usage. Library requests contain no chats or API keys. If the library changes its page format or is unavailable, the exact tag field remains usable.

## Auto routing

New chats start in **Auto**. Reopening a saved chat starts in Local. API clients can request routing with `model: "auto"`. The original conversation, including pasted files, may go to the active cloud provider. Manual Local stays on Ollama. Auto never adds the private memory prompt or a rejected local draft to the cloud request.

Type a draft in **Auto** and choose **Preview route** to see the first model and the reason. Preview can use local memory and Ollama embeddings. It never generates a reply, calls a cloud provider, or adds a history or savings entry. The server checks again when you send. A local attempt can still fall back to cloud.

Open **Auto routing** in the sidebar to run the local model checks and adjust settings. Each task must pass two synthetic checks on the selected model tag. When a saved Auto chat encounters an untested or expired category, the first request goes to cloud. TokenWise runs the local checks in the background after the response. Completed results expire after 30 days. A local connection error can be retried after five minutes. Retest when replacing a model under the same tag. Evaluations use Ollama only and do not affect chat history or savings. These small checks cannot guarantee correctness.

| Strictness | Conversation characters | Positive feedback threshold |
| --- | ---: | ---: |
| Strict | 650 | 90% |
| Balanced (default) | 1,500 | 75% |
| Relaxed | 2,600 | 60% |

- Unknown tasks, complex requests and unqualified task types use cloud. Independent questions can omit older turns to fit the local budget. Simple follow-ups use the last exchange, while requests referring to earlier history may need the entire conversation. System and developer instructions are preserved. Matching accepted examples for the same task extend the character budget by 50%. Local input after adding memory is capped at 6,500 characters.
- With memory enabled, routing considers up to 20 explicit signals per model and task from the latest 500 saved turns. Helpful ratings count positively. Edits, negative ratings and successful retries count negatively. Unrated replies are neutral. Task-wide feedback thresholds take effect after four signals. Retrying a local answer in Auto with memory enabled goes to cloud when using the same local model. A rejection on the same prompt within this window can route it to cloud even when the task's overall score passes. A newer positive rating on a manual Local answer to the same prompt supersedes that rejection. Without feedback, local eligibility depends on the evaluation and length checks.
- Auto recognizes short answers, arithmetic, explanations, summaries, rewriting, emails, JSON and simple Python. Its rules are designed for English. Ambiguous, mixed or time-sensitive requests may go to cloud. Choosing a cloud model does not provide live web access.
- For a single supported calculation, Auto keeps system and developer instructions and omits unrelated conversation turns from the local request. A follow-up such as “multiply that by 3” can reuse the previous result if it matches the previous calculation. The backend supplies a local decimal calculator result to Ollama and verifies the reply. Arithmetic qualification runs without calculator help. Division by zero and repeating decimals go directly to cloud.
- The default eight-second budget is for local generation, excluding memory lookup and any subsequent cloud request. Auto buffers local replies until completion to verify formatting, supported arithmetic, JSON or Python syntax as applicable. Generated code is never executed. Local errors, timeouts, truncated output or failed checks trigger one cloud attempt. Cloud output and manual Local replies stream directly.
- If cloud access is required but unavailable, the request returns an error. The UI restores the prompt. Use manual Local to request an unchecked local answer.
- The server reports the selected model, route, reason, elapsed milliseconds and fallback state in the tokenwise response extension. API clients can query `GET /api/routing` for checks and policy. Use `POST /api/routing/preview` with an Auto completion body to preview a route. The preview endpoint and the UI actions `POST /api/routing/evaluate/{task}` and `PUT /api/routing` require the `X-TokenWise: 1` header.

## Savings

The header counter updates after replies and checks for external API usage every 15 seconds while visible. Select it or **Savings** for all-time totals and a seven-day UTC trend. Tracking starts with Phase 2. Usage metadata persists separately from chat content, including after chat deletion.

A task starts with an original request. The first local reply earns credit for its reported input and output tokens priced at the cloud rates in effect at that time. Local retries earn no extra credit. A first cloud answer has zero net savings and reverses any original local credit on that date. Additional cloud retries deduct their actual reported token counts and estimated cost. Unlinked API calls are separate tasks. The local share counts completed replies. Fallback measures the fraction of local-first tasks eventually answered by cloud. The fallback metric includes automatic fallback and successful manual cloud retries. A direct decision to use cloud is not a fallback.

An asterisk marks partial totals. A dash indicates insufficient data. Days with incomplete data show a question mark. Estimates exclude failed or stopped attempts, provider discounts, cached pricing, local hardware and energy. Tokenizers and answer lengths may differ between models.

## Chat

Choose **Local** before sending a new message if you want to keep the conversation on Ollama. Local sends the prompt and history to the configured Ollama server. Cloud sends them to the active provider, including file contents inserted into the prompt. The paperclip inserts UTF-8 text up to 100 KB. Review it before sending. Model context limits still apply.

Retry uses the original requested mode (including a new route decision for Auto) and the model currently configured for that mode. Ask cloud instead uses the active cloud provider for that single reply. Both send the original prompt and messages preceding it, then append the new exchange to the current chat. Completed replies persist. Edits change the saved text and subsequent context. Helpful ratings and edits can save examples in Memory. Ctrl+K opens the command palette. Use Ctrl+/ for shortcuts.

Usage comes from provider responses. Cloud cost multiplies reported input and output counts by the configured rates, then divides by one million. It excludes discounts and special billing categories. Local shows zero cloud cost and excludes hardware and electricity. Unknown values stay unavailable.

## Projects and productivity

- Choose **Personal** at the top of the sidebar to create or switch projects. Existing conversations, preferences and examples remain in Personal. Each project has its own recent chats, instructions, memory and routing feedback. The memory pause switch, routing settings, model checks and savings totals apply across projects. Projects organize a single user's work and share one local database.
- Project instructions apply to Local and the local attempt in Auto. Enable **Include instructions in cloud requests** in the project editor to send them directly to Cloud and during Auto fallback. The visible conversation can still contain details from earlier replies. Deleting a project permanently removes its chats and memory after confirmation. Usage totals are retained.
- **Templates** stores reusable prompts across projects. Type `/` for suggestions, use the arrow keys and press Enter or Tab to insert one. Use `/fix`, `/explain`, `/summarize` or `/email` followed by text to send an expanded prompt. Custom commands support `{{input}}` as the insertion point. The web composer expands commands before preview or sending, and history stores the expanded text.
- **Ctrl+K** (Cmd+K on macOS) searches actions, projects, templates, and the text of prompts and replies across all projects. Select a chat to open the latest matching turn in its project. Chat search shows up to 50 conversations. **Ctrl+Shift+O** starts a new chat. Unsent drafts stay in this tab while switching projects and disappear on reload.

## Memory

Open **Memory** in the sidebar to add, search, edit and delete preferences, rules and examples. The local memory switch pauses both automatic learning and recall. You can still manage saved entries. This single-user workspace stores entries in the same local SQLite database as chat history.

- With memory enabled, saved chats can learn brief user statements in Auto, Local and Cloud. Try “My name is Sam. I prefer short replies. Always use plain English.” Each fact gets a separate entry. The English rules are conservative and may miss or misinterpret phrasing. You can review, edit or delete entries at any time.
- In Auto, standalone instructions and queries such as “What are my rules?” are handled in SQLite. They require no model, add no usage or savings, and stay out of later provider context. “Save example: greeting -> Welcome aboard!” creates an example directly. Explicit Cloud mode sends your message to the selected provider.
- Eligible completed answers are saved automatically in Examples. The latest 100 pending examples per workspace are kept. They are excluded from model prompts until you approve them, rate them helpful, edit them or acknowledge the answer in the next turn with a phrase like “That worked”. User-provided examples and verified calculations are eligible immediately. Short greetings, detected credentials, file attachments and incomplete answers are excluded from automatic example capture.
- Marking an answer helpful or editing it can save a prompt and answer pair from either provider. Examples are limited to 4,000 prompt characters and 8,000 answer characters. Undoing the rating, downvoting or successfully retrying removes the linked example. Deleting the originating chat also deletes its linked memories. Manual entries survive chat deletion.
- Local requests include up to 12 recent preferences and rules within 2,400 characters and up to two relevant examples from the 80 most recent candidates outside the current chat. The app matches keywords and can use Ollama embeddings for semantic similarity. Under **Memory → How memory works**, download the optional `nomic-embed-text` model while Ollama is connected. Without it, keyword matching still works.
- TokenWise adds no saved memory context to cloud requests. The current conversation can still contain sensitive details or prior personalized replies. Review it before switching to Cloud. Pausing memory does not erase messages from the conversation.
- Response metadata lists the selected memory IDs. Original prompts in history stay unchanged. The savings view uses provider-reported token counts including extra context, so the estimate can differ from the cost of sending an unpersonalized prompt to the cloud. Ordinary memory retrieval leaves model weights unchanged.

## Learning

Open **Learning** in the sidebar for the current project. Leave Memory enabled to collect evidence from new saved chats. Prior conversations are never replayed.

1. **Skills** shows model checks, local feedback, Auto fallbacks, shadow comparisons and per-task loss changes. A lower validation loss indicates a better fit on held-out answers. Training-only results are labeled separately.
2. **Shadow mode** starts off. Enable it to compare future eligible cloud answers against the project's Local model. This adds one background request to loopback Ollama when capacity allows. It uses local compute, stores the local reply and makes no additional cloud request. Open a comparison to vote. A vote changes review priority and gap counts. Use **Clear comparisons** to erase this project's shadow answers and votes.
3. **Review queue** discovers examples by default, including Auto fallbacks and cloud retries. Expand a prompt to review the source, reason and answer. Approval makes the pair available for local Memory retrieval. Dismissal hides a suggestion and leaves its Memory entry alone. Turning discovery off stops new suggestions and keeps ordinary Memory behavior.
4. Choose **Approved → Review … in Training** to preselect up to 16 distinct eligible prompts from this view. Check your selections before starting. Model weights and the active deployment change only through explicit Training actions.

See [Learning and shadow comparisons](PROJECT_GUIDE.md#18-learning-and-shadow-comparisons) for privacy filters, ranking, storage, APIs and measurement limits.

## Training

Open **Training** in the sidebar. This optional CPU trainer uses the local Ollama `gemma3:1b` text model and learns a rank-8 LoRA update to the final feed-forward projection. Download that exact tag in Connections. TokenWise reads the GGUF from `~/.ollama/models` or `OLLAMA_MODELS` and requires a loopback Ollama address. Allow about 1.7 GB of free disk space during deployment and around 815 MB per installed copy.

1. Choose a project. Click **Add example** for a new prompt and target answer, or approve pending examples in **Memory → Examples**. Review the text and provenance of each pair. Only explicitly selected pairs enter the run. Use examples you have permission to train on.
2. Select 1–16 distinct prompts, choose 1–20 epochs and click **Start training**. At five or more examples, roughly one fifth are reserved for validation. Smaller runs only show how well the model fits its training data. The CPU worker continues when you close the dashboard.
3. Open **Runs** to inspect the base and best scores, token accuracy, per-epoch loss, validation split and individual sources. Lower loss wins. If no epoch improves on the base, there is no checkpoint to install.
4. Select **Use for Local chats** to install a separate Ollama model and activate it for manual Local requests in that project. Auto and inline suggestions retain their original model. Try **Compare the original and trained model** with a fresh question. The comparison excludes chat history, Memory and project instructions.
5. **Restore default Local** turns off the project override. **Delete run** removes the checkpoint and queues removal of its installed copy. Editing or removing a source example also removes all dependent runs. Pausing Memory leaves manual training and activated checkpoints available.

Treat checkpoints and installed models as private. They may reproduce training text, and local Ollama clients can access installed tags. Read the [training architecture and limits](PROJECT_GUIDE.md#17-local-gemma-training) before relying on a trained model.

## VS Code and Cursor

With TokenWise running locally, install [tokenwise.vsix](extension/tokenwise.vsix) from **Extensions → Install from VSIX…**. Open a trusted repository, select code and press **Ctrl+Alt+W** (**Cmd+Alt+W** on macOS). The TokenWise sidebar offers streaming chat, project instructions, history, savings and reviewable edits. Each repository links to a project. You can choose an existing project to reuse its memory.

Auto can use Ollama for small code explanations and Python fixes once the local model passes the corresponding checks in **Auto routing**. Complex tasks can use cloud. The extension asks before sending a chat that could reach a cloud provider. Choose **Local** to keep it on the machine. Inline suggestions use Ollama only and are excluded from savings. Press **Ctrl+Alt+Space** for one suggestion or enable automatic suggestions in the sidebar.

See the [editor guide](extension/README.md) for data handling and shortcuts. To build from source, run `npm ci`, `npm test` and `npm run package` in `extension/`.

Turn **Agent** on in the editor sidebar to let TokenWise list, search and read non-secret text files in the open workspace. It can propose full-file edits and new files. Each write opens an editor preview or diff and needs a confirmation. Agent mode does not run terminal commands or read outside the workspace. Auto and Cloud ask before any project context can be sent to the configured cloud provider.

## Text API

`GET /v1/models` exposes `local`, `cloud` and `auto`. External tools can use the base URL `http://127.0.0.1:8000/v1` with a dummy API key if required by their client. Only text messages are supported. Tool calling and multimodal requests are unsupported.

```sh
curl -N http://127.0.0.1:8000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"local","messages":[{"role":"user","content":"Explain recursion"}],"stream":true}'
```

Omit `stream` for a JSON response. Set `stream_options.include_usage` to true for a final usage packet. The `tokenwise` response extension contains model, reason, usage and cost. Requests are stateless unless the app supplies a UUID in `conversation_id` with a single new user message.

Use the optional integer `project_id` from `GET /api/projects` on completions and route previews. Omit it for Personal. Use the same project ID for every turn in a saved chat, including retries. The chat, memory and routing endpoints take `project_id` as a query parameter. Use `GET /api/search?q=...` for cross-project search and `GET /api/templates` for the prompt library. The web app uses POST to create and PUT or DELETE on an item ID to manage projects and custom templates.

Saved chats use memory by default. Only local model requests receive memory context. Set `use_memory` to false to skip recall and prompt learning for a request. Stateless local API requests can opt into recall with `use_memory: true`. The web app uses `/api/memory` for the library and `/api/memory/options` to pause and resume. Changes require the `X-TokenWise: 1` header.

## Verify

From backend run `uv run python -m pytest -q`. From frontend run `npm run build`, `npx playwright install chromium --only-shell`, then `npx playwright test`. The browser tests start an isolated loopback server on port 8124. Tests simulate successful provider streams and exercise a disconnected Ollama endpoint. No cloud credentials are needed.

Browser tests simulate setup actions. The backend installer test uses an inert local archive. Neither performs a full Ollama download.
