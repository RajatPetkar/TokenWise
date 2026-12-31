# TokenWise engineering guide

TokenWise is a single-user chat application and editor assistant. It gives a browser, a VS Code-compatible extension and text API clients access to the same local Ollama model, cloud provider settings, project history and usage accounting. **Auto** decides whether the configured local model has demonstrated enough ability for a request. It can discard a local draft and try the configured cloud model once.

Two choices matter before the first message. **Use Local for a conversation that must stay with your configured Ollama server.** Auto can send the original conversation to the cloud, even after a local preview. **Keep the backend on a trusted machine and bound to loopback.** The API has no login and the database contains readable conversations.

This guide describes the code in this checkout, including backend package `0.1.0` and extension `0.6.0`. The [quick start](README.md) and [editor guide](extension/README.md) cover everyday use. The diagrams below use Mermaid. The accompanying tables and walkthroughs also work in a plain Markdown viewer.

> **Editor users** should review [Agent mode](#agent-mode) before approving cloud access. The agent includes project instructions in its own prompt even when ordinary chat sharing is off.

## Contents

1. [System architecture](#1-system-architecture)
2. [Stack and source map](#2-stack-and-source-map)
3. [Installation and configuration](#3-installation-and-configuration)
4. [Anatomy of a completion](#4-anatomy-of-a-completion)
5. [Auto routing and validation](#5-auto-routing-and-validation)
6. [Projects, memory and learning](#6-projects-memory-and-learning)
7. [Provider adapters and model management](#7-provider-adapters-and-model-management)
8. [Storage and data lifecycle](#8-storage-and-data-lifecycle)
9. [Cost and savings accounting](#9-cost-and-savings-accounting)
10. [Browser application](#10-browser-application)
11. [Editor extension and workspace agent](#11-editor-extension-and-workspace-agent)
12. [HTTP API reference](#12-http-api-reference)
13. [Privacy and operational boundaries](#13-privacy-and-operational-boundaries)
14. [Performance and optimization](#14-performance-and-optimization)
15. [Testing and troubleshooting](#15-testing-and-troubleshooting)
16. [Extending the project](#16-extending-the-project)
17. [Local Gemma training](#17-local-gemma-training)
18. [Learning and shadow comparisons](#18-learning-and-shadow-comparisons)

## 1. System architecture

The application runs as **one FastAPI process** backed by a local SQLite file. Ollama runs separately. FastAPI can serve the compiled browser assets itself. The editor extension runs inside its host and connects directly to the same HTTP service. Training and merging use a short-lived CPU subprocess. There is no separate routing service, message broker or hosted vector database.

```mermaid
flowchart TB
    subgraph Clients
        Web["React app in browser"]
        IDE["VS Code or Cursor extension host"]
        Other["Text API client"]
    end
    subgraph Server["TokenWise on 127.0.0.1:8000"]
        HTTP["FastAPI routes and request validation"]
        Chat["Context and completion lifecycle"]
        Plan["Intent, policy and local checks"]
        Recall["Learning and memory retrieval"]
        Adapter["Provider stream adapters"]
        Admin["Projects, connections, setup and reports"]
    end
    Web -->|"HTTP and SSE"| HTTP
    IDE -->|"HTTP and SSE"| HTTP
    Other -->|"v1"| HTTP
    HTTP --> Chat
    HTTP --> Admin
    Chat --> Plan
    Chat --> Recall
    Plan --> Recall
    Chat --> Adapter
    Plan -->|"Local checks"| Adapter
    Chat --> DB[("SQLite")]
    Plan --> DB
    Recall --> DB
    Admin --> DB
    Admin --> Env["backend/.env"]
    Admin -->|"Status and pulls"| Ollama["Ollama on port 11434"]
    Recall -->|"Optional embeddings"| Ollama
    Adapter -->|"Local chat"| Ollama
    Adapter -->|"Cloud chat"| Cloud["Active cloud provider"]
    Admin -->|"Discovery and setup"| Catalogs["Provider catalogs, Ollama library, GitHub release"]
```

The main implementation is [backend/app/main.py](backend/app/main.py). Startup runs `storage.init()`. Shutdown cancels active setup work and stops an Ollama process started by TokenWise. Model evaluations, installation progress, library caches, locks and live configuration live inside the backend process. Running multiple workers would split that state.

| Entry point | Responsibility | Where state lives |
| --- | --- | --- |
| Browser at `/` | Compose, preview, stream, search, review, manage connections and inspect estimates | React state, tab-local drafts, browser theme and server data |
| Editor sidebar | Link repositories, attach code, review edits and use workspace tools | Extension host and webview, plus server projects and turns |
| Editor inline provider | Suggest short insertions from the surrounding code | Short-lived editor state and optional outcome rows |
| `/v1` | Text completions through three stable aliases | Caller-supplied history or a saved conversation UUID |
| `/api` | Settings, library, diagnostics, project data and editor operations | SQLite, backend configuration and process state |

**What “saving tokens” means here.** TokenWise can avoid a cloud call, limit the history sent to a local model and answer certain memory requests without either model. It can also add instructions, examples and calculator hints to local prompts. The savings counter estimates avoided cloud usage. It does not measure a reduction in all inference work.

## 2. Stack and source map

Versions below come from [uv.lock](backend/uv.lock), the [web lockfile](frontend/package-lock.json) and the [extension lockfile](extension/package-lock.json). The manifests specify compatible ranges. Use the lockfiles to reproduce this checkout.

| Layer | Technologies in the checkout | Role |
| --- | --- | --- |
| Server | Python ≥3.11, FastAPI 0.170.3, Starlette 1.11.2, Uvicorn 0.58.0 | ASGI application, middleware, static files, background tasks and streaming |
| Configuration | Pydantic 2.14.4, pydantic-settings 2.16.4, python-dotenv 1.2.5 | Validate bodies, load environment settings and write profiles |
| Model access | HTTPX 0.29.0, Python `asyncio` | Asynchronous HTTP, SSE parsing, timeouts, concurrent discovery and cancellation |
| Data and reasoning | Python `sqlite3`, SQLite JSON functions, `decimal`, `ast`, `re` | Persistence, policy signals, arithmetic, syntax checks and classification |
| Training | NumPy and gguf 0.19.0 | CPU inference, gradient updates, checkpoint serialization and local model export |
| Web UI | React and React DOM 19.3.1, TypeScript 5.9.3, Vite 7.3.8 | Strict TypeScript, ES2022 target, ES modules, React hooks and production bundles |
| Presentation | Tailwind CSS 4.3.5, custom CSS, Lucide React 0.550.0, variable Inter 5.3.2 | Layout, themes, icons and local fonts |
| Replies | react-markdown 10.1.0, remark-gfm 4.0.1, rehype-highlight 7.0.2, highlight.js 11.13.0 | Markdown, tables, lists and highlighted code |
| Editor | VS Code engine `^1.93.0`, TypeScript 5.9.3, Node APIs, VSCE 3.9.2 | CommonJS extension host, vanilla JavaScript webview, VSIX packaging |
| Tests | pytest 9.2.0, FastAPI TestClient, HTTPX mock transports, Playwright 1.66.1, Node test runner | Backend regression, browser workflows and extension client checks |

### Where to start reading

All Python modules below are in [backend/app](backend/app). Follow the first row for a chat request and the second for an Auto decision.

| Concern | Modules and responsibilities |
| --- | --- |
| Request lifecycle | [main.py](backend/app/main.py) defines the application, middleware, history reconstruction, preview, completion and streaming. [providers.py](backend/app/providers.py) translates provider protocols. |
| Routing | [intent.py](backend/app/intent.py) recognizes tasks. [planner.py](backend/app/planner.py) chooses the first route and context. [routing.py](backend/app/routing.py) evaluates model tags and checks outputs. [outcomes.py](backend/app/outcomes.py) aggregates feedback. |
| Arithmetic | [arithmetic.py](backend/app/arithmetic.py) parses and verifies one operation. [calculations.py](backend/app/calculations.py) normalizes phrasing and resolves follow-ups. |
| Data | [storage.py](backend/app/storage.py) manages SQLite connections and turns. [workspace.py](backend/app/workspace.py) handles projects, templates and search. [savings.py](backend/app/savings.py) groups usage by original request. |
| Personalization | [learning.py](backend/app/learning.py) extracts facts and handles direct recall. [memory.py](backend/app/memory.py) manages entries, feedback, embeddings and prompt injection. |
| Settings and cloud | [config.py](backend/app/config.py) supplies defaults and provider profiles. [connections.py](backend/app/connections.py) saves and tests them. [catalog.py](backend/app/catalog.py) defines endpoints, headers and discovery. |
| Local models | [ollama.py](backend/app/ollama.py) owns installation, startup, status and pulls. [library.py](backend/app/library.py) parses and caches the public model library. |
| Editor bridge | [editor.py](backend/app/editor.py) links repositories, classifies code, serves inline completions and saves agent results. [ide_install.py](backend/app/ide_install.py) detects IDEs and installs the packaged extension. |

The other two source trees are independent npm projects. [frontend/src](frontend/src) builds into `frontend/dist`. [extension/src](extension/src) builds into `extension/dist` and uses [extension/media](extension/media) at runtime. An existing `extension/tokenwise.vsix` is a packaged artifact. Rebuild it after source changes before installing the updated extension.

## 3. Installation and configuration

### Run from a clean checkout

Use Python 3.11 or later, uv, Node.js 22.12 or later and npm. The web and extension builds have separate dependencies. The commands below use a POSIX shell from the repository root.

```sh
(cd frontend && npm ci && npm run build)
cd backend
uv sync --locked
cp -n .env.example .env
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open [the web app](http://127.0.0.1:8000/). The configuration copy preserves an existing file. The defaults also allow startup without an `.env` file. Check [the model aliases](http://127.0.0.1:8000/v1/models) and [the active configuration](http://127.0.0.1:8000/api/config) before testing generation. Neither check proves that a model is running.

1. Open **Connections → Ollama**. Connect to an existing service or use the supported installer. Download a chat model and save its exact tag.
2. Choose **Local** and send a short test message. A cloud key is unnecessary for this path.
3. Optionally open **Connections → Cloud**, choose a provider, load its models, save the desired model and test access. Enter both rates to enable priced estimates.
4. Open **Auto routing** and run the relevant checks. An untested task can go straight to cloud. Start with a preview if the first route matters.
5. For editor use, install the VSIX from **Connections** or your IDE’s **Install from VSIX** command. Open a trusted local workspace.

### Development and packaging

Run these from the repository root in separate shells as needed.

```sh
# API for development
(cd backend && uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload)

# Web development server
(cd frontend && npm run dev)

# Compile, test and package the extension
(cd extension && npm ci && npm test && npm run package)
```

[Vite](frontend/vite.config.ts) proxies `/api` and `/v1` to `127.0.0.1:8000`. Use the URL Vite prints for live changes. FastAPI mounts `frontend/dist` only if the directory exists when the module loads. Build the UI and restart the backend if the first launch was API-only.

### Configuration keys

[Settings](backend/app/config.py) loads `backend/.env` at startup. Shell environment variables take precedence, and empty values are ignored. Use [the sample configuration](backend/.env.example) as a starting point. Changes made in Connections update the running process after the file write succeeds.

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATABASE` | `backend/tokenwise.sqlite3` anchored to the backend directory | SQLite path. Use an absolute path for an isolated instance. |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Base address for chat, embeddings and model management. Omit `/v1`. |
| `OLLAMA_MODEL` | `qwen2.5:7b` | Local chat tag and model qualification key |
| `OLLAMA_MODELS` | `~/.ollama/models` | Local model store used for training and managed Ollama startup |
| `CLOUD_PROVIDER` | `openai` | One of `openai`, `gemini`, `anthropic`, `xai` or `deepseek` |
| `<PROVIDER>_MODEL` | `gpt-4.1-mini` for OpenAI, otherwise empty | Model selected separately for each uppercase provider prefix |
| `<PROVIDER>_API_KEY` | Empty | Provider credential, for example `GEMINI_API_KEY` |
| `<PROVIDER>_INPUT_PER_MILLION` and `<PROVIDER>_OUTPUT_PER_MILLION` | Unset | USD rates per million reported input and output tokens |

A connection save writes a sibling temporary file, sets permissions to `0600` and replaces `.env`. The browser receives `hasKey` and model and rate information. Loading a catalog with a newly typed key sends that key through the backend to the provider without saving it. A shell override can reappear on restart even after a UI change.

The extension has two machine settings. `tokenwise.port` defaults to `8000` and accepts `1024–65535`. The host stays `127.0.0.1`. `tokenwise.inlineSuggestions` defaults to `false`. Changing the backend port also requires updating the Vite proxy if you use the web development server.

## 4. Anatomy of a completion

There are two independent choices. **Mode** selects a generation path. **Conversation ID** determines who supplies history and whether the server saves a turn.

| Requested mode | First action | Behavior on failure |
| --- | --- | --- |
| `local` | Add applicable project instructions and optional memory to the original messages, then stream Ollama | Report the local error. No automatic provider switch. |
| `cloud` | Send the original messages with any explicitly shared project instructions to the active cloud adapter | Report the provider error. No provider rotation. |
| `auto` | Handle a direct memory operation, plan a checked local attempt or select cloud | A rejected local draft can trigger one cloud attempt if allowed. Cloud failures end the request. |

With no `conversation_id` the caller supplies all messages. There is no saved turn, though usage can still be logged and `use_memory: true` can enable local recall. With a UUID, the request must contain exactly one new user message. The backend loads earlier turns in ID order, skips `task=memory` and appends the new prompt. The project must match the chat.

### Successful saved Auto request

```mermaid
sequenceDiagram
    participant C as Client
    participant A as FastAPI
    participant D as SQLite
    participant P as Planner
    participant L as Ollama
    participant G as Cloud
    C->>A: POST /v1/chat/completions
    A->>D: Load context, project and memory switch
    A->>P: Classify and plan with local instructions
    P->>D: Check model, task, feedback and examples
    opt Similarity lookup needed
        P->>L: Embed query and uncached examples
    end
    P-->>A: Decision, reason, context and timeout
    alt Direct memory action
        A->>D: Read local state for reply
    else Eligible local attempt
        A->>L: Generate with local context
        L-->>A: Buffered draft and finish metadata
        A->>A: Clean and validate
        opt Local draft failed and cloud allowed
            A->>D: Record discarded attempt
            A->>G: Original context plus shared instructions
            G-->>A: Stream answer
        end
    else Cloud selected and allowed
        A->>G: Original context plus shared instructions
        G-->>A: Stream answer
    end
    A-->>C: Answer deltas or replay of accepted text
    A->>D: Save turn, eligible learning and applicable usage
    A-->>C: Finish metadata, optional usage and DONE
```

1. `context()` rebuilds history. A retry stops immediately before `retry_of`. The client supplies the prompt again. The web and editor clients reuse the original prompt.
2. `complete()` takes a settings snapshot. For Auto and Cloud, a mismatched `expected_provider` produces HTTP 409. This check compares the provider ID only.
3. `inspect_request()` resolves project scope, memory eligibility, structured output, editor context and learning candidates. The attachment is appended to a separate copy of the current message.
4. Auto invokes `planner.plan()`. Preview calls the same planner. Sending recomputes the decision, which may change with model checks, memory or history.
5. `providers.generate()` yields text fragments, then a finish reason and metadata. The server reads the first item before starting an HTTP stream so it can return ordinary error JSON for early failures. Accepted Auto-local text is replayed from a buffer.
6. At the finish event, `log()` writes the saved turn, applicable memory changes and completed usage in one SQLite transaction. The stored prompt is the client's submitted text. Transient editor source, local hints and retrieved memory are excluded from that field.
7. A successful retry appends a turn and removes the targeted turn's example. It leaves the old answer and later turns in the chat. Future ordinary sends see the resulting chronological history.

A dropped stream without a provider finish signal produces no completed turn. A provider that explicitly finishes with `length` can still produce a saved manual or cloud reply. Automatic learning requires `stop`, and Auto rejects truncated local drafts. If the connection drops around the final packet, reopen history before retrying. A commit can precede receipt of the final metadata.

## 5. Auto routing and validation

Auto uses deterministic English-language rules, stored probe results, explicit feedback and character counts. Each component answers a different question. Task recognition describes what the user asked. Qualification describes how the model performed on two fixed examples. Validation checks the actual draft.

```mermaid
flowchart TD
    A["Inspect prompt and conversation"] --> B{"Standalone saved memory action?"}
    B -->|Yes| M["Reply from SQLite"]
    B -->|No| C{"Supported task with fresh passing checks?"}
    C -->|No| G["Cloud required"]
    C -->|Yes| D{"Retry or feedback blocks local?"}
    D -->|Yes| G
    D -->|No| E{"Required context fits policy?"}
    E -->|No| G
    E -->|Yes| F{"Personalized input fits 6500 characters?"}
    F -->|No| G
    F -->|Yes| H["Buffer one local generation"]
    H --> I{"Complete and valid?"}
    I -->|Yes| J["Replay local answer"]
    I -->|No| K["Discard draft and mark fallback"]
    K --> G
    G --> N{"Cloud allowed and configured?"}
    N -->|Yes| O["Attempt cloud once"]
    N -->|No| X["Return an error"]
```

### Recognition and checks

[The regression corpus](backend/tests/test_intent.py) is the fastest way to see supported wording. Normalization folds case, collapses whitespace and strips common lead-ins. A transformation request such as a summary can be separated from its source at a colon followed by whitespace or a newline. This helps avoid classifying words in the source as extra tasks.

| Task ID | Example input | What a real local draft must satisfy |
| --- | --- | --- |
| `chat` | “What is the capital of France?” | Common completion and formatting checks |
| `explain` | “How does DNS work?” | Common checks, with a concise explanation hint |
| `summary` | “Summarize this: We ship Friday.” | Common checks with a summary hint |
| `rewrite` | “Fix the grammar: I has a bike.” | Common checks with a preserve-meaning hint |
| `email` | “Draft an email asking Maya to meet.” | Common checks with a single-email hint |
| `json` | “Return a JSON array of two names.” | Parse a finite object or array, enforce explicit object or array shape |
| `python` | “Write a Python function to reverse a string.” | Parse code using Python’s AST, including recognized fenced blocks |
| `math` | “What is 12.5% of 400?” | Match the calculated result, optionally in a matching equation |
| `code_explain` | “Explain the selected code.” with editor context | Common checks plus editor input restrictions |
| `python_fix` | “Fix the selected code.” with Python context | Editor input restrictions and the Python syntax check |

Common checks require `finish_reason=stop`, nonblank content and balanced triple-backtick fences. JSON cleanup unwraps a single outer fence. Python checks reject empty or trivial constant/name-only bodies and unexpected fences. Generated code is parsed without execution. Syntax does not establish behavior, and ordinary prose has no factual verifier.

Unrecognized, multi-part, time-sensitive and many specialized prompts go to cloud. A request for JSON does not override complexity rules. Cloud selection does not add a web search tool. The classifier applies an initial 6,500-character cutoff to ordinary prompts. Manual modes bypass Auto qualification and draft validation.

### Qualification and feedback

- Each `(ollama_model, task)` needs **two of two** synthetic probes to pass. Probes use temperature 0, at most 200 output tokens and a 45-second timeout each. They use regular expressions, JSON equality or Python AST comparison as applicable. Arithmetic probes receive no calculator answer.
- Completed probe results, including failed scores, remain current for 30 days. Connection errors and timeouts are eligible for another check after 300 seconds. A manual evaluation can rerun checks sooner. Retest when the contents of a model tag change.
- A saved Auto request for a supported, missing or expired capability selects cloud first and schedules a background evaluation. Stateless calls and previews do not schedule it. An in-process set suppresses duplicate evaluations. Probes have no saved turns or usage credit.
- With memory enabled for the request, `outcomes.signals()` inspects the latest 500 turns in the project. It keeps up to 20 explicit outcomes per task for the selected local model. Positive ratings count as successes. Edits, downvotes and linked completed retries count as rejections. Unrated, unchanged answers contribute no signal.
- The latest explicit rejection of a normalized prompt can block it immediately. A newer positive outcome for that prompt can supersede the rejection. A task-wide threshold starts at four signals. Retrying the same local model in Auto also favors cloud when memory is enabled.

### Context budgets

| Policy | Base characters | Maximum with a selected matching example | Minimum positive share after four signals |
| --- | ---: | ---: | ---: |
| Strict | 650 | 975 | 90% |
| Balanced, default | 1,500 | 2,250 | 75% |
| Relaxed | 2,600 | 3,900 | 60% |

The planner adds up the lengths of message **content strings**. These limits represent characters, so the token count will vary by model and language.

- For independent prompts, preserve system and developer instructions and the newest message. Include the last exchange only if it fits the base budget.
- For recent follow-ups, retain the last two history messages. A wider history reference can require the entire conversation.
- For supported arithmetic, retain instructions and a normalized expression. A reference such as “multiply that by 3” is resolved only if the preceding question and visible answer agree. Recognition examines at most 12 earlier messages for this chain.
- Reject required context above 1.5 times the base before retrieval. Between the base and extended limit, an actual selected example of the same task is necessary. Preferences alone do not extend the limit.
- After adding memory and task guidance, enforce an overall 6,500-character cap. The generation timer defaults to eight seconds and accepts 2–60 seconds. Lookup time and a later cloud attempt fall outside it.

**Worked decision.** Suppose Balanced sees a qualified summary request with 1,800 required characters. Three positive outcomes out of four meet the 75% threshold. Provided there is no prompt-specific rejection, a matching accepted summary can admit this request under 2,250 characters. Without that example, the planner selects cloud directly. If Ollama is tried and times out, the next cloud request uses the original conversation and counts as a fallback. A direct cloud decision has no discarded draft.

**Worked calculation.** For `12.5% of 400`, the parser derives `400 × 0.125`. Decimal arithmetic gives `50`. Once the model qualifies, the local hint supplies this result and the validator compares the response with it. A subsequent “multiply that by 3” can become `50 * 3`. Division by zero or a quotient requiring more than 12 decimal places falls outside this path. The parser accepts a bounded single operation, including common number words and scales such as lakh and crore.

## 6. Projects, memory and learning

**Personal** uses SQL `NULL`. The web UI represents it as `0` and omits `project_id` in requests. Named projects have positive IDs. Project names are case-insensitively unique and `Personal` is reserved.

| Scoped to a project | Shared across this installation |
| --- | --- |
| Chats, instructions, share switch, preferences, rules, examples, routing feedback, repository links and inline outcomes | Provider profiles, model choice, qualification results by tag, routing settings, memory switch, templates, cross-project search and savings |

### Learning lifecycle

```mermaid
flowchart LR
    A["Saved non-editor turn with learning enabled"] --> B{"Extracted facts?"}
    B -->|Yes| C["Linked preferences, rules or explicit example"]
    B -->|No| D{"Eligible prompt and answer?"}
    D -->|No| E["No automatic example"]
    D -->|Verified arithmetic| F["Eligible example"]
    D -->|Ordinary answer| G["Pending Automatic example"]
    G -->|"Accept, acknowledge, edit or rate helpful"| F
    G -->|"Reject, clear rating or retry"| H["Remove linked example"]
    F -->|"Reject, clear rating or retry"| H
    C --> I["Local recall candidates"]
    F --> I
    J["Manual entries"] --> I
```

1. [learning.extract](backend/app/learning.py) examines user text for durable statements. It limits input to 1,600 characters and six parts. Heuristics exclude likely credentials, code fences, quoted or file-like blocks and one-off directions. A fact can be a preference, a rule or a user-supplied example.
2. In a new, non-retry turn of a saved Auto conversation, a standalone memory command such as “I prefer short answers” or “What are my rules?” can receive a SQLite-backed answer. This path saves a visible turn, skips the usage ledger and excludes the turn from later model history. If memory is paused, the reply reports the pause. Explicit Local and Cloud still use their configured model.
3. On an eligible completed saved exchange, `memory.capture()` saves distinct facts or considers one example. It skips ordinary short greetings, likely credentials, detected file pastes, exclusion phrases and oversized pairs. Pending examples use source `Automatic`. Insertion of an automatic or verified example prunes pending entries beyond the newest 100 per project.
4. Manual acceptance, editing a pending entry, a helpful rating or a recognized acknowledgment such as “That worked” can make an example eligible. User-provided examples and verified Auto calculations are eligible immediately. A rating or answer edit can also create a linked example independently of automatic capture.
5. A downvote, clearing a rating or a completed retry removes the targeted example. Deleting a chat cascades to its linked facts and examples. Independently created entries remain until removed or their project is deleted.

An edited reply can be useful as a corrected example and still signal that the original local reply needed work. These two uses of feedback explain why an edit can improve future local prompts while reducing a task’s local eligibility.

### Retrieval algorithm

| Stage | Actual bounds and scoring |
| --- | --- |
| Instructions | Inspect 12 most recently updated preferences and rules. Select those fitting 2,400 content characters. |
| Examples | Inspect the newest 80 nonpending examples in the project, excluding examples linked to the current chat. Auto then filters by recognized task. Math requires the matching expression text. |
| Lexical score | Case-fold words of three or more characters and remove common terms. Divide the shared term count by the square root of the product of set sizes. Require at least two shared terms or equal nonempty sets. Exact case-insensitive text equality scores 1. |
| Optional embeddings | When the best lexical score is below 0.65 in Auto or 1 in manual Local, attempt Ollama `/api/embed` with `nomic-embed-text`. Batch one query and up to eight uncached example prompts. Use up to 1,500 characters of each. |
| Semantic score | Cache example vectors as JSON in SQLite. Compute dot products and use scores from 0.78 through 1.001 when better than lexical scores. The wait budget is 0.5 seconds for Auto and 2.5 seconds for manual recall, with an HTTPX timeout of two seconds. Failures leave lexical matches usable. |
| Final prompt | Take at most two examples scoring at least 0.45. Recheck the switch and selected rows after asynchronous lookup. Limit example prompt text to 700 characters and injected content to 1,800 per item. Serialize the data into a system note and report the selected IDs. |

The global switch pauses automatic learning, retrieval, outcome-based routing and inline event recording. Existing data remains available for management. Per-request `use_memory: false` disables personalization and ordinary capture for that request. It does not remove project instructions, saved history or text already present in a message. A later explicit feedback action has its own behavior.

## 7. Provider adapters and model management

The table describes the URLs and protocol choices in [catalog.py](backend/app/catalog.py) and [providers.py](backend/app/providers.py). Availability depends on the configured account and model.

| Provider | Configured base | Generation path and handling |
| --- | --- | --- |
| Ollama | `OLLAMA_BASE_URL` | `/v1/chat/completions`, no cloud authorization header |
| OpenAI | `https://api.openai.com/v1` | `/chat/completions`, bearer key, translates `max_tokens` to `max_completion_tokens` |
| Gemini | `https://generativelanguage.googleapis.com/v1beta` | `/openai/chat/completions`, bearer key for chat and `x-goog-api-key` for listing |
| Anthropic | `https://api.anthropic.com/v1` | `/messages`, `x-api-key` and version `2023-06-01`, default maximum of 4,096 output tokens |
| xAI | `https://api.grok.com/v1` | `/chat/completions`, bearer key |
| DeepSeek | `https://api.deepseek.com` | `/chat/completions`, bearer key |

**Streaming.** The backend requests upstream streaming even for an ordinary JSON client. Compatible adapters request usage packets, read the first choice’s content deltas and require a finish reason. Anthropic combines system and developer text in its `system` field, retains user and assistant messages and processes message and content-block events. It includes reported cache creation and read counts in the input total and maps `max_tokens` termination to `length`.

**Discovery.** Provider catalogs use `/models`. Discovery deduplicates and sorts IDs, handles provider-specific pagination, rejects repeated cursors and limits pagination to 100 pages. Filters remove recognizable non-chat names. Gemini entries need `generateContent` support. A successful access test checks visibility using OpenAI’s model endpoint or membership in another provider’s catalog. A model can be visible and still reject the chat format or chosen options.

**Local status.** Ollama status reads `/api/tags`, omits remote entries and asks `/api/show` for capabilities in batches of five. Unknown capabilities are accepted provisionally. Chat choices exclude recognized non-completion and cloud-suffixed tags. Embedding models can remain available separately.

**Installer and pulls.** The built-in installer targets Linux x86-64 with `tar` and `zstd`. It checks for 10 GB of free installation space, downloads the pinned `v0.40.26` archive in 256 KiB chunks, checks its configured SHA-256 digest and extracts under `~/.local/share/tokenwise`. Model storage needs additional space. Managed startup sets `OLLAMA_HOST=127.0.0.1:11434` and `OLLAMA_NO_CLOUD=1`. The server polls for readiness up to 30 times at half-second intervals. Pulls use `/api/pull` and update progress from streamed JSON. Only one setup job runs at a time. Existing independently started services are left running on shutdown.

**Download browser.** The public library parser reads HTML from `https://ollama.com/library`. It groups results by family, pages six families at a time and sorts variants by published bytes. Each cache entry lives for an hour. Per-family locks avoid duplicate fetches, and a semaphore limits concurrent requests to five. A failed refresh can return stale data. Partial failures are flagged. An exact model tag remains usable if the page format changes.

## 8. Storage and data lifecycle

[storage.database()](backend/app/storage.py) opens a fresh SQLite connection, enables foreign keys, returns named rows and closes after commit or rollback. There is no persistent connection pool. Schema initialization uses SQL in the owning modules. It creates missing structures and upgrades older tables, including the project columns, `usage_log.auto_fallback` and an earlier one-memory-per-turn constraint.

```mermaid
erDiagram
    PROJECTS o|--o{ TURNS : scopes
    PROJECTS o|--o{ MEMORIES : scopes
    PROJECTS ||--o{ REPOSITORIES : links
    PROJECTS ||--o{ INLINE_EVENTS : records
    TURNS o|--o{ MEMORIES : originates
    PROJECTS {
        int id PK
        text name UK
        text instructions
        int share
    }
    TURNS {
        int id PK
        text chat
        int project_id FK
        text prompt
        text answer
        text meta
        int rating
        int edited
    }
    MEMORIES {
        int id PK
        int project_id FK
        int turn FK
        text kind
        text prompt
        text content
        text source
        text updated
        text embedding
    }
    REPOSITORIES {
        text fingerprint PK
        int project_id FK
    }
    INLINE_EVENTS {
        text id PK
        int project_id FK
        text model
        text language
        text outcome
        text created
    }
```

The diagram shows declared project and turn relationships. The following tables are independent of that foreign-key graph.

| Table | Logical key and payload | Scope |
| --- | --- | --- |
| `usage_log` | Integer ID, unique request ID, UTC creation time, optional chat and turn references, root, mode, model, status, token counts, rate snapshot, cost and Auto fallback flag | Across projects. References to chats and turns are values without cascading foreign keys. |
| `templates` | ID, name, unique case-insensitive command and body | Custom prompts. Built-ins are supplied from Python constants. |
| `memory_options` | Singleton `id=1` with `enabled` | Enabled initially |
| `routing_settings` | Singleton `id=1` with strictness and timeout | Balanced and eight seconds initially |
| `local_checks` | Composite key `(model, task)`, passed flag, checked timestamp and detail | Shared by projects using the model tag |

### Integrity, history and deletion

- A chat is a group of `turns` with the same UUID string. The first prompt supplies an 80-character title. The newest turn ID determines list order. There is no separate chats table.
- The `one_project_per_chat` trigger prevents inserting a turn under another project for the same existing chat. History loading also checks ownership. Numeric IDs organize one user’s workspace and provide no access control.
- `chat_order(chat,id)` supports ordered context reads. `turns_project` and `memories_project` index project and ID. `memory_turn(turn,kind)` helps resolve related entries, while the partial unique `one_example` index allows several facts and only one linked example per turn. `usage_turn(chat,turn_id)` supports retry grouping.
- Turn metadata is serialized JSON. The completion response can include values added **after** insertion, including the generated turn ID. History exposes `id` at the row level and recomputes example and learned indicators from the current memory rows.
- Project deletion cascades to turns, project memories, repository links and inline events. Chat deletion removes turns and linked memories. Neither operation resets usage totals, pricing snapshots, settings, templates or model checks.
- Search uses a SQLite function backed by Python `casefold` and `instr` over prompt and answer text. It returns the newest matching turn per chat across projects, at most 50 chats and up to 140 characters of surrounding text per snippet. It performs substring matching and treats wildcard characters literally.

### Backup and restore

For a simple offline backup, stop the backend cleanly and copy the configured SQLite database and any remaining associated sidecar files together. Keep a separately protected copy of `backend/.env` if credentials and prices must be restored. Model downloads and the installed runtime have their own storage. To test a restore, point `DATABASE` at a copy, start one backend and check projects, history, memory and savings. Startup may upgrade the schema, so retain an untouched backup before trying an older database.

## 9. Cost and savings accounting

[providers.metadata()](backend/app/providers.py) assigns direct reply cost. [savings.record()](backend/app/savings.py) writes an attempt. [savings.stats()](backend/app/savings.py) computes net savings against a baseline of one cloud answer per original task. Direct cost and net savings answer different questions.

```text
tokens                = input_tokens + output_tokens
priced amount in USD  = (input_tokens × input_rate + output_tokens × output_rate) / 1,000,000
local reply share     = completed local replies / all completed replies
cloud fallback share  = local-first tasks reaching cloud / all local-first tasks
```

Usage requires nonnegative integer counts. A Local reply has zero direct cloud cost. Its estimated credit uses the selected cloud profile’s rates at the time of the request. Rates are snapshots, so editing prices later does not reprice earlier rows.

| Completed event in a task | Effect on net savings |
| --- | --- |
| First answer is local | Credit its measured tokens and equivalent cloud amount. |
| First answer is cloud | Zero credit. An Auto fallback still counts as a local-first task that reached cloud. |
| Subsequent local answer | No additional credit. |
| First cloud answer after local credit | Reverse the original credit once on the date of the cloud answer. |
| Additional cloud answer | Deduct that reply’s measured tokens and priced amount. |

**Example with illustrative rates.** Assume $2 per million input tokens and $4 per million output tokens. The numbers below are arithmetic examples, independent of vendor pricing.

| Step | Input / output | Token change | USD change | Running USD savings |
| --- | ---: | ---: | ---: | ---: |
| First local answer | 1,000 / 250 | +1,250 | +0.0030 | 0.0030 |
| Local retry | 900 / 200 | 0 | 0 | 0.0030 |
| First cloud retry | 800 / 100 | −1,250 | −0.0030 | 0 |
| Second cloud retry | 600 / 150 | −750 | −0.0018 | −0.0018 |

The four replies above produce a 50% local reply share and a 100% fallback share for one local-first task. The first cloud retry has a direct cost of $0.0020. Its savings adjustment reverses $0.0030 because that was the original credit.

- A retry joins a task through the prior `(chat, turn_id)` and its `root`. Unlinked requests each start a separate task. Agent rounds are separate stateless requests.
- Discarded drafts have status `fallback` and are skipped in aggregation. Logged errors and cancellations increment `failed` and do not change savings. Direct memory operations, model checks and inline suggestions bypass the ledger.
- The trend covers seven UTC dates including today. Unknown data can make an all-time total partial or unavailable. A day with incomplete data for a metric returns `null` for that metric. An empty day contributes zero. The UI marks partial totals with an asterisk.
- Estimates omit provider discounts, special cache pricing, hardware, electricity and potentially charged incomplete attempts. Local and cloud tokenizers, prompts and answer lengths can differ. Negative net savings are possible.

## 10. Browser application

[main.tsx](frontend/src/main.tsx) mounts React and imports the font and base stylesheet. [App.tsx](frontend/src/App.tsx) owns the current project, chat UUID, turns, pending message, draft, model mode, modal, sidebar, theme and statistics. [api.ts](frontend/src/api.ts) defines shared types and wraps fetch. It decodes UTF-8 across stream boundaries, retains incomplete lines and returns the final `tokenwise` metadata.

| Component under [frontend/src/components](frontend/src/components) | Responsibility |
| --- | --- |
| [Reply](frontend/src/components/Reply.tsx) | Lazy-loaded Markdown, code blocks, copy, edit, ratings, retry, cloud retry and usage information. Image nodes become descriptive text. |
| [Connections](frontend/src/components/Connections.tsx) and [LocalLibrary](frontend/src/components/LocalLibrary.tsx) | Model setup, price and account forms, discovery, downloads, size filters and IDE installation |
| [Routing](frontend/src/components/Routing.tsx) | Run selected checks sequentially, set policy and preview the expanded draft. Changing prompt, chat or project clears the previous preview. |
| [Memory](frontend/src/components/Memory.tsx) | Manage preferences, rules, examples, pending approval, pause and the optional embedding model |
| [Workspace](frontend/src/components/Workspace.tsx) | Edit projects, instructions, cloud sharing and templates. Expand slash commands before send and preview. |
| [Palette](frontend/src/components/Palette.tsx) | Combine browser actions with chat search results from the backend and jump to a matching turn |
| [Savings](frontend/src/components/Savings.tsx) | Header counter, all-time metrics and a seven-day signed trend |
| [Wave](frontend/src/components/Wave.tsx) | Draw the welcome graphic on a canvas with device pixel ratio capped at three |

**Send and stop.** A new chat starts in Auto. Reopening history selects Local. The app inserts a temporary turn with ID zero, updates its answer on each delta and replaces it with the server ID on completion. Stop uses `AbortController`. On failure the UI restores previous turns and returns an unsent prompt to the composer. A retry uses the original requested mode unless the user chooses cloud explicitly.

**Drafts and attachments.** Unsent drafts live in a map keyed by project and chat or new-chat state. Reloading clears them. The theme is stored in `localStorage`. The paperclip accepts up to 100,000 bytes and rejects NUL or replacement characters. It inserts the file name and text into the draft. Sending saves that text as part of the prompt, so it can appear in later history and cloud requests.

**Templates.** `/fix`, `/explain`, `/summarize` and `/email` are built in. Custom templates replace every `{{input}}` placeholder. If there is no placeholder, supplied input is appended after a blank line. API clients need to perform any equivalent expansion themselves.

| Shortcut | Effect |
| --- | --- |
| Ctrl/Cmd+K | Open actions and cross-project search |
| Ctrl/Cmd+Shift+O | Start a new chat |
| Ctrl/Cmd+/ | Show shortcut help |
| Enter or Shift+Enter | Send or insert a newline |
| `/` then arrow keys and Enter or Tab | Select and insert a template |
| Escape | Dismiss slash suggestions or close applicable UI |

The sidebar switches at 760 CSS pixels. A `ResizeObserver` follows a growing reply or jumps to a selected search hit. Styling combines [index.css](frontend/src/index.css), [phase2.css](frontend/src/phase2.css) and component stylesheets.

## 11. Editor extension and workspace agent

[package.json](extension/package.json) declares a UI extension, activity bar view, commands and machine settings. Untrusted and virtual workspaces are unsupported. [extension.ts](extension/src/extension.ts) owns the panel and editor API access. [client.ts](extension/src/client.ts) owns loopback requests, stream parsing and shared helpers. The [webview HTML](extension/media/panel.html) restricts scripts with a nonce. [panel.js](extension/media/panel.js) builds DOM nodes and sends messages to the host.

### Repository chat and review

1. The host identifies the nearest directory with a `.git` entry inside the open folder, or uses the workspace folder. It sends a SHA-256 fingerprint of the root URI and a display name to `/api/editor/link`. The backend reuses the link, creates a named project or links a chosen existing project. Moving the checkout can change the fingerprint.
2. **Ctrl/Cmd+Alt+W** attaches selected text. Explain and Fix commands prefill editable prompts. **+ File** attaches the active document. **+ Folder** offers a selection from up to 300 files as read-only context. The API accepts at most 24,000 characters of source including any file labels and separators.
3. The extension starts ordinary requests with `allow_cloud: false`. With a configured key, Auto or Cloud prompts for permission. **Use Local** changes just that request. The backend determines the action from the final prompt. It treats source as data and rejects detected credential text.
4. Auto can consider `code_explain` or `python_fix` for snippets up to 45 lines and 2,600 characters. Python fixes require the Python language ID. Other operations, large inputs and certain sensitive terms can require cloud. The ordinary budget and qualification gates still apply.
5. The client keeps attachment data in session memory for possible retries. A cloud retry requires the original source to be available for an editor turn. The server records the user prompt and answer separately from the transient attachment.
6. For an eligible response the client extracts one fenced replacement or plain text. Ambiguous multiple code blocks disable extraction. Applying requires the original document version, range and text to match. The host performs one editor edit and sends feedback. A modified replacement can become the saved answer. **Create file** uses a workspace save dialog and confirmation, including a replacement warning for an existing file.

### Inline suggestions

[inline.ts](extension/src/inline.ts) registers a local file completion provider. **Ctrl/Cmd+Alt+Space** requests one suggestion. Automatic mode waits 450 ms, checks cancellation and document version, and skips closely spaced requests within 850 ms. It avoids automatic suggestions for plain text and when visible text follows the cursor on the same line.

| Step | Limit or behavior |
| --- | --- |
| Context | Up to 1,400 preceding and 400 following characters, language and project ID |
| Personalization | Up to 800 characters of project instructions and, when enabled, four recent rules capped at 600 combined characters |
| Generation | Ollama only, temperature 0, maximum 64 tokens, five-second collection timeout |
| Cleanup | Strip an outer code fence and repeated surrounding text. Reject empty, suspicious or verbose results and output above 420 characters or six lines. |
| Tracking | Acceptance or explicit dismissal records an outcome when memory is enabled. An overlapping edit within 30 seconds can change an acceptance to `edited`. |

Inline suggestions bypass saved chat and savings. An event records a UUID, project, model, language, outcome and timestamp. The source window stays out of that table.

### Agent mode

[agent.ts](extension/src/agent.ts) runs a loop in the extension host. Each round is a stateless streaming chat call with `use_memory: false`. The agent builds its own message list from the current request, optional attachment and accumulated tool results. It does not reload the saved chat history for these rounds.

```mermaid
sequenceDiagram
    participant U as User
    participant E as Extension host
    participant A as TokenWise API
    participant W as Workspace
    U->>E: Start Agent request
    opt Configured cloud may be used
        E->>U: Ask for permission or Local
    end
    loop Up to eight model rounds
        E->>A: Stateless completion with current tool history
        A-->>E: Model text and usage metadata
        alt Tagged tool requests
            E->>W: List, read or search
            opt Proposed write
                E->>U: Show preview or diff and ask
                U-->>E: Approve or decline
                E->>W: Apply only an approved change
            end
            E->>E: Append results or errors to messages
        else Plain final answer
            E->>A: Finalize one saved agent turn
            A-->>E: Turn ID and final metadata
            E-->>U: Display final answer and exit
        end
    end
```

The model requests tools through text enclosed in `<tokenwise-tool>` tags containing JSON. The client considers up to four calls per round and stops after eight rounds. There is no general-purpose server tool-calling protocol.

| Tool | Result or action |
| --- | --- |
| `list_files` | Return up to 100 matching relative names. |
| `read_file` | Read text and return its first 10,000 characters. NUL-containing data is rejected. |
| `search_text` | Search a file or up to 180 files. Return up to 40 case-insensitive matching lines, each clipped to 300 characters. |
| `create_file` | Show proposed content, request approval, recheck existence and write a new file. |
| `edit_file` | Show a full-file diff, request approval, verify the document version and apply a workspace edit. |

Writes accept up to 24,000 characters. The agent has no shell or arbitrary network tool. Its explicit path checks reject absolute paths, traversal, most hidden paths, known credential names and existing symlink targets outside the root. The file tools use the **first** workspace folder. Check the intended root in multi-folder workspaces. Output clipping occurs after file reads, so very large files can still be expensive.

**Cloud sharing exception.** The extension inserts `project.instructions` directly into the agent system message, independently of `project.share`. A cloud-approved agent run can therefore transmit instructions even with sharing off. Tool results and initial attachments may also reach cloud. Use Local for sensitive agent work. The normal chat preview evaluates a single chat prompt and cannot predict later tool requests or routes.

Each round can create its own usage record. `/api/editor/agent/finalize` writes one visible turn with the original prompt, final answer and selected metadata from the final round. It does not add another usage charge. A run that ends without a final answer can already have incurred round costs and applied approved edits.

## 12. HTTP API reference

The default base URL is `http://127.0.0.1:8000`. FastAPI serves [interactive schemas](http://127.0.0.1:8000/docs) and [OpenAPI JSON](http://127.0.0.1:8000/openapi.json). The inventory below, [training operations](#17-local-gemma-training) and [learning operations](#18-learning-and-shadow-comparisons) cover 52 application operations. They exclude documentation routes and static assets.

Use `Content-Type: application/json` for JSON bodies. Send `X-TokenWise: 1` on all non-GET `/api` requests for consistency. The server currently enforces it on the included management routers and preview. The direct chat deletion and turn revision handlers omit it. The `/v1` endpoints also omit it. Any local client can supply this header.

The completion endpoint supports text only. Clients that require a key can use a dummy value. Select a TokenWise alias in the client and configure the real provider key in Connections. Native tool calls, image inputs and audio inputs are outside this API contract.

### Completion contract

| Field | Meaning |
| --- | --- |
| `model` | Required alias `local`, `cloud` or `auto`. Actual model selection is server-side. |
| `messages` | Nonempty array of objects with string `content` and a `user`, `assistant`, `system` or `developer` role. Saved requests require exactly one new `user` message. |
| `stream` and `stream_options` | Default is JSON. Set `stream: true` for SSE and `stream_options.include_usage: true` for a separate usage packet. |
| `temperature` and `max_tokens` | Optional provider generation settings. Auto defaults temperature to zero for math, JSON, rewriting, Python and Python fixes unless overridden. |
| `response_format` | `{"type":"json_object"}` requests structured handling. The backend skips forwarding this option when the active cloud profile is Anthropic. |
| `conversation_id` | Optional UUID. Generate a new one per saved conversation and reuse it for subsequent messages. |
| `project_id` | Optional positive integer. Omit for Personal. Supply as a body field for completions and previews. |
| `retry_of` | Earlier turn ID in the same saved conversation. Include the desired prompt in `messages`. |
| `use_memory` | Defaults on for saved requests and off for stateless requests, subject to the global switch. |
| `expected_provider` | Optional cloud provider ID to detect a change between client configuration and sending. |
| `allow_cloud` | Defaults to true. Set false to prohibit a cloud attempt for that request. If Auto needs cloud, it can return 409. |
| `editor` | Optional `{language, filename, code, action}`. Requires project and conversation IDs. Filename is a basename. Action is `ask`, `explain` or `fix`. |

### Examples

In a shell with the backend running, define the base once. The first two calls work without a chat model on a fresh installation. The first call lists aliases. The second previews a decision without generating an answer.

```sh
BASE=http://127.0.0.1:8000
curl -sS "$BASE/v1/models"

curl -sS "$BASE/api/routing/preview" \
  -H 'Content-Type: application/json' -H 'X-TokenWise: 1' \
  -d '{"model":"auto","messages":[{"role":"user","content":"12.5% of 400"}]}'
```

Preview returns `task`, `reason`, `mode`, `model` and `available`. The last field signals a local plan or a configured cloud key and model. It does not probe live generation or enforce final cloud permission. The preview can compute and cache embeddings without adding turns, usage or model evaluations.

To try a saved operation without a model, generate a fresh ID and ask for saved rules. This creates a visible Personal turn and may display private rules in your terminal.

```sh
CHAT=$(python3 -c 'import uuid; print(uuid.uuid4())')
curl -sS "$BASE/v1/chat/completions" \
  -H 'Content-Type: application/json' \
  -d "{\"model\":\"auto\",\"allow_cloud\":false,\"conversation_id\":\"$CHAT\",\"messages\":[{\"role\":\"user\",\"content\":\"What are my rules?\"}]}"
curl -sS "$BASE/api/chats/$CHAT"
```

For a stateless Local request with streaming and usage, first make sure the chosen Ollama tag is available.

```sh
curl -N "$BASE/v1/chat/completions" \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "local",
    "messages": [{"role":"user","content":"Explain recursion in one sentence."}],
    "stream": true,
    "stream_options": {"include_usage": true}
  }'
```

### Response handling

- A regular response has `object=chat.completion`, `choices[0].message.content`, `finish_reason` inside the choice, top-level `usage` and `tokenwise` metadata.
- SSE sends `data:` JSON lines separated by blank lines. Append `choices[0].delta.content` when present. The finish packet includes `tokenwise`. A requested usage packet has `choices: []`. The stream ends with `data: [DONE]`. Handle an in-stream `error` before accessing choices.
- `tokenwise` can include `mode`, `requestedMode`, `provider`, concrete `model`, `reason`, `task`, `elapsedMs`, `fallback`, `usage`, `cost`, a saved `id`, `retry_of`, `editorAction`, `memoryIds`, `learned` and `savedExample`. The top-level model is the resolved alias. Token counts or cost may be `null`.
- Management errors generally use `detail`. Provider errors use `error.message` with `error.type=provider_error`. The validation handler deliberately returns generic HTTP 422 details. Treat a stream without final metadata as incomplete even if some text arrived.

### Operation inventory

For project-scoped chat, turn, memory and routing management, use `?project_id=<id>` where applicable. Policy and memory-switch writes are global. For create and update operations, send the full desired object. Some successful mutations return JSON `null`.

| Method | Path | Request or result |
| --- | --- | --- |
| GET | `/v1/models` | Three alias descriptors |
| POST | `/v1/chat/completions` | Text completion as JSON or SSE |
| GET | `/api/chats` | Project chats, most recently updated first |
| GET | `/api/chats/{chat}` | Ordered turn history for a UUID |
| DELETE | `/api/chats/{chat}` | Delete project-scoped chat and linked memories |
| PATCH | `/api/turns/{turn}` | Optional nonempty `answer` and/or `rating` of −1, 0 or 1. Returns `savedExample`. |
| GET | `/api/search` | Required `q` of 1–200 characters, cross-project matches |
| GET | `/api/savings` | Global totals, missing counts and seven-day trend |
| GET | `/api/projects` | Named projects, instructions and sharing flags |
| POST | `/api/projects` | `name` of 1–64 characters, optional `instructions` up to 4,000 and `share` boolean |
| PUT | `/api/projects/{item}` | Replace a named project’s fields |
| DELETE | `/api/projects/{item}` | Delete project and dependent data |
| GET | `/api/templates` | Built-in and custom templates |
| POST | `/api/templates` | `name` up to 64 characters, `command` matching `^[a-z][a-z0-9_-]{0,31}$`, `body` of 1–8,000 characters |
| PUT | `/api/templates/{item}` | Replace custom template |
| DELETE | `/api/templates/{item}` | Remove custom template |

| Method | Path | Request or result |
| --- | --- | --- |
| GET | `/api/memory` | Global enabled status, scoped items and embedding model name |
| POST | `/api/memory` | `kind` and `content`. A preference or rule allows 600 characters. Examples require `prompt` up to 4,000 and `content` up to 8,000. |
| PUT | `/api/memory/{item}` | Keep the same kind, replace text and clear cached embedding |
| DELETE | `/api/memory/{item}` | Remove a scoped entry |
| POST | `/api/memory/{item}/accept` | Approve a pending automatic example |
| PUT | `/api/memory/options` | `{"enabled":false}` pauses globally. Use `true` to resume. |
| GET | `/api/routing` | Model, current policy, task checks and project feedback |
| PUT | `/api/routing` | `strictness` and integer `timeout` in seconds |
| POST | `/api/routing/evaluate/{task}` | Run the two checks for one task ID and return a report |
| POST | `/api/routing/preview` | Auto completion body, first decision only |

| Method | Path | Request or result |
| --- | --- | --- |
| GET | `/api/config` | Active profile, local tag and sanitized provider profiles |
| PUT | `/api/config` | Required `local` tag. When changing cloud settings, supply `cloud` model, optional `provider`, `key` or `removeKey` and both prices if desired. Omitting both price fields with a cloud model clears its prices. |
| POST | `/api/cloud/models` | `provider` and optional unsaved `key`. Returns visible filtered model IDs. |
| POST | `/api/cloud/test` | Check the saved active model’s visibility |
| GET | `/api/ollama` | Installation, connection, models, chat models and current setup progress |
| POST | `/api/ollama` | `action` of `install`, `start`, `pull` or `cancel`. Supply `model` for a specific pull. |
| GET | `/api/ollama/library` | Optional `q` up to 120 characters and zero-based `page`. Returns variants, `more`, `partial` and `stale`. |
| GET | `/api/ides` | Detected IDE IDs, names and `extensionReady` |
| POST | `/api/ides/install` | Detected IDE `id`. Runs its CLI with the packaged VSIX and `--force`, with a 90-second timeout. |
| POST | `/api/editor/link` | 64-character lowercase hexadecimal `fingerprint`, `name` and optional existing `project_id` |
| POST | `/api/editor/inline` | `project_id`, `language`, `prefix` and optional `suffix`. Returns insertion text and, for a suggestion, UUID and model. |
| POST | `/api/editor/outcome` | `id`, `project_id`, `model`, `language` and `outcome` of `accepted`, `rejected` or `edited` |
| GET | `/api/editor/outcomes` | Required `project_id` query parameter. Returns counts by outcome. |
| POST | `/api/editor/agent/finalize` | `project_id`, `conversation_id`, `prompt` up to 6,000 characters, `answer` up to 32,000 and `meta` including mode and model |

## 13. Privacy and operational boundaries

The most useful privacy question is **which message list reaches which model**. The app constructs different lists for local generation and ordinary cloud generation. A cloud fallback starts from the original messages, including any current editor attachment, then applies the project’s sharing rule. It excludes the discarded draft, calculator guidance, injected memory note and local task hints.

| Data | Saved locally | Can appear in cloud requests? |
| --- | --- | --- |
| Saved user prompts, web file pastes and replies | Plaintext in `turns` | Yes, including earlier visible turns and edited replies |
| Direct Auto memory operations | Visible turns and applicable memory rows | These turns are skipped during history reconstruction. A user can still repeat their content. |
| Retrieved preferences, rules and examples | SQLite, including cached example vectors | The backend injects them only into local prompts. Earlier visible answers may reflect them. |
| Project instructions | SQLite | Ordinary chat uses the share switch. The workspace agent also embeds instructions directly in its own system message. |
| Editor attachment | Temporarily in the extension and request body | Yes, after approval in the editor. Generated or edited answers may preserve source text. |
| Agent file reads and tool results | Agent session context, with the final visible answer saved | Yes, within a cloud-approved agent run |
| Inline source window | Transient input to Ollama | No cloud adapter on this path. The configured Ollama address determines where it goes. |
| Usage records | SQLite independently of turn deletion | The ledger itself is used for local reporting. |
| Saved provider keys | Backend environment or `.env` | Used for the corresponding provider’s authenticated requests. Stored keys are omitted from configuration responses. |

Host validation allows `localhost`, `127.0.0.1` and `testserver`. Middleware sets `X-Frame-Options: DENY` and marks `/api/` responses `no-store`. These controls leave the application accessible to local processes. In particular, management endpoints can change settings, install software and delete data. Keep the server private and use a trusted local account.

**Before sharing a conversation**, review the whole history, attachments and project settings. **Before sharing a repository**, exclude `.env`, `*.sqlite3*`, private source material and generated reports that contain sensitive data. Credential patterns are heuristics. Manual memories, feedback, pasted prompts and model output can still contain sensitive information.

Local chat uses whatever server `OLLAMA_BASE_URL` identifies. Use a trusted loopback Ollama instance for on-device processing. Even during a Local workflow, tasks such as library browsing, installation, downloading models or refreshing cloud catalogs can make separate external requests.

## 14. Performance and optimization

### Optimizations already implemented

| Mechanism | Work avoided or bounded | Trade-off |
| --- | --- | --- |
| SQLite memory actions | Standalone save and recall requests can skip model inference entirely. | Recognition relies on a limited set of phrases. |
| Task-specific routing | Approved local tasks can avoid cloud calls. Model checks are reused by tag and task. | Incorrect classifications or two weak probes can lead to a poor choice. |
| Context selection | Independent requests can drop older turns. Arithmetic keeps only necessary instructions and a verified expression. | The history is loaded before trimming. Incorrectly dropping a reference can lose context. |
| Local validation | Buffering prevents rejected text from entering a visible answer or the cloud prompt. | The user waits for the whole local draft. Fallback adds cloud latency afterward. |
| Bounded recall | Recent candidates, lexical scoring, cached vectors, short timeouts and small embedding batches constrain lookup work. | Older useful examples may be missed. A cold cache populates incrementally. |
| SQLite projections and indexes | Provider context omits UI-only history indicators. Feedback considers a 500-turn window and limits explicit outcomes. | Full history, search and usage reporting can still grow with the database. |
| Concurrent model discovery | Five-way capability batches, per-family locks, cached HTML results and stale responses reduce repeated requests. | Published model information can lag behind the upstream site. |
| Lazy rendering | React loads the reply renderer separately. The welcome canvas redraws when the theme changes. | The first displayed reply incurs a deferred JavaScript load. |
| Debouncing and cancellation | Chat search waits 140 ms, library text search waits 350 ms, inline suggestions wait 450 ms. Obsolete requests can be aborted. | Client cancellation cannot guarantee that an upstream service stops all work. |
| Polling limits | Browser savings refresh every 15 seconds while visible. The editor checks every 30 seconds while focused. Cloud catalogs refresh after five minutes and on visibility changes. | Repeated full savings calculations become increasingly expensive as the log grows. |

### Measurements from this checkout

A production build emitted a **99.27 kB gzipped entry script**, a **107.24 kB gzipped deferred Reply script** and **10.42 kB gzipped CSS**. These are Vite’s build estimates for this checkout, excluding fonts, HTML and request overhead. To reproduce them, run `npm run build` in `frontend` and compare the gzip column. Deferring Reply shifts a substantial download until a reply is rendered.

The following local measurements use temporary SQLite data only. Values are median milliseconds per function call. They exclude HTTP, the browser and model inference. They illustrate scaling on one machine and should not be used as deployment targets.

| Turns and usage rows, each | `workspace.search` with no matches | `savings.stats` | `outcomes.signals` for one task |
| ---: | ---: | ---: | ---: |
| 100 | 0.35 | 0.49 | 0.33 |
| 1,000 | 1.69 | 3.23 | 0.59 |
| 10,000 | 21.52 | 34.72 | 0.72 |
| 50,000 | 83.34 | 172.66 | 0.58 |

**Method.** Use Python 3.14, a fresh file initialized by `storage.init()` and Personal turns grouped into chats of ten. Each turn has a 100-character ASCII prompt, 500-character ASCII answer and local `explain` metadata for a single model. Every fifth turn has a positive rating. Pair each turn with one same-day, completed local usage row with its own root and known counts and prices. Warm each function once, then time seven sequential calls with `time.perf_counter()` including connection setup. The feedback measurement omits prompt-specific lookup.

**Interpretation.** The 50-result search limit caps the response size, while a no-match search still inspects the stored text. Savings iterates the entire ledger in ID order and holds state for every distinct task root. The bounded feedback query stays comparatively stable. The savings scan is the first place to investigate if regular polling becomes noticeable on a large installation.

### Proposed improvements in priority order

These are engineering recommendations. They describe work beyond the current implementation.

| Priority | Proposed change | How to verify it |
| --- | --- | --- |
| 1 | Cache savings summaries by ledger revision and UTC date, then consider incremental per-root balances and daily totals. | Replay retry chains, missing prices, automatic fallback and midnight rollover. Compare every field against `savings.stats()` and time repeated reads. |
| 2 | Reduce search work with an indexed candidate stage if measurements justify it. Preserve literal Unicode substring matches and recent-hit ordering. | Compare results against the existing `casefold` implementation for short queries, punctuation, non-ASCII text, edits and deletions. |
| 3 | Fetch only the context required for independent Auto tasks where possible. Keep a complete reconstruction path for full-history references, retries and fallback. | Compare exact provider message lists in regression tests and measure rows read, memory use and time to first visible text. |
| 4 | Profile long response rendering. Consider memoizing completed turns and batching incoming deltas per animation frame. | Measure React commits and frame time on a long conversation. Verify cancellation, code blocks and final metadata. |
| 5 | Measure connection setup and event-loop delays before introducing reusable HTTP clients or offloading synchronous database work. | Compare cold and warm latency, connection cleanup, cancellation and credential isolation across providers. |

To evaluate Auto itself, use the same prompt set and model tag across policies. Separate cold starts from warm runs. Record local acceptance, direct cloud decisions, rejected drafts, time to first visible text, total elapsed time, token counts, prices and a human quality rating. Compare median and 95th-percentile latency. A higher local share can coexist with worse latency or answer quality.

## 15. Testing and troubleshooting

### Verification commands

Run from the repository root after installing the dependencies in section 3.

```sh
(cd backend && uv run python -m pytest -q)
(cd frontend && npm run build && npx playwright install chromium --only-shell && npx playwright test)
(cd extension && npm test)
```

| Suite | What it exercises |
| --- | --- |
| [Backend API tests](backend/tests/test_api.py) | Mocked provider streams, pricing, migrations, settings, project isolation, fallback, memory, catalogs, local setup, editor linking, inline outcomes and agent finalization |
| [Intent tests](backend/tests/test_intent.py) | Supported and ambiguous prompts, transformations, numeric follow-ups, strict JSON and syntax validation |
| [Browser tests](frontend/tests) | Chat, responsive layout, offline recovery, setup, savings, providers, library, memory, routing, projects, templates and a simulated editor webview |
| [Extension client tests](extension/tests/client.test.cjs) | Fragmented UTF-8 streams, incomplete replies, replacement extraction, savings formatting, file filters and inline context bounds |
| [Optional extension host test](extension/tests/host.cjs) | Command activation, real webview readiness, selection review, editing and stale-source refusal inside a disposable IDE workspace |

[Playwright configuration](frontend/playwright.config.ts) starts `rtk uv run uvicorn app.main:app --port 8124` from `backend`. Both `rtk` and `uv` need to be on the test runner’s PATH. The test server uses a temporary database, a dummy cloud key and a disconnected Ollama address. Build the frontend first because browser tests load static files from FastAPI. The tests simulate providers and setup. They do not establish live account permissions or download a production model. The optional host test needs a disposable workspace with a two-line `demo.py` and runs separately from `npm test`.

### Symptom guide

| Symptom | Check first | Likely resolution |
| --- | --- | --- |
| `/api/config` works but `/` is missing | Existence of `frontend/dist/index.html` when the backend imported `main.py` | Build the UI and restart the backend. |
| Browser development requests fail | Vite proxy target, backend port and host | Run the API on `127.0.0.1:8000` or align the proxy and extension settings. |
| HTTP 400 or 422 | Request body, role, alias, UUID, project ID and saved message count | Compare against `/docs`. Use one user message for saved chat and omit project ID for Personal. |
| HTTP 403 on a management action | `X-TokenWise` header | Send `X-TokenWise: 1` on mutations and preview. |
| HTTP 409 | Project ownership, provider selection, cloud permission, duplicate names or a running setup job | Read the returned error, refresh state and retry only the intended action. |
| HTTP 502 or an SSE error | Ollama availability, exact tag, chat capability, cloud key and model permissions | Verify Connections and try a short manual request in the intended mode. |
| HTTP 503 for inline or IDE setup | Local model responsiveness or a missing VSIX | Check Ollama or rebuild the extension package. |
| Auto goes directly to cloud | Preview reason, model checks, prompt type, feedback and character budget | Evaluate the relevant task or use Local when cloud use is unacceptable. |
| Auto starts local but ends in cloud | `tokenwise.reason`, `fallback` and timeout | Inspect failed output checks or model speed. Raising timeout only addresses slow generation. |
| A memory item is missing from a reply | Project, pause switch, pending state, originating chat and similarity | Approve relevant examples and test from a different chat. Check `memoryIds`. |
| Savings look incomplete or negative | Usage, rates at request time, linked retries and UTC day | Inspect `missing` and `unpriced`. A cloud retry can reverse prior credit. |
| An editor change cannot be applied | Document version, active repository, selected range and number of fenced blocks | Reattach current source and request one replacement. |
| Browser suite fails at startup | `rtk`, uv, Chromium, free port 8124, local socket permissions and built UI | Resolve the failing prerequisite before interpreting a startup error as a failed UI assertion. |

## 16. Extending the project

### Add a task to Auto

1. Add positive examples and nearby ambiguous cases to [test_intent.py](backend/tests/test_intent.py). Decide whether the task needs independent, recent or full history.
2. Update [intent.py](backend/app/intent.py) or the editor classifier. Add the task ID, label and two synthetic probes in [routing.py](backend/app/routing.py).
3. Define prompt hints, local options, probe matching and actual draft validation separately. A fixed expected probe answer usually cannot validate a real user request.
4. Exercise preview, approved local output, timeout, malformed output, permission denial, fallback, feedback and retry behavior. Check the browser’s task report and ensure probes leave history and savings unchanged.

### Add a cloud provider

Extend the provider type and profile fields, sample environment, fixed endpoint registry, discovery pagination and authentication. Add generation translation, stream parsing, finish mapping, token normalization and pricing tests. Review the connection form and labels. Test model switching, key removal, missing counts and the rule that a cloud fallback receives the original context without a rejected draft.

### Change persistence or client contracts

Add compatible startup migrations alongside the table owner and test both fresh and legacy databases. Preserve Personal’s null project ID, cascade behavior and independent usage history. For response changes, check `main.py`, the browser’s [api.ts](frontend/src/api.ts), the extension’s [client.ts](extension/src/client.ts), the webview and both streaming test suites together.

### Review checklist

- Does the change preserve explicit Local mode and `allow_cloud: false` on every path?
- Are project instructions, tool results and attachment contents sent only where intended?
- Do preview and the first live routing decision use the same policy?
- Can a failed or interrupted draft appear in history, accepted examples or cloud context?
- Do usage totals remain correct after retries, deletion, missing counts and price changes?
- Do both clients handle a provider error before the first delta and after streaming begins?
- Have you rebuilt any served browser assets or packaged extension affected by the change?

## 17. Local Gemma training

The [Training dashboard](frontend/src/components/Training.tsx) fine-tunes the installed `gemma3:1b` Ollama text model on the CPU. It can train this base even if another model is selected in Connections. This implementation targets the 26-block, 1,152-dimensional Gemma 3 1B GGUF with its corresponding tokenizer and chat format. Other architectures need their own model support.

```mermaid
flowchart TB
    A["Selected project examples"] --> B["Check revisions, content and eligibility"]
    B --> C["Split by distinct prompt"]
    C --> D["Tokenize and cache frozen Gemma activations"]
    D --> E["Evaluate unchanged base at epoch zero"]
    E --> F["Optimize rank 8 LoRA on training answers"]
    F --> G["Score training and validation tokens separately"]
    G -->|More epochs| F
    G -->|Done| H{"Lower loss than base?"}
    H -->|No| I["Keep metrics only"]
    H -->|Yes| J["Save best checkpoint in SQLite"]
    J -->|Explicit activation| K["Merge FP16 projection into a new GGUF"]
    K --> L["Import under a separate Ollama tag and check startup"]
    L -->|Success| M["Project Local override"]
    M -->|Restore default| N["Configured Local model"]
```

### Dataset and attribution

[training.py](backend/app/training.py) joins example memories to their originating turn when one exists. The dashboard shows the actual prompt and target, memory ID, source, timestamp, originating model, provider, task, rating, edit flag and link to the original chat where available. Examples manually entered in the UI or supplied via a direct save-example command are user-provided. Approving cloud-generated text can make it eligible for a later local run. Check the source and your rights to use it first.

Only selected examples in the current project are eligible. A server-generated revision fingerprint catches edits since review. Pending automatic examples, empty text, detected secrets or pasted file patterns, rejected answers and memory acknowledgments are excluded. Filters are heuristics. Training only receives the saved pair as model input, without the surrounding chat, project instructions or other memories. Each example has its own causal attention mask. Source records document training inputs. They cannot attribute an arbitrary generated sentence to a particular example or explain the original Gemma pretraining corpus.

### Optimization and evaluation

- [training_worker.py](backend/app/training_worker.py) verifies the installed base file digest from the Ollama manifest. It runs in a separate process with up to four BLAS threads. The application allows a single training or deployment job at a time. The dashboard polls progress and can stop training. Startup marks interrupted jobs and retains earlier completed checkpoints.
- Each run uses 1–16 selected pairs and 1–20 full-batch epochs. Normalized duplicate prompts are rejected. After sorting prompts by a deterministic digest, the first `floor(count / 5)` examples are reserved for validation. No validation token contributes a gradient. A small or closely related set can still give a misleading estimate of generalization.
- The worker caps each pair at 512 input positions and each run at 2,048 input positions and 768 target tokens. It refuses oversized data. The chat prefix and answer end marker count toward these limits.
- [gemma.py](backend/app/gemma.py) reads the GGUF vocabulary and scores, runs the frozen transformer once and caches activations needed for the last projection. The trainable residual is `(X @ A) @ B` added to the original projection. A has shape 6,912 × 8 and B has shape 8 × 1,152. Together they contain 64,512 trainable parameters. A uses seed 42 and B starts at zero. Adam uses a learning rate of 0.005.
- The trainer computes next-token cross-entropy over the full vocabulary in blocks of 8,192 rows. A running maximum, sum of exponentials and weighted embedding sum bound working memory. Gradients flow through the final normalization layers to the two low-rank matrices. Prompt positions are excluded from the objective.
- Epoch zero scores the original model. The lowest validation loss wins when there is a validation set. Otherwise the lowest training loss wins. The base wins ties. The worker saves an NPZ checkpoint only on improvement. Token accuracy counts correct top predictions with the true preceding answer tokens provided, including the end marker. The per-example view compares epoch zero to the selected epoch.

### Deployment, rollback and retention

Training leaves the serving model unchanged. Activation verifies the same base digest, merges the chosen update into `blk.25.ffn_down.weight` and writes an FP16 replacement into a separate GGUF. All other tensor bytes are copied. The worker adjusts the GGUF offsets for the larger projection. The backend uploads this local file to loopback Ollama, creates a distinct `tokenwise-ft-…:latest` tag with the base chat template and tests generation before switching the project override.

Only explicit `model="local"` requests for the same project use the override. The response includes `tokenwise.trainingRun`. Auto, its model checks, inline completion and Cloud retain their original choices. The model comparison tool sends the same isolated prompt to both local tags sequentially with temperature zero and a 128-token maximum. Comparison and training do not add chat turns or savings credit.

| Table | Stored data and lifetime |
| --- | --- |
| `training_runs` | Project, timestamps, base digest, stage, epochs, percentages, split scores, per-example metrics, best epoch, checkpoint bytes, generated tag, activation and errors. One active run per project including Personal. |
| `training_sources` | Run and memory IDs, split and a snapshot of source metadata. The text is read from the linked memory. Editing its text or deleting it invalidates dependent runs. |
| `training_cleanup` | Generated tags pending deletion. The backend retries cleanup every 15 seconds while running. |

Deleting a project, chat, turn-linked example or manually created source can remove dependent checkpoints. A retry can remove its source example. Deactivating a model preserves its installed tag for reuse. Deleting a run queues removal of the installed tag. Ollama is a separate shared service and can retain files or loaded weights independently. A backup of SQLite alone does not restore an installed tag. Keep the matching base and checkpoint available for reactivation. Protect any copies as sensitive data.

### Training operations

Use `?project_id=<id>` for a named project. Omit it for Personal. All mutations need `X-TokenWise: 1`.

| Method | Path | Behavior |
| --- | --- | --- |
| GET | `/api/training` | Dataset, eligibility reasons, revisions, base readiness, runs, progress, metrics and cleanup count |
| GET | `/api/training/active` | Active run ID and tag, or null |
| POST | `/api/training/runs` | Send `examples` as a list of `{id, revision}` from the latest dashboard and optional `epochs`, default six. Returns HTTP 202 with a run ID. |
| POST | `/api/training/runs/{run}/cancel` | Stop an active training worker |
| POST | `/api/training/runs/{run}/activate` | Start merging and installing a checkpoint. Poll the dashboard until the run is active or shows an error. |
| POST | `/api/training/runs/{run}/compare` | Send `prompt` of 1–2,000 characters for an installed checkpoint. Both results include text and truncation status. |
| POST | `/api/training/deactivate` | Restore the configured model for this project |
| DELETE | `/api/training/runs/{run}` | Delete a stopped run and its checkpoint, retaining the source examples |

[Backend training tests](backend/tests/test_training.py) check the analytical gradient numerically, validation isolation, best-epoch selection, approval and revision checks, provenance, cancellation, project scoping, rollback and deletion. [Browser tests](frontend/tests/training.spec.ts) exercise example creation, the review workflow, metric charts and comparison. They do not require model weights. For a live smoke test, use a disposable project and a synthetic prompt with an invented answer. Compare the installed checkpoint against the base without memory, then restore the default and remove the test run. A memorized answer proves that weights changed. Use fresh, varied evaluation prompts before deploying a model for everyday work.

## 18. Learning and shadow comparisons

[Learning](frontend/src/components/Learning.tsx) links the source chat, the model's response, a review decision, the approved example and its completed runs. The [backend](backend/app/coach.py) discovers candidate answers and compares models. A separate [Training](#17-local-gemma-training) action updates weights. Approval also makes the example eligible for ordinary local Memory retrieval.

```mermaid
flowchart TD
    C[Saved cloud reply including Auto fallback] --> S[Save turn and ordinary Memory entries]
    S --> F{Eligible for Learning?}
    F -->|Yes| D[Discovery and duplicate checks]
    F -->|Shadow enabled| J[Bounded in-memory queue]
    J --> L[Loopback Ollama with project Local model]
    L --> E[Format and arithmetic checks]
    D --> Q[Ranked review queue]
    E --> Q
    E --> V[Side-by-side vote]
    V --> Q
    Q -->|Approve| M[Linked Memory example]
    M -->|Select exact revisions| T[Training]
    T --> B[Baseline and best epoch by task and split]
    B --> A[Skills dashboard]
    V --> A
    E --> A
    S --> A
    R[Auto qualification results] --> A
```

### Discovery and review

Each project, including Personal, starts with discovery on and shadow mode off. Both require Memory. [Chat completion](backend/app/main.py) indexes new, successfully stopped cloud responses in a SQLite savepoint. A discovery exception rolls back the indexing work independently of the chat. There is no historical replay. A direct cloud retry can qualify even when the ordinary Memory flow skips automatic capture for retries. Local answers, editor requests, stateless calls and requests opting out of Memory bypass discovery and shadow inference.

The filters check for empty or oversized text, credential and file markers, explicit opt-outs, greetings, memory commands and recognized time-sensitive or sensitive tasks. Discovery requires a prompt classified as independent, an answer that passes local structural checks, and a pair absent from the project's other examples and review candidates. The prompt cap is 4,000 characters and the answer cap is 8,000. These heuristics can miss private information, dependence on conversation history and factual errors. Check that the prompt makes sense by itself and that you can train on the response.

The first applicable rule sets priority. The numbers order the queue and do not express a probability of correctness.

| Signal | Priority |
| --- | ---: |
| Reviewer prefers cloud | 100 |
| Reviewer chooses local, tie or neither | 0 |
| Local output fails a check passed by cloud | 95 |
| Both results pass arithmetic verification or agree on text or JSON | 5 |
| Auto fell back to cloud | 90 |
| Cloud answered a retry | 85 |
| Positive chat rating | 80 |
| Different answers without a verdict | 50 |
| Other eligible pair | 30 |

Approval promotes an existing automatic example or creates a linked example for a short reply or retry. A matching example already accepted in chat or Memory appears as approved. A changed pair is excluded from the handoff. Dismissing a suggestion leaves the underlying Memory entry untouched. The Approved filter preselects up to 16 distinct eligible prompts from the displayed skill, newest first. Training rechecks revisions and ownership. The user controls the run and deployment separately.

### Shadow execution and retention

One asynchronous worker accepts four waiting jobs in addition to its current job. Chat never waits for local generation. Each job uses the cloud conversation as assembled by TokenWise, including any shared project instructions. It adds no retrieved Memory or unshared project rules. The model is the project's active Local tag at enqueue time or the configured Ollama model. This tests that model on the same input. Auto can use a different model, context, calculator and output budget.

- The worker requires a loopback HTTP address, ignores proxy environment variables, checks installed Ollama tags and rejects remote tags. It calls `/api/chat` with temperature zero and a 384-token generation limit. Structured requests use JSON mode.
- The context cap is 6,500 characters. A full queue, sensitive context, active training or deployment, unavailable model, timeout or unsuitable result can skip a comparison. The total inference timeout is 30 seconds. The worker makes no extra cloud call, appends no chat message and adds no entry to Savings. Background inference can contend for CPU, memory or GPU with other local requests.
- `learning_settings` stores the two project switches. `learning_reviews` references a unique source turn. It stores decision, job state, local tag, local answer, elapsed milliseconds, comparison, explanation and vote. The original cloud prompt and answer come from the turn. The queued conversation exists in process memory. Interrupted jobs are marked skipped at startup.
- The project retains at most 200 review records. Removal of linked examples, including pruning pending automatic examples beyond Memory's 100-entry limit, can shorten this window. Changing the original reply, rejecting it, retrying successfully or deleting its chat invalidates the linked review. Project deletion cascades to settings and reviews.
- Pausing Memory or disabling shadow mode prevents pending results from being saved. An Ollama request already in flight may finish. **Clear comparisons** erases local results and votes for the entire project and removes comparison-only entries. The switches, retained candidate decisions, chats, Memory and runs remain intact. Stored answers are plaintext in SQLite and can also exist in backups.

### Reading skill evidence

| Dashboard signal | Meaning |
| --- | --- |
| Local checks | Current tag's shared Auto probes, including expiration. An untested task has no qualification result. |
| Local and cloud counts | Up to 500 recent project turns. Local counts use the selected tag. Cloud counts include manual and Auto calls. Memory-only and agent turns are omitted. |
| Feedback and fallbacks | Local edits, downvotes and retried local turns each contribute at most one negative signal per turn. Cloud rescues count project-wide Auto fallbacks. Failed probes, fallbacks, negative feedback and shadow gaps move weak areas upward. |
| Shadow gaps | Cloud wins and unvoted local check failures for the selected tag. A vote overrides the automatic comparison. Local wins, ties, equal text, equal JSON and verified calculations form the agreement group. Remaining outcomes are inconclusive. |
| Answer loss | Mean example loss for a task at epoch zero and at the run's selected epoch, calculated separately per split. The latest available validation measurement takes precedence over training fit within 30 completed project runs. Run IDs identify which checkpoint supplied the evidence. |

A gap is a reason to inspect a pair. A format check can detect broken Python or invalid JSON but cannot establish the factual truth of either answer. Different wording stays inconclusive until a reviewer votes. Lower training loss may reflect memorization. Validation samples also participate in checkpoint selection. Use fresh questions to evaluate broader improvement.

### Learning operations

Use `?project_id=<id>` for named projects and omit it for Personal. Mutations require `X-TokenWise: 1`. The browser refreshes every 1.8 seconds while pending comparisons are visible in the report.

| Method | Path | Behavior |
| --- | --- | --- |
| GET | `/api/learning` | Model and active run, switches, skill evidence, queue and shadow records with source references |
| PUT | `/api/learning/options` | Set both `discover` and `shadow` as booleans |
| POST | `/api/learning/reviews/{item}` | Send a single `action` of `approve`, `dismiss`, `restore`, `local`, `cloud`, `tie`, `neither` or `clear`. Clear removes one vote. |
| DELETE | `/api/learning/shadows` | Clear the project's shadow comparisons and votes, including pending results |

[Backend tests](backend/tests/test_coach.py) cover filtering, isolation, background execution, overload, approval, feedback, deletion, loopback constraints and split metrics. [Browser tests](frontend/tests/learning.spec.ts) cover persisted project switches, voting, responsive layout and transfer of selected revisions to Training.

