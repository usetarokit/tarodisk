# 外部規則與模型資訊追蹤及每月比對流程

> 建立日期：2026-12-13
> 用途：記錄可長期參考的 GitHub 上游專案，作為每月定時優化 TaroDisk 辨識規則的外部基準，避免因本機缺少大量測試樣本而漏判新語言產物、新 AI 模型家族或新 ComfyUI workflow 格式。

---

## 1. 目的與 TaroDisk 對應檔案總覽

本機電腦通常只會有少數幾種程式語言環境、幾套常跑的 AI 模型，以及少數幾個 ComfyUI workflow。若只靠本機實測，規則很快會落後於生態演變。因此本專案採用「上游權威 GitHub 專案比對 ＋ 合成／外部樣本單元測試」的方式，每月定期把外部新增的資料夾慣例、模型架構名稱與 workflow schema 同步進來。

| 領域 | TaroDisk 核心程式檔案 | 同步／語系／測試檔案 |
|---|---|---|
| **開發專案產物**（各程式語言） | [projects.py](../projects.py)（`ALWAYS`, `SKIP`, `match`）<br>[native/tarodisk-scanner/src/fast_tools.rs](../native/tarodisk-scanner/src/fast_tools.rs)（`PROJECT_SKIP`, `match_project_artifact`）<br>[cleaners.py](../cleaners.py)（`pkg` / `ide` 群組） | `locales/*.json`<br>[tests/test_projects_cleanup.py](../tests/test_projects_cleanup.py)<br>[tests/test_native_scanner.py](../tests/test_native_scanner.py) |
| **AI 模型**（家族、格式、快取路徑） | [modelmap.py](../modelmap.py)（`KINDS`, `FAMILY_RULES`, `TASK_WORDS`）<br>[aimodels.py](../aimodels.py)（`MODEL_EXT`, `huggingface_roots`, `ollama_roots`, `lmstudio_roots`, `torch_hub`）<br>[cleaners.py](../cleaners.py)（`ai` 群組）<br>[verdict.py](../verdict.py)（`MODEL_EXT`, `RULES_VERSION`） | `locales/*.json`<br>[tests/test_modelmap.py](../tests/test_modelmap.py) |
| **ComfyUI 模型與 Workflow** | [comfy.py](../comfy.py)（`MODEL_EXT`, `CATEGORY_FOLDERS`, `discover`, `yaml_paths`, `png_metadata`, `workflow_models`）<br>[modelmap.py](../modelmap.py)（`GENERATOR_FOLDERS`, `FOLDER_KINDS`）<br>[verdict.py](../verdict.py)（`COMFY_CATEGORIES`）<br>[comfyclean.py](../comfyclean.py) | `locales/*.json`<br>[tests/test_comfyclean.py](../tests/test_comfyclean.py)<br>[tests/test_modelmap.py](../tests/test_modelmap.py) |

---

## 2. 來源一：開發專案產物（各式程式語言）

### 目前 TaroDisk 已涵蓋範圍與安全原則
目前 [projects.py](../projects.py) 與 [fast_tools.rs](../native/tarodisk-scanner/src/fast_tools.rs) 已支援：Python / Jupyter（`__pycache__`、`.pytest_cache`、`.mypy_cache`、`.ruff_cache`、`.tox`、`.nox`、`.hypothesis`、`.ipynb_checkpoints`、`.venv`/`venv`）、Node.js（`node_modules` 及 `.next`、`.nuxt`、`.svelte-kit`、`.turbo`、`.parcel-cache`、`.angular`、`.docusaurus`、`.expo`、`.vercel`）、Rust（`target` + `Cargo.toml`）、Java Maven（`target` + `pom.xml`）、Gradle（`build`/`.gradle`）、.NET（`bin`/`obj`）、Visual Studio（`.vs`）、C++ / CMake（`x64`/`x86`/`arm64`/`debug`/`release`、`cmake-build-*`、`build`）、Flutter / Dart（`build`/`.dart_tool`）、Terraform（`.terraform`）、PHP Composer（`vendor`）。

**收錄鐵則**：必須要有「同層專案標記檔（sibling marker）」證明身分、可重建，且需避開全域套件管理器快取本體（維持 `SKIP` / `PROJECT_SKIP` 防護，避免把套件快取內的範例或依賴包誤認成使用者專案）。

### 每月追蹤的 GitHub 專案

