# Model and Engine Selection Architecture

This document evaluates foundation models and serving engines for an automotive service-centre call analysis system in Tamil Nadu, India.

---

## 1. Executive Summary & Recommendation

| Component | Recommendation | Licence | Commercial Use |
| :--- | :--- | :--- | :--- |
| **Primary Production Model** | `openai/gpt-oss-20b` (pre-compressed / quantized) | Apache 2.0 | Yes (Unrestricted) |
| **Cost-Optimized Indic Model** | `Qwen/Qwen2.5-14B-Instruct` or `Qwen/Qwen2.5-7B-Instruct` | Apache 2.0 | Yes (Unrestricted) |
| **Edge / Ultra-Budget Indic** | `sarvamai/sarvam-2b-v0.5` | Apache 2.0 | Yes (Unrestricted) |
| **GPU Serving Engine** | **vLLM** (pinned: `v0.6.3.post1`) | Apache 2.0 | Yes (Unrestricted) |
| **CPU / Dev Engine** | **llama.cpp (`llama-server`)** | MIT | Yes (Unrestricted) |
| **Gateway / Reverse Proxy** | **Custom Python Async Proxy** | MIT / Python Software Foundation | Yes (Unrestricted) |

---

## 2. In-Depth Model Evaluation

### 2.1 Candidate 1: `openai/gpt-oss-20b` (Primary Baseline)
* **Licence**: Apache 2.0 (Permissive commercial use).
* **Fit for Purpose**: The existing product prompts are already tuned for this model family with `reasoning_effort: "low"`. Self-hosting `gpt-oss-20b` preserves prompt behavior, JSON schema adherence, and extraction accuracy without requiring prompt re-engineering.
* **Architecture & Memory Footprint**:
  * 20 billion parameters.
  * **Published Format**: `gpt-oss-20b` is distributed in pre-compressed/quantized format (4-bit/mxfp/AWQ).
  * **Memory Need**: Weights consume only **~11 – 12 GB**. With PagedAttention KV cache supporting 4,000–6,000 context tokens across 10 concurrent requests, the entire working memory is **~14 – 16 GB VRAM**.
  * **Hardware Compatibility**: Fits easily on a single **16 GB or 24 GB GPU** (such as an NVIDIA RTX 4080 16GB, RTX 4090 24GB, RTX 3090 24GB, or cloud NVIDIA L4 24GB). Multi-GPU tensor parallelism is not required.
* **Speed Profile**:
  * On an NVIDIA RTX 4090 (24GB) or L4 (24GB) using vLLM continuous batching and automatic prefix caching:
    * Prefill latency (TTFT for 4,000 tokens with prefix cache hit): **~300 – 450 ms**.
    * Generation speed: **~70 – 98 tokens/sec**.
    * Total latency for a 300-token JSON completion: **~1.9 – 2.8 seconds**, satisfying the product's 1.5 – 3.0s SLA under concurrent load.

---

### 2.2 Candidate 2: `openai/gpt-oss-120b` (High-End Baseline)
* **Licence**: Apache 2.0.
* **Hardware & Memory Requirements**:
  * 120 billion parameters.
  * Compressed format requires **~65 – 75 GB** just for weights, demanding at least $2 \times \text{A100 80GB}$ or $4 \times \text{RTX 4090 24GB}$ with tensor parallelism ($TP=4$).
  * Uncompressed (FP16) requires $>240\text{ GB}$ ($4 \times \text{A100 80GB}$).
* **Cost Comparison**:
  * Cloud GPU rental for multi-A100 clusters costs $\sim \$12.00 - \$16.00/\text{hour}$ ($\sim \$8{,}500 - \$11{,}500/\text{month}$).
  * A single 16GB–24GB GPU for `gpt-oss-20b` costs $\sim \$0.40 - \$0.80/\text{hour}$ ($\sim \$300 - \$580/\text{month}$).
* **Can the 20B Model Replace the 120B Model?**:
  * **Yes, decisively.** The service-centre task is information extraction and classification:
    1. Extract complaint categories against a fixed taxonomy.
    2. Assess customer mood (label, confidence score, evidence quote).
    3. Boolean escalation flag.
    4. Suggest 2–3 next questions in the customer's language.
    5. Post-call summary.
  * The 120B model's multi-step mathematical/code reasoning capabilities are unnecessary for structured transcript analysis. A 20B model (especially with your team's LoRA adapter) delivers identical accuracy at a fraction of the latency and $10\times$ lower compute cost.

