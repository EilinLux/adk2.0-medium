# ADK 2.0 101: Agent Developer Kit Implementation

This repository contains the codebase and architecture blueprints for the **ADK 101** tutorial series published on Medium by *Zelda Ailine Luconi*. 

You can access the full series list and updates directly on Medium:
📚 **[Medium Article Series List](https://medium.com/@ailluzdatascience/list/agent-developer-kit-adk-5d957c62e9a9)**

The project demonstrates how to move away from fragile, notebook-bound AI prototypes and build production-grade, event-driven AI agents using **Google's Agent Developer Kit (ADK) 2.0** and agentic architecture best practices.


---

## 📑 Table of Contents

1. [🛣️ What is SostaApp?](#-what-is-sostaapp)
2. [🤖 Micro-Agent Directory (`06c-cloud-armor-load-balancer`)](#-micro-agent-directory-branch-06c-cloud-armor-load-balancer)
3. [🚀 Repository Structure & Branching Strategy](#-repository-structure--branching-strategy)
4. [🛠️ Core Agent Architecture & Medium Articles](#-core-agent-architecture--medium-articles)
5. [📦 Installation & Setup](#-installation--setup)

---

## 🛣️ What is SostaApp?

**SostaApp** is an intelligent highway stop-over (*sosta*) concierge built for travelers driving along the Italian highway network (*Autostrade*). Rather than relying on a single monolithic prompt, SostaApp is engineered as a **Digital Assembly Line** of specialized micro-agents that collaborate to:

* **Authenticate & Onboard Travelers:** Verify returning users by `user_id` or onboard new travelers by capturing their preferred language, dietary/allergen restrictions, and vehicle fuel/charging type.
* **Remember Context Across Trips:** Persist conversation sessions, long-term user profiles, and episodic trip memories in **Google Cloud Firestore** so drivers never have to repeat their vehicle specs or food allergies.
* **Recommend Optimal Highway Stops (*Soste*):** Calculate highway routes, query service stations in **BigQuery** via **MCP**, inspect restaurant menus and official PDF allergen sheets via **Hybrid Vertex AI RAG**, compute exact EV charging and meal splits via **sandboxed Python execution**, and redact sensitive PII via **Google Cloud DLP**.

---

## 🤖 Micro-Agent Directory (Branch `07a-tool-caching-and-session-scaling`)

* **Gatekeeper (`adk_agent_app`):** Authentication guardrail and entry-point orchestrator running on serverless **Cloud Run** (`adk-agent-dev-sosta-runner`), protected by Cloud Armor WAF and utilizing `@cached(ttl=600)` for user profile lookups.
* **Registratore (`adk_agent_app`):** Onboarding specialist. Collects culinary preferences, dietary restrictions, and vehicle specifications for new users.
* **Cameriere (`adk_agent_app`):** Session coordinator with **high-volume `FirestoreSessionService` (v2 Subcollections)**, `FirestoreMemoryService` (`preload_memory`), and IAM-authenticated A2A delegation (`CloudRunOIDCAuth`).
* **Suggeritore (`adk_agent_app_suggeritore`):** Internal A2A microservice (`adk-agent-dev-suggeritore-a2a` on Cloud Run). Orchestrates `RoutePlannerAgent`, `SosteSearchAgent` (backed by `@cached(ttl=3600)` BigQuery MCP), and `MenuCheckerAgent` (backed by `@cached(ttl=1800)` Firestore Food KB + `@cached(ttl=3600)` Vertex AI RAG).

### 📐 Branch Architecture Diagram (`07a-tool-caching-and-session-scaling`)

> **🆕 Highlight:** Dual-Backend **Tool Caching** (`@cached` with Redis / Google Cloud Memorystore + In-Memory TTL fallback) and **Session Subcollection Scaling** (`STORAGE_VERSION = 2` in `FirestoreSessionService`).
> Expensive BigQuery geospatial calculations, Firestore user profiles, and Vertex AI RAG corpus retrievals are cached with sub-millisecond retrieval times. Multi-turn conversation sessions bypass Firestore's hard 1MB single-document ceiling by isolating each turn event into `sosta_sessions/{session_id}/events/{event_id}`.
> *(🩷 Pink nodes = newly introduced in `07a-tool-caching-and-session-scaling` | 💙 Blue = Agents | 💚 Green = Data Sources | 💜 Purple = Protocols/Runtime)*

```mermaid
flowchart TD
    Client["🌐 Public Internet / Sosta Travelers"]

    subgraph Perimeter["🛡️ Edge Perimeter & Security (06c)"]
        FWD["Global Forwarding Rule & Load Balancer\n(External IPv4 :80 / :443)"]
        ARMOR["Cloud Armor Security Policy (WAF)\n(OWASP CRS v4.22 + Rate Limiting)"]
        NEG["Serverless NEG\n(Targets adk-agent-dev Cloud Run)"]
    end

    subgraph CloudRunMesh["☁️ Google Cloud Run Serverless Mesh"]
        CR_RUN["Service 1: sosta-runner\n(Gatekeeper, Registratore, Cameriere)"]:::agentNode
        CR_A2A["Service 2: suggeritore-a2a\n(A2A Protocol + Dynamic AgentCard)"]:::agentNode
        CR_MCP["Service 3: mcp-sse\n(FastMCP BigQuery Server)"]:::agentNode
    end

    subgraph CachingLayer["⚡ Dual-Backend Tool Caching & Storage Scaling (🆕 07a)"]
        CACHE["🆕 @cached Tool Decorator\n(Automatic Arg Normalization & TTL)"]:::newNode
        REDIS[("🆕 Cloud Memorystore Redis / Local TTL\n(Sub-millisecond Tool Cache)")]:::newNode
        V2_SUB[("🆕 Firestore Subcollections (v2)\nsosta_sessions/{id}/events/{ev_id}\n(Infinite Multi-Turn Scaling > 1MB)")]:::newNode
    end

    subgraph GCPData["🗄️ Managed GCP Data Plane"]
        FS[("🔥 Cloud Firestore\n(Application DB)")]:::dataNode
        BQ[("📊 BigQuery\n(db_soste)")]:::dataNode
        RAG[("🧠 Vertex AI RAG\n+ GCS PDFs")]:::dataNode
    end

    Client --> FWD
    FWD --> ARMOR
    ARMOR --> NEG
    NEG --> CR_RUN

    CR_RUN <-->|"A2A Delegation\n(CloudRunOIDCAuth)"| CR_A2A
    CR_A2A <-->|"MCP SSE Tool Execution\n(CloudRunOIDCAuth)"| CR_MCP

    CR_RUN --> CACHE
    CR_A2A --> CACHE
    CR_MCP --> CACHE

    CACHE <-->|"Cache Hit / Miss"| REDIS
    CACHE -.->|"Cache Miss Fallback"| FS
    CACHE -.->|"Cache Miss Fallback"| BQ
    CACHE -.->|"Cache Miss Fallback"| RAG

    CR_RUN <-->|"Save / Restore Sessions"| V2_SUB

    classDef newNode fill:#FFF0F5,stroke:#F73C6E,stroke-width:2.5px,color:#141414
    classDef agentNode fill:#E8ECFF,stroke:#3B49DF,stroke-width:2px,color:#141414
    classDef toolNode fill:#FFF8E6,stroke:#D97706,stroke-width:1.8px,color:#141414
    classDef dataNode fill:#ECFDF5,stroke:#059669,stroke-width:2px,color:#141414
    classDef protoNode fill:#F3E8FF,stroke:#7C3AED,stroke-width:2px,color:#141414
```

---

## 🚀 Repository Structure & Branching Strategy

To keep the codebase clean, isolated, and easy to follow, **each article in the Medium series corresponds to a dedicated Git branch** (e.g., `01-first-agent`, `02b-multi-agent-workflow`, `02c-graph-agent-workflow`, `03a-session-state`, `03b-session-service`, `03c-memory-service`, `03d-session-state-sostaapp`, `04a-evaluating-with-adk`, etc.).

### Why Branches Instead of Folders?

1. **True Point-in-Time Codebases:** Folders require duplicating setup files (`pyproject.toml`, configuration, environment setups) across directories or forcing a single overarching structure that might break for early articles. Branches preserve the exact snapshot of the repository as it existed at each step of the tutorial.
2. **Realistic Developer Experience:** Working across git branches mirrors real-world software workflows—you clone, switch branches, run, and experiment within a self-contained root environment.
3. **Clean Dependency Management:** Tools like `uv` or `pip` remain centered at the project root (`./`) without needing nested virtual environments or path hacks.
4. **Focused Diffs:** You can easily run `git diff branch-A branch-B` to see precisely what code was added or changed between two consecutive Medium articles.

---

## 🛠️ Core Agent Architecture & Medium Articles

| Medium Article & Milestone | GitHub Code Branch / Package | Key Concept Implemented |
| :--- | :--- | :--- |
| **#0: [Introduction to the Series](https://medium.com/google-cloud/adk2-0-101-0-introduction-to-the-series-42a36f19b077)** | Just Theory | Series overview, architecture blueprints, and prerequisites. |
| **#1: [LlmAgent Class and How to Run Agents](https://medium.com/google-cloud/adk2-0-101-1-llmagent-class-and-how-to-run-agents-7908277a35ed)** | [`01-first-agent`](https://github.com/EilinLux/adk2.0-medium/tree/01-first-agent) | Setting up the declarative system environment and Google ADK 2.0 `LlmAgent`. |
| **#2a: [Digital Assembly Line - 1st Pillar](https://medium.com/google-cloud/adk2-0-101-2a-digital-assembly-line-1st-pillar-f43b082509bb)** | Just Theory | Architectural foundation and assembly line patterns for multi-agent execution. |
| **#2b: [Sosta App as Multi-Agent Workflow](https://medium.com/@ailluzdatascience/list/agent-developer-kit-adk-5d957c62e9a9)** | [`02b-multi-agent-workflow`](https://github.com/EilinLux/adk2.0-medium/tree/02b-multi-agent-workflow) | Implementing Sosta's hierarchical multi-agent workflow (`Gatekeeper`, `Registratore`, `Cameriere`) and scoped tools. |
| **#2c: [Sosta as GraphWorkflow and Nodes in Multi-Agent Workflow](https://medium.com/@ailluzdatascience/list/agent-developer-kit-adk-5d957c62e9a9)** | [`02c-graph-agent-workflow`](https://github.com/EilinLux/adk2.0-medium/tree/02c-graph-agent-workflow) <br> ([`tests/02c-graph-agent-workflows`](https://github.com/EilinLux/adk2.0-medium/tree/02c-graph-agent-workflow/tests/02c-graph-agent-workflows)) | Refactoring loose LLM orchestration into a rigid Directed Acyclic Graph (`Workflow`) across 3 progressive test implementations:<br>• [**1. `agent_basic_graphworkflow`**](https://github.com/EilinLux/adk2.0-medium/tree/02c-graph-agent-workflow/tests/02c-graph-agent-workflows/agent_basic_graphworkflow): Naive graph (`START -> gatekeeper_agent -> router`) without a HITL pause—demonstrates *"The Silence of the Graph"* where execution skips waiting for user input.<br>• [**2. `agent_with_requestinput`**](https://github.com/EilinLux/adk2.0-medium/tree/02c-graph-agent-workflow/tests/02c-graph-agent-workflows/agent_with_requestinput): Adds a Human-in-the-Loop pause via `yield RequestInput(...)` (`START -> ask_user_for_id -> router`), passing raw user text to a deterministic router (succeeds on exact ID `"usr_12345"`, fails on natural sentences).<br>• [**3. `agent_with_requestinput_and_extractor`**](https://github.com/EilinLux/adk2.0-medium/tree/02c-graph-agent-workflow/tests/02c-graph-agent-workflows/agent_with_requestinput_and_extractor): Hybrid production pipeline (`START -> ask_user_for_id -> extractor_agent -> router`) combining `RequestInput`, an LLM semantic parser (`output_schema=UserExtraction`), and a deterministic Python router (`Event(route=...)`). |
| **#3a: [Digital Assembly Line - 2nd Pillar (Session & Session States)](https://medium.com/@ailluzdatascience/list/agent-developer-kit-adk-5d957c62e9a9)** | [`03a-session-state`](https://github.com/EilinLux/adk2.0-medium/tree/03a-session-state) <br> ([`tests/03a-session-state`](https://github.com/EilinLux/adk2.0-medium/tree/03a-session-state/tests/03a-session-state)) | Deep-dive into ADK's state mechanics across 6 progressive test scripts:<br>• [**1. `session_test_1_output_key.py`**](https://github.com/EilinLux/adk2.0-medium/blob/03a-session-state/tests/03a-session-state/session_test_1_output_key.py): `output_key` *without* `output_schema` (stores raw unstructured LLM text into `session.state`).<br>• [**2. `session_test_2_output_key_with_output_schema.py`**](https://github.com/EilinLux/adk2.0-medium/blob/03a-session-state/tests/03a-session-state/session_test_2_output_key_with_output_schema.py): `output_key` paired with a Pydantic `output_schema` (saves validated structured JSON into `session.state`).<br>• [**3. `session_test_3_output_schema_without_output_key.py`**](https://github.com/EilinLux/adk2.0-medium/blob/03a-session-state/tests/03a-session-state/session_test_3_output_schema_without_output_key.py): `output_schema` *without* `output_key` (returns structured JSON in the turn response while leaving `session.state` untouched).<br>• [**4. `session_test_4_output_key_with_output_schema_dict.py`**](https://github.com/EilinLux/adk2.0-medium/blob/03a-session-state/tests/03a-session-state/session_test_4_output_key_with_output_schema_dict.py): Nested dictionary extraction (`preferences: dict[str, Any]`) into `session.state["user_information"]`.<br>• [**5. `session_test_5_variable_injection.py`**](https://github.com/EilinLux/adk2.0-medium/blob/03a-session-state/tests/03a-session-state/session_test_5_variable_injection.py): Dynamic prompt templating via `{variable}` injection (plain `{user_information}`, scoped `{user:user_preferred_language}`, and optional `{special_notes?}`).<br>• [**6. `session_test_6_state_layers.py`**](https://github.com/EilinLux/adk2.0-medium/blob/03a-session-state/tests/03a-session-state/session_test_6_state_layers.py): End-to-end verification of ADK's 4 persistence scopes (`session`, `user:`, `app:`, and ephemeral `temp:`) across multiple users and sessions. |
| **#3b: [Session Service & Persistence Backends](https://medium.com/@ailluzdatascience/list/agent-developer-kit-adk-5d957c62e9a9)** | [`03b-session-service`](https://github.com/EilinLux/adk2.0-medium/tree/03b-session-service) <br> ([`tests/03b-session-service`](https://github.com/EilinLux/adk2.0-medium/tree/03b-session-service/tests/03b-session-service)) | Managing the `SessionService` lifecycle (CRUD), writing directly to live session state inside tools via `ToolContext`, swapping backends (`InMemorySessionService`, `DatabaseSessionService`, `VertexAiSessionService`), and extending `BaseSessionService` for custom enterprise stores:<br>• [**1. `session_service_1_inmemory.py`**](https://github.com/EilinLux/adk2.0-medium/blob/03b-session-service/tests/03b-session-service/session_service_1_inmemory.py): `InMemorySessionService` CRUD lifecycle and `ToolContext` state updates.<br>• [**2. `session_service_2_db_sql.py`**](https://github.com/EilinLux/adk2.0-medium/blob/03b-session-service/tests/03b-session-service/session_service_2_db_sql.py): Relational persistence using `DatabaseSessionService` (SQLite / SQLAlchemy).<br>• [**3. `session_service_3_custom.py`**](https://github.com/EilinLux/adk2.0-medium/blob/03b-session-service/tests/03b-session-service/session_service_3_custom.py): Custom enterprise persistence backend extending `BaseSessionService` (e.g., Google Cloud Firestore). |
| **#3c: [Memory Service & Long-Term Semantic Recall](https://medium.com/@ailluzdatascience/list/agent-developer-kit-adk-5d957c62e9a9)** | [`03c-memory-service`](https://github.com/EilinLux/adk2.0-medium/tree/03c-memory-service) <br> ([`tests/03c-memory-service`](https://github.com/EilinLux/adk2.0-medium/tree/03c-memory-service/tests/03c-memory-service)) | Cross-session long-term recall using ADK's `MemoryService` across 3 progressive test scripts:<br>• [**1. `memory_test_1_inmemory.py`**](https://github.com/EilinLux/adk2.0-medium/blob/03c-memory-service/tests/03c-memory-service/memory_test_1_inmemory.py): `InMemoryMemoryService` keyword-based cross-session recall (`add_session_to_memory` + `search_memory`).<br>• [**2. `memory_test_2_VertexAiMemoryBankService_Manual.py`**](https://github.com/EilinLux/adk2.0-medium/blob/03c-memory-service/tests/03c-memory-service/memory_test_2_VertexAiMemoryBankService_Manual.py): Managed LLM-consolidated semantic memory with `VertexAiMemoryBankService` and explicit `search_memory()` injection into `user:prior_context`.<br>• [**3. `memory_test_3_VertexAiMemoryBankService_in_Runner.py`**](https://github.com/EilinLux/adk2.0-medium/blob/03c-memory-service/tests/03c-memory-service/memory_test_3_VertexAiMemoryBankService_in_Runner.py): Automated memory retrieval by wiring `VertexAiMemoryBankService` directly into `Runner(..., memory_service=memory_service)` with ADK's built-in `preload_memory` and `load_memory` tools. |
| **#3d: [Application DB & `user:` State in Sosta App](https://medium.com/@ailluzdatascience/list/agent-developer-kit-adk-5d957c62e9a9)** | [`03d-session-state-sostaapp`](https://github.com/EilinLux/adk2.0-medium/tree/03d-session-state-sostaapp) <br> ([`adk_agent_app`](https://github.com/EilinLux/adk2.0-medium/tree/03d-session-state-sostaapp/adk_agent_app) & [`terraform`](https://github.com/EilinLux/adk2.0-medium/tree/03d-session-state-sostaapp/terraform)) | Separating the primary Firestore Application Database (`adk-agent-dev-application-db-fs`) from ADK's working Session State (`user:` scope):<br>• [**`terraform/`**](https://github.com/EilinLux/adk2.0-medium/tree/03d-session-state-sostaapp/terraform): Infrastructure-as-Code provisioning for Firestore databases, BigQuery dataset, and GCS bucket, plus seeding scripts.<br>• [**`gatekeeper_tools.py`**](https://github.com/EilinLux/adk2.0-medium/blob/03d-session-state-sostaapp/adk_agent_app/tools/gatekeeper_tools.py): `is_registered_user` verifies user IDs against Firestore (`users` collection) and hydrates `user:` session state at login.<br>• [**`registratore_agent_tools.py`**](https://github.com/EilinLux/adk2.0-medium/blob/03d-session-state-sostaapp/adk_agent_app/tools/registratore_agent_tools.py): `save_new_user` writes new user profiles directly to the Firestore Application DB.<br>• [**`cameriere_agent_tools.py`**](https://github.com/EilinLux/adk2.0-medium/blob/03d-session-state-sostaapp/adk_agent_app/tools/cameriere_agent_tools.py): `extract_user_profile` (self-healing fallback hydration) and `update_dietary_preferences` (dual-write pattern updating both `tool_context.state["user:culinary_preferences"]` and Firestore). |
| **#4a: [Evaluating Your Agents](https://medium.com/@ailluzdatascience/list/agent-developer-kit-adk-5d957c62e9a9)** | [`04a-evaluating-with-adk`](https://github.com/EilinLux/adk2.0-medium/tree/04a-evaluating-with-adk) <br> ([`adk_agent_app/evals`](https://github.com/EilinLux/adk2.0-medium/tree/04a-evaluating-with-adk/adk_agent_app/evals)) | Evaluating both Final Response Quality (`response_match_score`) and Tool Trajectory (`tool_trajectory_avg_score`) using ADK `.evalset.json` datasets captured from the ADK Web UI:<br>• [**`eval_config.json`**](https://github.com/EilinLux/adk2.0-medium/blob/04a-evaluating-with-adk/adk_agent_app/evals/eval_config.json): Configures evaluation criteria thresholds (`tool_trajectory_avg_score: 1.0`, `response_match_score: 0.50`).<br>• [**`eval_set_1_new_user.evalset.json`**](https://github.com/EilinLux/adk2.0-medium/blob/04a-evaluating-with-adk/adk_agent_app/evals/eval_set_1_new_user.evalset.json): Multi-turn evaluation cases for new user onboarding (`Gatekeeper -> Registratore -> save_new_user -> Cameriere -> extract_user_profile`).<br>• [**`eval_set_2_existing_user.evalset.json`**](https://github.com/EilinLux/adk2.0-medium/blob/04a-evaluating-with-adk/adk_agent_app/evals/eval_set_2_existing_user.evalset.json): Multi-turn evaluation case for returning registered user (`usr_0a8f67`) verifying profile hydration and dietary preference clarification. |
| **#4b: [Running Evaluations with `adk eval`](https://medium.com/@ailluzdatascience/list/agent-developer-kit-adk-5d957c62e9a9)** | [`04b-evaluating-with-adk-run`](https://github.com/EilinLux/adk2.0-medium/tree/04b-evaluating-with-adk-run) <br> ([`adk_agent_app/evals`](https://github.com/EilinLux/adk2.0-medium/tree/04b-evaluating-with-adk-run/adk_agent_app/evals)) | Running and debugging multi-turn evaluation suites via the `adk eval` CLI (`--print_detailed_results` & `--config_file_path`), resolving relative imports, deterministic per-user ID hashing (`ADK_EVAL_MODE=true`), session isolation across parallel eval cases, and imperative handoff prompts. |
| **#5a: [Tools, Input/Output Schemas & `AgentTool`](https://medium.com/@ailluzdatascience/list/agent-developer-kit-adk-5d957c62e9a9)** | [`05a-tools-and-input-output-schemas`](https://github.com/EilinLux/adk2.0-medium/tree/05a-tools-and-input-output-schemas) <br> ([`adk_agent_app`](https://github.com/EilinLux/adk2.0-medium/tree/05a-tools-and-input-output-schemas/adk_agent_app) & [`tests/05a-tools-and-input-output-schemas`](https://github.com/EilinLux/adk2.0-medium/tree/05a-tools-and-input-output-schemas/tests/05a-tools-and-input-output-schemas)) | Production-grade tool design (`FunctionTool`, Google-style docstrings, type hints, and structured dictionary return payloads), Pydantic `input_schema` / `output_schema` contracts, introducing `Suggeritore` with `AgentTool` (`RoutePlannerAgent`, `SosteSearchAgent`, `MenuCheckerAgent`), full end-to-end evaluation ([`eval_set_3_full_workflow_suggeritore.evalset.json`](https://github.com/EilinLux/adk2.0-medium/blob/05a-tools-and-input-output-schemas/adk_agent_app/evals/eval_set_3_full_workflow_suggeritore.evalset.json)), and testing the `output_schema` + `tools` separation pattern:<br>• [**1. `schema_tools_test_1_single_agent_conflict.py`**](https://github.com/EilinLux/adk2.0-medium/blob/05a-tools-and-input-output-schemas/tests/05a-tools-and-input-output-schemas/schema_tools_test_1_single_agent_conflict.py): Anti-pattern showing how attaching `output_schema=RegistrationSummaryOutput` directly to a conversational tool-calling agent forces premature/fabricated JSON output before all required tool parameters are gathered.<br>• [**2. `schema_tools_test_2_two_agent_split.py`**](https://github.com/EilinLux/adk2.0-medium/blob/05a-tools-and-input-output-schemas/tests/05a-tools-and-input-output-schemas/schema_tools_test_2_two_agent_split.py): Production 2-station pipeline (`Workflow`) separating the Tool Agent (`save_new_user_tool` $\rightarrow$ `output_key="raw_registration_result"`) from the Schema Formatter Agent (`RegistrationFormatter` $\rightarrow$ `output_schema=RegistrationSummaryOutput`). |
| **#5b: [From FunctionTool to Model Context Protocol (MCP)](https://medium.com/@ailluzdatascience/list/agent-developer-kit-adk-5d957c62e9a9)** | [`05b-from-tool-to-mcp`](https://github.com/EilinLux/adk2.0-medium/tree/05b-from-tool-to-mcp) <br> ([`adk_agent_app`](https://github.com/EilinLux/adk2.0-medium/tree/05b-from-tool-to-mcp/adk_agent_app)) | Decoupling BigQuery geospatial stop search into a standalone **Model Context Protocol (MCP)** stdio server ([`suggeritore_agent_bq_mcp_soste_tool.py`](https://github.com/EilinLux/adk2.0-medium/blob/05b-from-tool-to-mcp/adk_agent_app/tools/suggeritore_agent_bq_mcp_soste_tool.py)) using `@mcp.tool()` and connecting `SosteSearchAgent` via `stdio_client` and `ClientSession` (`get_mcp_soste_session`) in [`suggeritore_soste_subagents.py`](https://github.com/EilinLux/adk2.0-medium/blob/05b-from-tool-to-mcp/adk_agent_app/subagents/suggeritore_soste_subagents.py). |
| **#5c: [RAG & Hybrid Knowledge Base Grounding](https://medium.com/@ailluzdatascience/list/agent-developer-kit-adk-5d957c62e9a9)** | [`05c-rag-and-knowledge-base`](https://github.com/EilinLux/adk2.0-medium/tree/05c-rag-and-knowledge-base) <br> ([`adk_agent_app`](https://github.com/EilinLux/adk2.0-medium/tree/05c-rag-and-knowledge-base/adk_agent_app) & [`tests/05c-rag-and-knowledge-base`](https://github.com/EilinLux/adk2.0-medium/tree/05c-rag-and-knowledge-base/tests/05c-rag-and-knowledge-base)) | Eliminating ungrounded menu hallucinations in `MenuCheckerAgent` by combining a structured **Firestore Food Knowledge Base** (`adk-agent-dev-food-kb-fs`, `stop_food_kb` collection) with **Vertex AI RAG Engine** over official Autogrill Product Specification PDFs in Cloud Storage (`gs://adk-agent-dev-product-specs/product_specs/`):<br>• [**`vertex_rag_seed.py`**](https://github.com/EilinLux/adk2.0-medium/blob/05c-rag-and-knowledge-base/terraform/terraform_infrastructure/seeding/vertex_rag_seed.py): Provisions the Vertex AI RAG Corpus (`sosta-product-specs-corpus` with `text-embedding-005`) and imports the 8 Product Specification PDFs from GCS.<br>• [**`suggeritore_agent_food_kb_rag_tools.py`**](https://github.com/EilinLux/adk2.0-medium/blob/05c-rag-and-knowledge-base/adk_agent_app/tools/suggeritore_agent_food_kb_rag_tools.py): Defines `get_stop_food_inventory_and_reviews` (`stop_food_kb_tool`) and `retrieve_product_specs_rag` (`product_specs_rag_tool`) wired into `MenuCheckerAgent`.<br>• [**1. `rag_test_1_builtin_vertex_rag_retrieval.py`**](https://github.com/EilinLux/adk2.0-medium/blob/05c-rag-and-knowledge-base/tests/05c-rag-and-knowledge-base/rag_test_1_builtin_vertex_rag_retrieval.py): Demonstrates ADK's built-in `VertexAiRagRetrieval` on a standalone agent vs. the Gemini 2.x `400 INVALID_ARGUMENT` constraint when mixing native `Retrieval` tools with custom `FunctionTool` declarations.<br>• [**2. `rag_test_2_hybrid_firestore_and_rag.py`**](https://github.com/EilinLux/adk2.0-medium/blob/05c-rag-and-knowledge-base/tests/05c-rag-and-knowledge-base/rag_test_2_hybrid_firestore_and_rag.py): End-to-end verification of `MenuCheckerAgent` combining Firestore stop inventory lookups (`europe-west1`) with Vertex AI RAG product spec retrieval (`europe-west3`). |
| **#5d: [Beyond Basic Subagents: Agent2Agent (A2A) Protocol](https://medium.com/@ailluzdatascience/list/agent-developer-kit-adk-5d957c62e9a9)** | [`05d-from-subagent-to-a2a-protocol`](https://github.com/EilinLux/adk2.0-medium/tree/05d-from-subagent-to-a2a-protocol) <br> ([`adk_agent_app`](https://github.com/EilinLux/adk2.0-medium/tree/05d-from-subagent-to-a2a-protocol/adk_agent_app) & [`adk_agent_app_suggeritore`](https://github.com/EilinLux/adk2.0-medium/tree/05d-from-subagent-to-a2a-protocol/adk_agent_app_suggeritore)) | Hermetically decoupling `Suggeritore` into an independent remote **A2A Microservice** (`to_a2a(agent, port=8001)` in [`adk_agent_app_suggeritore/agent.py`](https://github.com/EilinLux/adk2.0-medium/blob/05d-from-subagent-to-a2a-protocol/adk_agent_app_suggeritore/agent.py)) with dedicated subagent modules ([`route_planner_agent.py`](https://github.com/EilinLux/adk2.0-medium/blob/05d-from-subagent-to-a2a-protocol/adk_agent_app_suggeritore/subagents/route_planner_agent.py), [`soste_search_agent.py`](https://github.com/EilinLux/adk2.0-medium/blob/05d-from-subagent-to-a2a-protocol/adk_agent_app_suggeritore/subagents/soste_search_agent.py), [`menu_checker_agent.py`](https://github.com/EilinLux/adk2.0-medium/blob/05d-from-subagent-to-a2a-protocol/adk_agent_app_suggeritore/subagents/menu_checker_agent.py)), backed by a persistent **MCP SSE Server** (`port=8002` in [`suggeritore_agent_bq_mcp_soste_tool.py`](https://github.com/EilinLux/adk2.0-medium/blob/05d-from-subagent-to-a2a-protocol/adk_agent_app_suggeritore/tools/suggeritore_agent_bq_mcp_soste_tool.py)) and hybrid **Firestore Food KB + Vertex AI RAG** ([`suggeritore_agent_food_kb_rag_tools.py`](https://github.com/EilinLux/adk2.0-medium/blob/05d-from-subagent-to-a2a-protocol/adk_agent_app_suggeritore/tools/suggeritore_agent_food_kb_rag_tools.py)), connected to `Cameriere` via `RemoteA2aAgent` (`/.well-known/agent-card.json`) in [`cameriere_agent.py`](https://github.com/EilinLux/adk2.0-medium/blob/05d-from-subagent-to-a2a-protocol/adk_agent_app/subagents/cameriere_agent.py), orchestrated with [`script_run_a2a_stack.sh`](https://github.com/EilinLux/adk2.0-medium/blob/05d-from-subagent-to-a2a-protocol/script_run_a2a_stack.sh), and evaluated across distributed boundaries via [`eval_set_4_full_workflow_a2a.evalset.json`](https://github.com/EilinLux/adk2.0-medium/blob/05d-from-subagent-to-a2a-protocol/adk_agent_app/evals/eval_set_4_full_workflow_a2a.evalset.json) and [`eval_set_suggeritore_a2a.evalset.json`](https://github.com/EilinLux/adk2.0-medium/blob/05d-from-subagent-to-a2a-protocol/adk_agent_app_suggeritore/evals/eval_set_suggeritore_a2a.evalset.json). |
| **#6a: [Production Runner, Firestore SessionService & MemoryService in SostaApp](https://medium.com/@ailluzdatascience/list/agent-developer-kit-adk-5d957c62e9a9)** | [`06a-runner-session-and-memory`](https://github.com/EilinLux/adk2.0-medium/tree/06a-runner-session-and-memory) <br> ([`adk_agent_app`](https://github.com/EilinLux/adk2.0-medium/tree/06a-runner-session-and-memory/adk_agent_app) & [`tests/06a-runner-session-and-memory`](https://github.com/EilinLux/adk2.0-medium/tree/06a-runner-session-and-memory/tests/06a-runner-session-and-memory)) | Replacing `adk web`'s ephemeral in-memory defaults with a custom production **ADK `Runner`** ([`adk_agent_app/runner.py`](https://github.com/EilinLux/adk2.0-medium/blob/06a-runner-session-and-memory/adk_agent_app/runner.py)) and **FastAPI Server** ([`adk_agent_app/server.py`](https://github.com/EilinLux/adk2.0-medium/blob/06a-runner-session-and-memory/adk_agent_app/server.py)) wired to the dedicated Firestore database (`adk-agent-dev-session-memory-fs`):<br>• [**`firestore_session_service.py`**](https://github.com/EilinLux/adk2.0-medium/blob/06a-runner-session-and-memory/adk_agent_app/services/firestore_session_service.py): `FirestoreSessionService` persisting multi-turn event history and `state_delta` (`user:` / `app:` / session state) into the `sosta_sessions` collection.<br>• [**`firestore_memory_service.py`**](https://github.com/EilinLux/adk2.0-medium/blob/06a-runner-session-and-memory/adk_agent_app/services/firestore_memory_service.py): `FirestoreMemoryService` persisting cross-session episodic memories into `sosta_memories` and automatically injecting `<PAST_CONVERSATIONS>` into `Cameriere` via ADK's `preload_memory` tool.<br>• [**1. `runner_test_1_event_loop_and_runconfig.py`**](https://github.com/EilinLux/adk2.0-medium/blob/06a-runner-session-and-memory/tests/06a-runner-session-and-memory/runner_test_1_event_loop_and_runconfig.py): Deep-dive into `Runner.run_async()`, the ADK `Event` yield loop (`get_function_calls()`, `get_function_responses()`, `actions.state_delta`, `is_final_response()`), and `RunConfig(max_llm_calls=...)`.<br>• [**2. `runner_test_2_firestore_session_persistence.py`**](https://github.com/EilinLux/adk2.0-medium/blob/06a-runner-session-and-memory/tests/06a-runner-session-and-memory/runner_test_2_firestore_session_persistence.py): Proves stateless process recovery—Process #1 authenticates `usr_0a8f67`, is destroyed, and Process #2 seamlessly resumes the exact same `session_id` from Firestore.<br>• [**3. `runner_test_3_cross_session_memory_in_runner.py`**](https://github.com/EilinLux/adk2.0-medium/blob/06a-runner-session-and-memory/tests/06a-runner-session-and-memory/runner_test_3_cross_session_memory_in_runner.py): End-to-end verification of `FirestoreMemoryService` + `preload_memory` recalling episodic trip context across separate sessions (`trip_session_october` $\rightarrow$ `trip_session_november`). |
| **#6b: [Containerizing & Deploying the 3-Service Agent Stack to Google Cloud Run](https://medium.com/@ailluzdatascience/list/agent-developer-kit-adk-5d957c62e9a9)** | [`06b-cloud-deployment`](https://github.com/EilinLux/adk2.0-medium/tree/06b-cloud-deployment) <br> ([`Dockerfile`](https://github.com/EilinLux/adk2.0-medium/blob/06b-cloud-deployment/Dockerfile), [`terraform/terraform_infrastructure/cloud-run.tf`](https://github.com/EilinLux/adk2.0-medium/blob/06b-cloud-deployment/terraform/terraform_infrastructure/cloud-run.tf), [`iam.tf`](https://github.com/EilinLux/adk2.0-medium/blob/06b-cloud-deployment/terraform/terraform_infrastructure/iam.tf) & [`tests/06b-cloud-deployment`](https://github.com/EilinLux/adk2.0-medium/tree/06b-cloud-deployment/tests/06b-cloud-deployment)) | Packaging the entire multi-agent platform into a single non-root (`USER appuser`), role-dispatched Docker image ([`Dockerfile`](https://github.com/EilinLux/adk2.0-medium/blob/06b-cloud-deployment/Dockerfile) + [`docker-entrypoint.sh`](https://github.com/EilinLux/adk2.0-medium/blob/06b-cloud-deployment/docker-entrypoint.sh) with `SERVICE_ROLE=mcp\|a2a\|runner`), and deploying 3 independent **Google Cloud Run v2** services via **Terraform** ([`cloud-run.tf`](https://github.com/EilinLux/adk2.0-medium/blob/06b-cloud-deployment/terraform/terraform_infrastructure/cloud-run.tf)) with **3 dedicated least-privilege service accounts** and **one-way `roles/run.invoker` bindings**:<br>• **`adk-agent-dev-mcp-sse`** (`SERVICE_ROLE=mcp`, `adk-agent-dev-mcp-sa`): Serverless BigQuery MCP SSE Server with parameterized SQL (`ScalarQueryParameter`) and read-only `roles/bigquery.dataViewer`.<br>• **`adk-agent-dev-suggeritore-a2a`** (`SERVICE_ROLE=a2a`, `adk-agent-dev-a2a-sa`): Remote A2A microservice (`CloudRunA2AMiddleware`), database-scoped read-only `roles/datastore.viewer` on `food-kb-fs`, `roles/storage.objectViewer` on product PDFs, and OIDC auth solely to `mcp-sse`.<br>• **`adk-agent-dev`** (`SERVICE_ROLE=runner`, `adk-agent-dev-sa`): Stateless FastAPI Runner backed by `FirestoreSessionService` and `FirestoreMemoryService` (IAM-scoped to `application-db-fs` and `session-memory-fs`), calling `Suggeritore` via `CloudRunOIDCAuth`.<br>• [**`test_iam_and_security_06b.py`**](https://github.com/EilinLux/adk2.0-medium/blob/06b-cloud-deployment/tests/06b-cloud-deployment/test_iam_and_security_06b.py) & [**`cloud_run_test_e2e.py`**](https://github.com/EilinLux/adk2.0-medium/blob/06b-cloud-deployment/tests/06b-cloud-deployment/cloud_run_test_e2e.py): Unit and end-to-end verification of IAM, confused-deputy protections, parameterized SQL, and live Cloud Run services. |
| **#6c: [Securing the Multi-Agent Cloud Run Stack with Cloud Armor WAF & External HTTPS Load Balancing](https://medium.com/@ailluzdatascience/list/agent-developer-kit-adk-5d957c62e9a9)** | [`06c-cloud-armor-load-balancer`](https://github.com/EilinLux/adk2.0-medium/tree/06c-cloud-armor-load-balancer) <br> ([`cloud-armor.tf`](https://github.com/EilinLux/adk2.0-medium/blob/06c-cloud-armor-load-balancer/terraform/terraform_infrastructure/cloud-armor.tf), [`load-balancer.tf`](https://github.com/EilinLux/adk2.0-medium/blob/06c-cloud-armor-load-balancer/terraform/terraform_infrastructure/load-balancer.tf), [`network.tf`](https://github.com/EilinLux/adk2.0-medium/blob/06c-cloud-armor-load-balancer/terraform/terraform_infrastructure/network.tf) & [`tests/06c-cloud-armor-load-balancer`](https://github.com/EilinLux/adk2.0-medium/tree/06c-cloud-armor-load-balancer/tests/06c-cloud-armor-load-balancer)) | Provisioning perimeter defenses, external HTTPS ingress, and optional private VPC egress via **Google Cloud Armor**, **External Application Load Balancer** with **Serverless NEG**, and **Direct VPC Egress**:<br>• [**`cloud-armor.tf`**](https://github.com/EilinLux/adk2.0-medium/blob/06c-cloud-armor-load-balancer/terraform/terraform_infrastructure/cloud-armor.tf): Cloud Armor Security Policy (`google_compute_security_policy.sosta_armor`) configured with OWASP CRS v4.22 preconfigured WAF rules (SQLi, XSS, RFI, RCE, Protocol Attack, Scanner Detection, Session Fixation), CVE canaries (`cve-canary`, `json-sqli-canary`), adaptive rate limiting (HTTP 429), and optional geo-fencing.<br>• [**`load-balancer.tf`**](https://github.com/EilinLux/adk2.0-medium/blob/06c-cloud-armor-load-balancer/terraform/terraform_infrastructure/load-balancer.tf): Global IPv4 address, Serverless NEG (`runner_neg`) targeting `adk_agent`, optional Google-managed SSL/HTTPS (`lb_ssl_domains`), and `EXTERNAL_MANAGED` backend service (`timeout_sec = 300` for SSE streaming).<br>• [**`network.tf`**](https://github.com/EilinLux/adk2.0-medium/blob/06c-cloud-armor-load-balancer/terraform/terraform_infrastructure/network.tf): Optional isolated VPC, Private Google Access subnet, Cloud NAT, Cloud Run Direct VPC Egress (`ALL_TRAFFIC`), and `INGRESS_TRAFFIC_INTERNAL_ONLY` lock-down on `suggeritore_a2a` and `mcp_sse`.<br>• [**1. `test_terraform_lb_armor.py`**](https://github.com/EilinLux/adk2.0-medium/blob/06c-cloud-armor-load-balancer/tests/06c-cloud-armor-load-balancer/test_terraform_lb_armor.py) & [**2. `test_armor_waf_e2e.py`**](https://github.com/EilinLux/adk2.0-medium/blob/06c-cloud-armor-load-balancer/tests/06c-cloud-armor-load-balancer/test_armor_waf_e2e.py): Validates Terraform schema, WAF rules, rate limiting, Private VPC egress, and proxy headers. |
| **#7a: [Tool Caching & High-Volume Session Scaling: Overcoming Firestore 1MB Limits with Subcollections & Redis](https://medium.com/@ailluzdatascience/list/agent-developer-kit-adk-5d957c62e9a9)** | [`07a-tool-caching-and-session-scaling`](https://github.com/EilinLux/adk2.0-medium/tree/07a-tool-caching-and-session-scaling) <br> ([`adk_agent_app/cache.py`](https://github.com/EilinLux/adk2.0-medium/blob/07a-tool-caching-and-session-scaling/adk_agent_app/cache.py), [`firestore_session_service.py`](https://github.com/EilinLux/adk2.0-medium/blob/07a-tool-caching-and-session-scaling/adk_agent_app/services/firestore_session_service.py) & [`tests/07a-tool-caching-and-session-scaling`](https://github.com/EilinLux/adk2.0-medium/tree/07a-tool-caching-and-session-scaling/tests/07a-tool-caching-and-session-scaling)) | Dual-backend tool caching and subcollection storage architecture:<br>• [**`cache.py`**](https://github.com/EilinLux/adk2.0-medium/blob/07a-tool-caching-and-session-scaling/adk_agent_app/cache.py): `@cached` decorator with Redis + in-memory TTL fallback, `REDIS_SSL`, automatic argument normalization, and zero-PII user existence checks.<br>• [**`redis.tf`**](https://github.com/EilinLux/adk2.0-medium/blob/07a-tool-caching-and-session-scaling/terraform/terraform_infrastructure/redis.tf): Optional Google Cloud Memorystore for Redis instance (`auth_enabled = true` + VPC binding).<br>• [**`firestore_session_service.py`**](https://github.com/EilinLux/adk2.0-medium/blob/07a-tool-caching-and-session-scaling/adk_agent_app/services/firestore_session_service.py): `STORAGE_VERSION = 2` isolating individual turns into `events/{event_id}` subcollections to prevent 1MB document limit exceptions.<br>• [**1. `test_cache_decorator.py`**](https://github.com/EilinLux/adk2.0-medium/blob/07a-tool-caching-and-session-scaling/tests/07a-tool-caching-and-session-scaling/test_cache_decorator.py), [**2. `test_session_scaling_v2.py`**](https://github.com/EilinLux/adk2.0-medium/blob/07a-tool-caching-and-session-scaling/tests/07a-tool-caching-and-session-scaling/test_session_scaling_v2.py) & [**3. `test_terraform_redis.py`**](https://github.com/EilinLux/adk2.0-medium/blob/07a-tool-caching-and-session-scaling/tests/07a-tool-caching-and-session-scaling/test_terraform_redis.py). |
| **#7b: [Runtime Guardrails, Model Armor, Cloud DLP & Secret Manager Intermediaries](https://medium.com/@ailluzdatascience/list/agent-developer-kit-adk-5d957c62e9a9)** | [`07b-guardrails-dlp-and-secrets`](https://github.com/EilinLux/adk2.0-medium/tree/07b-guardrails-dlp-and-secrets) <br> ([`adk_agent_app/guardrails.py`](https://github.com/EilinLux/adk2.0-medium/blob/07b-guardrails-dlp-and-secrets/adk_agent_app/guardrails.py), [`secretmanager.tf`](https://github.com/EilinLux/adk2.0-medium/blob/07b-guardrails-dlp-and-secrets/terraform/terraform_infrastructure/secretmanager.tf) & [`tests/07b-guardrails-dlp-and-secrets`](https://github.com/EilinLux/adk2.0-medium/tree/07b-guardrails-dlp-and-secrets/tests/07b-guardrails-dlp-and-secrets)) | Application-layer conversation protection and secret isolation across ADK 2.0's 5 lifecycle hooks:<br>• [**`guardrails.py`**](https://github.com/EilinLux/adk2.0-medium/blob/07b-guardrails-dlp-and-secrets/adk_agent_app/guardrails.py): `SostaSecurityGuardrailsPlugin(BasePlugin)` + `MenuCheckerAgent` callbacks combining **Google Cloud Model Armor** (zero-token prompt-injection shields & indirect food-review poisoning neutralization) with **Cloud Sensitive Data Protection / DLP** (redacting credit cards, secrets, IBANs, fiscal codes, and phone numbers *before* Firestore persistence).<br>• [**`secretmanager.tf`**](https://github.com/EilinLux/adk2.0-medium/blob/07b-guardrails-dlp-and-secrets/terraform/terraform_infrastructure/secretmanager.tf) & [**`suggeritore_agent_route_tools.py`**](https://github.com/EilinLux/adk2.0-medium/blob/07b-guardrails-dlp-and-secrets/adk_agent_app_suggeritore/tools/suggeritore_agent_route_tools.py): Secure Intermediary pattern fetching external routing API keys from **Secret Manager** strictly inside backend Python (`roles/secretmanager.secretAccessor` scoped solely to `suggeritore-a2a`), plus Firestore PITR governance.<br>• [**`test_guardrails_dlp_and_secrets.py`**](https://github.com/EilinLux/adk2.0-medium/blob/07b-guardrails-dlp-and-secrets/tests/07b-guardrails-dlp-and-secrets/test_guardrails_dlp_and_secrets.py): Automated verification of all 5 lifecycle hooks, indirect review scrubbing, Secret Manager isolation, and Terraform config. |
| **#7c: [Resilient A2A Contracts, End-User JWT Auth, Token Quotas & VPC Service Controls](https://medium.com/@ailluzdatascience/list/agent-developer-kit-adk-5d957c62e9a9)** | [`07c-a2a-contracts-gateways-and-identity`](https://github.com/EilinLux/adk2.0-medium/tree/07c-a2a-contracts-gateways-and-identity) <br> ([`a2a_resilience.py`](https://github.com/EilinLux/adk2.0-medium/blob/07c-a2a-contracts-gateways-and-identity/adk_agent_app/a2a_resilience.py), [`auth.py`](https://github.com/EilinLux/adk2.0-medium/blob/07c-a2a-contracts-gateways-and-identity/adk_agent_app/auth.py), [`token_quota.py`](https://github.com/EilinLux/adk2.0-medium/blob/07c-a2a-contracts-gateways-and-identity/adk_agent_app/token_quota.py), [`vpc-sc-and-gateway.tf`](https://github.com/EilinLux/adk2.0-medium/blob/07c-a2a-contracts-gateways-and-identity/terraform/terraform_infrastructure/vpc-sc-and-gateway.tf) & [`tests/07c-a2a-contracts-gateways-and-identity`](https://github.com/EilinLux/adk2.0-medium/tree/07c-a2a-contracts-gateways-and-identity/tests/07c-a2a-contracts-gateways-and-identity)) | Distributed multi-agent mesh governance and enterprise data perimeters:<br>• [**`a2a_resilience.py`**](https://github.com/EilinLux/adk2.0-medium/blob/07c-a2a-contracts-gateways-and-identity/adk_agent_app/a2a_resilience.py): `ResilientA2ATransport` (exponential backoff + `A2ACircuitBreaker`), ADK `RetryConfig`, and `SuggeritoreItineraryContract` (`after_agent_callback`) catching `200 OK` soft contract drift on `Cameriere`'s side.<br>• [**`auth.py`**](https://github.com/EilinLux/adk2.0-medium/blob/07c-a2a-contracts-gateways-and-identity/adk_agent_app/auth.py) & [**`server.py`**](https://github.com/EilinLux/adk2.0-medium/blob/07c-a2a-contracts-gateways-and-identity/adk_agent_app/server.py): Cryptographic end-user JWT / Cloud IAP authentication (`HTTP 401` / `HTTP 403` anti-spoofing user-to-session ownership check).<br>• [**`token_quota.py`**](https://github.com/EilinLux/adk2.0-medium/blob/07c-a2a-contracts-gateways-and-identity/adk_agent_app/token_quota.py): `LLMTokenQuotaPlugin(BasePlugin)` enforcing Apigee-style `PromptTokenLimit` and sliding-window per-user `LLMTokenQuota`.<br>• [**`vpc-sc-and-gateway.tf`**](https://github.com/EilinLux/adk2.0-medium/blob/07c-a2a-contracts-gateways-and-identity/terraform/terraform_infrastructure/vpc-sc-and-gateway.tf): Optional centralized **Agent Gateway / Apigee** routing (`AGENT_GATEWAY_BASE_URL`) and **VPC Service Controls** perimeter (`google_access_context_manager_service_perimeter`). |

---


## 📦 Installation & Setup

1a. **Clone the repository:**

```bash
git clone https://github.com/EilinLux/adk2.0-medium.git
cd adk2.0-medium
```

1b. **Fetch and list all available article branches:**

```bash
git fetch origin
git branch -a
```

1c. **Switch (checkout) to a specific remote article branch:**
To follow along with a specific Medium article, create and switch to a local branch tracking the remote branch:

```bash
git checkout -b <branch-name> origin/<branch-name>
```

Example for this article (`07a-tool-caching-and-session-scaling`):

```bash
git checkout -b 07a-tool-caching-and-session-scaling origin/07a-tool-caching-and-session-scaling
```

2. **Install dependencies:**

```bash
uv sync
```

3. **Configure environment variables:**
Create a `.env` file in the root directory and populate it with your GCP and database identifiers:

```env
# ============================================================================
# OPTION A: Vertex AI Configuration (Recommended for Google Cloud Production)
# ============================================================================
GOOGLE_GENAI_USE_VERTEXAI=1
GOOGLE_CLOUD_PROJECT=your-project-id
GOOGLE_CLOUD_LOCATION=europe-west1
APP_NAME=sosta_app
ADK_SUPPRESS_EXPERIMENTAL_FEATURE_WARNINGS=1

# ============================================================================
# GCP Infrastructure & Database Identifiers (used by adk_agent_app/config.py)
# ============================================================================
ENVIRONMENT=dev
FIRESTORE_APP_DB=adk-agent-dev-application-db-fs
FIRESTORE_SESSION_DB=adk-agent-dev-session-memory-fs
FIRESTORE_FOOD_KB_DB=adk-agent-dev-food-kb-fs
BIGQUERY_DATASET=soste_app_dev
BIGQUERY_TABLE=db_soste
GCS_BUCKET=adk-agent-dev-your-project-id-product-specs
VERTEX_RAG_LOCATION=europe-west3
VERTEX_RAG_CORPUS_DISPLAY_NAME=sosta-product-specs-corpus

# ============================================================================
# Caching Configuration (Optional Redis / Cloud Memorystore)
# If REDIS_HOST is omitted, @cached automatically uses thread-safe In-Memory TTL
# ============================================================================
# REDIS_HOST=10.0.0.5
# REDIS_PORT=6379

# ============================================================================
# OPTION B: Google AI Studio Configuration (Alternative via API Key)
# ============================================================================
# GOOGLE_GENAI_USE_VERTEXAI=0
# GOOGLE_API_KEY=your_gemini_api_key_here
```

4. **Validate & Test Tool Caching and Session Scaling:**

```bash
# 1. Validate Terraform Infrastructure-as-Code for Cloud Memorystore Redis
cd terraform/terraform_infrastructure
terraform fmt -check
terraform validate

# 2. Run the complete Tool Caching and Session Scaling automated test suite
cd ../..
uv run pytest tests/07a-tool-caching-and-session-scaling/ -v

# 3. Inspect cache stats in Python
uv run python -c "from adk_agent_app.cache import get_cache_stats; print('Cache Stats:', get_cache_stats())"
```