| GitHub 專案 | 網址 | 重點觀察檔案／模組 | 參考價值 |
|---|---|---|---|
| `tbillington/kondo` | https://github.com/tbillington/kondo | `kondo-lib/src/lib.rs`（`ProjectType` 與各語言標記檔／產物對照） | 涵蓋 20+ 語言與引擎（Rust、Node、Python、Java/Gradle/Maven、Unity、Unreal、Godot、Zig、Elixir、Haskell、Dart/Flutter、Nix 等），是最成熟的專案產物清理基準。 |
| `kavehtehrani/devprune` | https://github.com/kavehtehrani/devprune | 產物規則定義檔（50+ 框架與安全分級 `Safe` / `Cautious` / `Risky`） | 提供分級風險概念，可協助判斷新項目在 TaroDisk 中 `heavy` 旗標應設為 `True` 還是 `False`，以及是否該納入掃描。 |
| `sigoden/projclean` | https://github.com/sigoden/projclean | `target@detect` 規則表（文件與預設規則） | 以極精簡的「產物資料夾 @ 偵測標記檔」格式定義規則，語意與 TaroDisk 的 `match()` 高度一致。 |
| `tw93/Mole` | https://github.com/tw93/Mole | 開發快取與套件管理器清理路徑清單 | 適合交叉比對 [cleaners.py](../cleaners.py) 中的 `pkg`（套件快取）與 `ide`（編輯器快取）是否遺漏新工具。 |
| `github/gitignore` | https://github.com/github/gitignore | 各語言官方 `.gitignore` 範本 | 用來確認新興語言／框架的標準建置輸出與快取資料夾名稱。 |

### 後續每月可評估納入的候選生態（需謹慎評估安全邊界）
- **遊戲引擎**：Unity（`Library`、`Temp`、`Obj` + `ProjectSettings` / `Assets`）、Unreal Engine（`Intermediate`、`DerivedDataCache`、`Saved` + `*.uproject`）、Godot（`.godot` + `project.godot`）。注意：Unity `Library` 重建耗時極長，若納入必須標記 `heavy=True`。
- **新興系統／後端語言**：Zig（`.zig-cache`、`zig-out` + `build.zig`）、Elixir（`_build`、`deps` + `mix.exs`）。
- **前端新工具鏈**：Astro（`.astro` + `package.json`）、Nx（`.nx` + `nx.json`/`package.json`）、Vite / Turborepo 新快取位置。

---

## 3. 來源二：AI 模型（新模型家族、權重格式與本機快取）

此領域拆分為「(A) 模型家族與任務分類」和「(B) 本機儲存與快取路徑」兩組上游來源。

### (A) 新模型家族與任務分類（對照 `modelmap.py` 的 `FAMILY_RULES` / `TASK_WORDS`）

| GitHub 專案 | 網址 | 重點觀察檔案／頁面 | 參考價值 |
|---|---|---|---|
| `ggml-org/llama.cpp` | https://github.com/ggml-org/llama.cpp | `gguf-py/gguf/constants.py`（`MODEL_ARCH`, `MODEL_ARCH_NAMES`）<br>`src/llama-arch.cpp` | 幾乎所有本機 LLM / VLM / Embedding GGUF 命名與架構都會第一時間進入此清單，是更新 `llm` / `embed` 家族規則的最快指標。 |
| `huggingface/diffusers` | https://github.com/huggingface/diffusers | `src/diffusers/pipelines/` 目錄與 Releases | 追蹤新興生圖（Image）、生影（Video）、音訊（Audio）、音樂（Music）與 3D（model3d）擴散模型家族名稱。 |
| `vllm-project/vllm` | https://github.com/vllm-project/vllm | `docs/models/supported_models.md`<br>`vllm/model_executor/models/registry.py` | 彙整主流開源 LLM、多模態 VLM、Embedding、Reranker 與語音模型架構名稱。 |
| `huggingface/transformers` | https://github.com/huggingface/transformers | `src/transformers/models/` 與 GitHub Releases | 涵蓋基礎模型（含 ASR、TTS、Vision、OCR、Embedding）正式架構名稱。 |
| `ollama/ollama` | https://github.com/ollama/ollama | Releases 與官方 `ollama.com/library` 熱門模型列表 | 反映 Windows 本機端使用者實際下載量最高的模型命名慣例（tag / namespace 格式）。 |

### (B) 本機 AI 執行環境與 Windows 儲存／快取路徑（對照 `aimodels.py`、`cleaners.py`）