---

### 2.3 Alternative Open Models for South Indian Languages (Tamil, Telugu, Kannada, Malayalam, Tanglish)

Calls in Tamil Nadu service centres feature code-mixing (**Tanglish**: Tamil written in Latin script or mixed with English terms), pure Tamil script, and regional customer dialects.

#### 1. `Qwen/Qwen2.5-14B-Instruct` & `Qwen2.5-7B-Instruct`
* **Licence**: **Apache 2.0** (Fully permissive for commercial use).
* **Strengths**:
  * Outstanding multilingual vocabulary compression ratio. Indic tokens are efficiently tokenized without ballooning token lengths.
  * Native adherence to strict JSON formatting without schema hallucinations.
  * Exceptional phonetic comprehension of code-mixed Indian English / Tanglish.
* **Memory & Hardware**:
  * **Qwen2.5-7B-Instruct (4-bit/FP8)**: Fits in **8 GB – 12 GB VRAM** (RTX 3060/4060 or T4).
  * **Qwen2.5-14B-Instruct (AWQ/GPTQ/FP8)**: Fits in **14 GB – 16 GB VRAM** (RTX 4080 16GB, RTX 4090, or L4).

#### 2. `sarvamai/sarvam-2b-v0.5`
* **Licence**: **Apache 2.0**.
* **Strengths**: Specifically trained on 10 Indian languages (including Tamil, Telugu, Kannada, Malayalam, and Hindi). Exceptionally lightweight.
* **Hardware**: Requires only **~4 GB VRAM**. Can run fast even on CPU using `llama.cpp`.
* **Trade-off**: Requires careful fine-tuning for strict JSON schemas; 2B models can struggle with complex 6,000-token call contexts unless adapted.

---

## 3. Serving Engine Architecture

### 3.1 GPU Production: vLLM (pinned: `v0.6.3.post1`)
* **Licence**: Apache 2.0.
* **Key Advantages for Call Analysis**:
  * **PagedAttention**: Eliminates memory fragmentation in KV caching. When 10 concurrent phone calls push transcripts every few seconds, vLLM dynamically allocates cache blocks.
  * **Automatic Prefix Caching (`--enable-prefix-caching`)**: Because every request from the product shares identical system instructions and taxonomy guidelines (800–1,500 prompt tokens), vLLM caches the prompt prefix. Subsequent TTFT drops by **60 – 80%**, slashing latency down to $<450\text{ ms}$.
  * **Continuous Batching**: Incoming requests from different live calls are processed immediately without waiting for previous completions to finish.
  * **Dynamic LoRA Serving (`--enable-lora`)**: The engine can host the base model and dynamically route requests to the teammate's fine-tuned adapter (`--lora-modules call-adapter=/path/to/adapter`) without restarting the server.

### 3.2 CPU Development: llama.cpp (`llama-server`)
* **Licence**: MIT.
* **Key Advantages for Local Dev**:
  * Runs on CPU without NVIDIA drivers.
  * Highly optimized AVX2/AVX-512 acceleration.
  * Reads GGUF models directly (`Q4_K_M`, `Q8_0`).
  * Emulates the standard OpenAI `/v1/chat/completions` API out of the box.

---

## 4. Gateway & Reverse Proxy Layer

While vLLM provides an OpenAI-compatible endpoint, production resilience requires an admission control layer:

```
[Service Centre App]
        │
        ▼ (Port 8091: Bearer Token Auth + Concurrency Limiter)
┌────────────────────────────────────────────────────────┐
│               Gateway / Thin Proxy                      │
│  - Validates Authorization: Bearer <API_KEY>           │
│  - Active request counter (Semaphore <= 10)            │
│  - If active >= 10: immediate HTTP 429 / 503           │
│    with "Retry-After: 2" header (prevents hanging)     │
│  - Request timeout watchdog (30s)                      │
│  - Production Safety: Mock fallback is OFF by default  │
└────────────────────────────────────────────────────────┘
        │
        ▼ (Port 8000: Internal Docker Network)
┌────────────────────────────────────────────────────────┐
│           vLLM Engine (GPU) / llama.cpp (CPU)          │
│  - Base model (gpt-oss-20b or Qwen2.5)                 │
│  - Dynamic LoRA adapter support                        │
│  - Prefix caching enabled                              │
└────────────────────────────────────────────────────────┘
```