| GitHub 專案 | 網址 | 重點觀察檔案／項目 | 參考價值 |
|---|---|---|---|
| `huggingface/huggingface_hub` | https://github.com/huggingface/huggingface_hub | `src/huggingface_hub/constants.py` | 檢查 `HF_HOME`、`HF_HUB_CACHE`、Xet（`hf_xet`）等官方環境變數與快取目錄結構是否變更。 |
| `ollama/ollama` | https://github.com/ollama/ollama | Windows 預設路徑與 `OLLAMA_MODELS`、manifest / blob 格式 | 確認 `manifests/` JSON 結構或 blobs 儲存方式有無改版。 |
| `IamRamgarhia/AICacheCleaner` | https://github.com/IamRamgarhia/AICacheCleaner | Windows AI 工具與模型快取掃描清單 | 專注 Windows 桌面環境，涵蓋 Ollama、LM Studio、Claude Desktop、Cursor 等路徑，適合交叉檢查有無新興本機 AI 軟體路徑漏網。 |
| `khanhbkqt/dev-cleaner` | https://github.com/khanhbkqt/dev-cleaner | AI/ML 模型掃描模組（Ollama、Hugging Face、PyTorch Hub） | 交叉驗證常見模型快取位置與開發者殘留。 |
| `jamesburton/OllamaCleanup` | https://github.com/jamesburton/OllamaCleanup | 殘留 blob 與未完成下載偵測規則（`*-partial-*` 等） | 參考孤兒 blob 與中斷下載暫存檔的辨識方式。 |

---

## 4. 來源三：ComfyUI 模型與 Workflow

ComfyUI 同時涉及「模型分類與發現」以及「Workflow JSON / PNG metadata 解析安全」，兩者必須分開追蹤。

### (A) 模型資料夾、副檔名與安裝發現（對照 `comfy.py`, `verdict.py`, `modelmap.py`）

| GitHub 專案 | 網址 | 重點觀察檔案／項目 | 參考價值 |
|---|---|---|---|
| `Comfy-Org/ComfyUI` | https://github.com/Comfy-Org/ComfyUI | `folder_paths.py`（`folder_names_and_paths` 與支援副檔名）<br>`comfy/model_detection.py` | **最核心權威來源**。只要 ComfyUI 官方新增模型資料夾分類（例如過去新增的 `diffusion_models`、`text_encoders`、`model_patches`、`latent_upscale_models`、`audio_encoders`），必先出現在 `folder_paths.py`。 |
| `Comfy-Org/ComfyUI-Manager` | https://github.com/Comfy-Org/ComfyUI-Manager | `model-list.json`<br>`custom-node-list.json` | 收錄社群主流新模型的真實檔名、`type` 與 `save_path`；可直接用來擴充 `tests/test_modelmap.py` 測試樣本，並檢查熱門 custom node 新增的資料夾慣例。 |
| `Comfy-Org/desktop` | https://github.com/Comfy-Org/desktop | Windows Desktop 安裝路徑與 `%APPDATA%\ComfyUI\extra_models_config.yaml` 寫入格式 | 確保 `comfy.discover()` 與 `comfy.yaml_paths()` 能正確解析最新 ComfyUI Desktop 產生的設定檔。 |
| `LykosAI/StabilityMatrix` | https://github.com/LykosAI/StabilityMatrix | 共用模型資料夾結構（`Data/Models`、`SharedFolderType`）與 `extra_model_paths.yaml` 生成邏輯 | 確認 Windows 使用者透過 Stability Matrix 管理 ComfyUI 時的路徑對應沒有異動。 |

### (B) Workflow 格式與真實測試樣本（對照 `comfy.py` 的 `workflow_models` / `png_metadata`）

| GitHub 專案 | 網址 | 重點觀察檔案／項目 | 參考價值 |
|---|---|---|---|
| `Comfy-Org/workflow_templates` | https://github.com/Comfy-Org/workflow_templates | `templates/index.json`<br>`templates/*.json` | **官方測試語料庫**。每逢新模型（如 Wan、LTX、Qwen-Image、FLUX、Hunyuan、ACE-Step 等）發布，官方都會在此補上對應 workflow JSON，能同時提供真實模型檔名與最新節點結構。 |
| `Comfy-Org/ComfyUI_frontend` | https://github.com/Comfy-Org/ComfyUI_frontend | `src/platform/workflow/validation/schemas/workflowSchema.ts` | 追蹤前端序列化格式變化（例如 `definitions.subgraphs`、`properties.models`、Group Nodes 或新欄位），確保 `comfy.workflow_models()` 不會漏讀新格式裡的模型引用。 |

---

## 5. 每月定時優化比對 Flow（Monthly SOP）

建議每月固定挑選一天（例如每月 1 日）執行一次完整巡檢，流程共 5 步：

### Step 1：拉取近 30 天外部差異
依序檢視第 2～4 節列出的上游檔案最近一個月內的變更（commits / releases / diff）：
1. `tbillington/kondo`（`kondo-lib/src/lib.rs`）、`kavehtehrani/devprune`、`sigoden/projclean`
2. `ggml-org/llama.cpp`（`gguf/constants.py`）、`huggingface/diffusers`（`pipelines/`）、`vllm-project/vllm`（`supported_models.md`）、`ollama.com/library`
3. `Comfy-Org/ComfyUI`（`folder_paths.py`）、`Comfy-Org/ComfyUI-Manager`（`model-list.json`）、`Comfy-Org/workflow_templates`（`templates/index.json`）、`Comfy-Org/ComfyUI_frontend`（`workflowSchema.ts`）

### Step 2：分項比對與收錄門檻
將外部差異整理成「候選新增清單」，逐項通過安全門檻後才改碼：
- **開發專案產物**：
  - 僅收錄「Windows 常見 + 有同層 marker 檔驗證 + 可安全重建 + 不誤傷套件快取本體」的項目。
  - 修改 [projects.py](../projects.py) 時，**必須同步更新** [native/tarodisk-scanner/src/fast_tools.rs](../native/tarodisk-scanner/src/fast_tools.rs) 的 `PROJECT_SKIP` 與 `match_project_artifact()`。
- **AI 模型**：
  - 僅收錄已在本機工具（Ollama、LM Studio、Hugging Face、ComfyUI）實際流行的新家族，避免為冷門實驗型權重過度膨脹正則表。
  - 注意 [modelmap.py](../modelmap.py) 中 `FAMILY_RULES` 的**順序性**：「名稱包含另一個家族名稱的規則」一定要放在前面（例如 `Qwen3-TTS`、`Qwen-Image` 必須在 `Qwen` 之前；`DeepSeek` 必須在 `Qwen` 與 `Llama` 之前，才能正確辨識 `Distill-Qwen`）。
  - 檢查是否出現新的副檔名或新本機推論軟體路徑（同步檢查 [aimodels.py](../aimodels.py)、[verdict.py](../verdict.py)、[cleaners.py](../cleaners.py)）。
- **ComfyUI**：
  - 比對 `folder_paths.py` 新增的模型資料夾，同步更新 [comfy.py](../comfy.py)（`CATEGORY_FOLDERS`）、[verdict.py](../verdict.py)（`COMFY_CATEGORIES`）與 [modelmap.py](../modelmap.py)（`GENERATOR_FOLDERS` / `FOLDER_KINDS`）。
  - 拿 `Comfy-Org/workflow_templates` 新增的 workflow JSON 檢查 `comfy.workflow_models()` 是否能正確抽出所有模型名稱；ComfyUI 清理的核心安全底線是「寧可保守標為有引用／同名待核對，絕不能因為新節點欄位沒讀到而誤判為未引用」。

### Step 3：免大量實機資料的驗證方法（外部樣本 ＋ 合成測試）
不需要本機下載幾百 GB 模型或安裝所有語言 SDK，改用以下輕量測試法驗證規則：
1. **AI 模型規則測試**：直接從 `Comfy-Org/ComfyUI-Manager` 的 `model-list.json`、`ollama.com/library` 及 `Comfy-Org/workflow_templates` 抽出真實新模型檔名／repo 名稱，加入 [tests/test_modelmap.py](../tests/test_modelmap.py) 的測試清單（該檔本來就是為「本機沒有這些模型」所設計）。
2. **ComfyUI Workflow 解析測試**：從 `Comfy-Org/workflow_templates` 抽樣新節點或新 subgraph 結構，精簡為最小 JSON fixture，放進 [tests/test_comfyclean.py](../tests/test_comfyclean.py) 或對應測試驗證 `comfy.workflow_models()` 能命中。
3. **開發專案產物測試**：在 [tests/test_projects_cleanup.py](../tests/test_projects_cleanup.py) 中使用 `tempfile.TemporaryDirectory()` 建立僅幾位元組的最小假專案目錄（空標記檔 ＋ 空產物資料夾），同時撰寫**正向測試**（有 marker 應命中）與**負向測試**（缺 marker 或位於 `SKIP` 路徑下絕不誤報），並透過 [tests/test_native_scanner.py](../tests/test_native_scanner.py) 確認 Python 與 Rust native scanner 結果一致。

### Step 4：修改後必跑檢查清單
每次每月更新若有改動程式碼，完成前必須確認：
1. 若改了 [projects.py](../projects.py)：確認 [native/tarodisk-scanner/src/fast_tools.rs](../native/tarodisk-scanner/src/fast_tools.rs) 已同步並完成編譯。
2. 若新增任何使用者可見文字 key（例如 `projects.label.*`、`verdict.comfy.*`、`cleaners.target.*`）：同步更新 `locales/` 下全部 8 個語系檔，並執行：
   ```powershell
   py -3.12 check_i18n.py
   ```
3. 若變更會影響全盤掃描分類快取（如 `verdict.py` 規則或副檔名歸類）：檢查 [verdict.py](../verdict.py) 的 `RULES_VERSION` 是否需要遞增。
4. 執行完整單元測試：
   ```powershell
   py -3.12 -m unittest discover -s tests
   ```

### Step 5：更新紀錄表（Monthly Sync Log）
每次巡檢完成後，在下方表格新增一列紀錄檢查日期、參考來源、新增／調整項目與測試結果：

| 日期 | 巡檢範圍 | 主要參考上游版本／Commit | TaroDisk 異動摘要 | 驗證狀態 |
|---|---|---|---|---|
| 2026-12-13 | 初始基線建立 | 盤點 `projects.py`、`modelmap.py`、`aimodels.py`、`comfy.py` 與對應 GitHub 上游 | 建立本文件與每月比對 SOP | 文件建立完成 |
| 2026-12-13 | 第 1 次全量比對與套用（A 類項目） | `kondo`、`devprune`、`llama.cpp`、`diffusers`、`ollama`、`ComfyUI`（`folder_paths.py`）、`workflow_templates`、`ComfyUI_frontend` | 1. 開發產物新增 `.astro`、`.nx`、`.react-router`、Zig、Pixi、Godot 4、Elixir、Swift（Python + Rust 同步）<br>2. AI 模型新增 `MiniMax H3 Image`（修正與 `MiniMax H3` 順序）、`ModernBERT`、`EuroBERT`、`PLaMo`、`MOSS-Image`、`Fibo`、`StepVideo`、`SkyReels`、`Phonon`、`t2i_adapter`<br>3. 補齊 `.pt2` 副檔名與 ComfyUI 官方資料夾分類（`RULES_VERSION` 升至 4）、更新 8 語系與單元／差分測試 | `cargo test` 14 passed；`check_i18n.py` 8x1351 passed；`unittest` 197 passed |

---

## 6. 每月可直接貼給 AI 的執行 Prompt 範本與進階選項

### 每月執行 Prompt 範本
每個月要更新規則時，可直接開啟對話並貼上以下指令：

```text
請依照 docs/rule-sync-flow.md 的每月定時優化比對流程，幫我做本月的規則巡檢：
1. 上網查詢 docs/rule-sync-flow.md 第 2～4 節列出的 GitHub 上游專案（kondo、devprune、projclean、llama.cpp、diffusers、vllm、ComfyUI folder_paths.py、ComfyUI-Manager model-list.json、workflow_templates、ComfyUI_frontend）最近 30 天的更新與新增項目。
2. 與我目前 repo 的 projects.py、fast_tools.rs、modelmap.py、aimodels.py、comfy.py、verdict.py、cleaners.py 進行逐項比對。
3. 先輸出「差異建議表」（列出：來源專案、新增項目、建議放置的檔案／規則順序、安全風險評估、是否建議收錄），先不要直接改碼，等我確認後再一併修改並補上單元測試與 8 語系更新。
```

### 進階自動化方向（視需求選用）
- **半自動比對腳本**：未來若希望一鍵拉取上游清單差異，可比照 [tools/fetch_steam_titles.py](../tools/fetch_steam_titles.py) 的開發者工具模式，在 `tools/` 下新增純本機開發用的輔助腳本（例如抓取 `ComfyUI/folder_paths.py`、`ComfyUI-Manager/model-list.json`、`workflow_templates/templates/index.json` 與 `kondo` 的 `lib.rs` 並輸出未收錄項目報表），不進正式發行版執行檔。
- **每月排程提醒**：若想固定每月自動提醒或先跑外部檢查，可使用 `/schedule` 建立每月週期任務。
