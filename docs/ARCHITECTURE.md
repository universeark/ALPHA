# ALPHA - System Architecture

> **Architecture Version**: 1.0
> **Status**: Draft for Review
> **Last Updated**: 2026-11-23

---

## 1. High-Level Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              ALPHA SYSTEM                                     │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐   │
│  │   VOICE      │  │   TEXT/CHAT  │  │   VISION     │  │   SENSORS    │   │
│  │  INTERFACE   │  │  INTERFACE   │  │  INTERFACE   │  │  INTERFACE   │   │
│  └──────┬───────┘  └──────┬───────┘  └──────┬───────┘  └──────┬───────┘   │
│         │                 │                 │                 │            │
│         └─────────────────┼─────────────────┼─────────────────┘            │
│                           ▼                                                 │
│              ┌────────────────────────┐                                   │
│              │   MULTIMODAL FUSION    │                                   │
│              │   (Context Builder)    │                                   │
│              └───────────┬────────────┘                                   │
│                          │                                                │
│                          ▼                                                │
│  ┌──────────────────────────────────────────────────────────────────┐    │
│  │                      CORE ORCHESTRATOR                            │    │
│  │  ┌─────────┐ ┌─────────┐ ┌─────────┐ ┌─────────┐ ┌─────────┐    │    │
│  │  │ Intent  │ │Context  │ │ Memory  │ │Planning │ │ Tool    │    │    │
│  │  │Router   │ │Manager  │ │Manager  │ │Engine   │ │Registry │    │    │
│  │  └────┬────┘ └────┬────┘ └────┬────┘ └────┬────┘ └────┬────┘    │    │
│  └───────┼───────────┼───────────┼───────────┼───────────┼──────────┘    │
│          │           │           │           │           │               │
│          ▼           ▼           ▼           ▼           ▼               │
│  ┌──────────────────────────────────────────────────────────────────┐    │
│  │                    MESSAGE BUS (NATS)                             │    │
│  └──────────────────────────────────────────────────────────────────┘    │
│          │           │           │           │           │               │
│  ┌───────┴───────────┴───────────┴───────────┴───────────┴──────────┐    │
│  │                         SKILL ECOSYSTEM                            │    │
│  │  ┌────────┐ ┌────────┐ ┌────────┐ ┌────────┐ ┌────────┐          │    │
│  │  │ Home   │ │ Comms  │ │ Web/   │ │ Computer│ │ Custom │ ...     │    │
│  │  │ Auto   │ │ Hub    │ │ Browser│ │ Control │ │ Skills │          │    │
│  │  └────────┘ └────────┘ └────────┘ └────────┘ └────────┘          │    │
│  └──────────────────────────────────────────────────────────────────┘    │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Component Architecture

### 2.1 Audio Pipeline

```
┌─────────────────────────────────────────────────────────────────┐
│                      AUDIO PIPELINE                              │
├─────────────────────────────────────────────────────────────────┤
│                                                                  │
│  [Microphone] ──▶ [PortAudio] ──▶ [VAD] ──▶ [Ring Buffer]      │
│       │                                    │                    │
│       │                    ┌───────────────┴───────────────┐    │
│       │                    ▼                               ▼    │
│       │            [Wake Word]                        [STT]     │
│       │            (Porcupine)                     (Faster-    │
│       │                                             Whisper)   │
│       │                    │                               │    │
│       │                    └───────────────┬───────────────┘    │
│       │                                    ▼                    │
│       │                          [Message Bus]                  │
│       │                                    │                    │
│       │                    ┌───────────────┴───────────────┐    │
│       │                    ▼                               ▼    │
│       │            [Orchestrator]                    [TTS]      │
│       │                                    (Piper/Coqui)      │
│       │                    │                               │    │
│       │                    └───────────────┬───────────────┘    │
│       │                                    ▼                    │
│       │                          [Audio Output]                 │
│       │                          (PortAudio)                    │
│       │                                    │                    │
│       ▼                                    ▼                    │
│  [Speakers] ◀────────────────────────────────────────────────┘   │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

**Key Design Decisions:**
- **Ring Buffer**: 5-second rolling buffer for instant wake word response
- **VAD (Voice Activity Detection)**: Silero VAD - lightweight, accurate
- **Parallel Processing**: Wake word runs continuously; STT triggered on detection
- **Interruptible TTS**: Stop playback on new wake word / user speech

### 2.2 Core Orchestrator

```
┌─────────────────────────────────────────────────────────────────┐
│                     CORE ORCHESTRATOR                            │
├─────────────────────────────────────────────────────────────────┤
│                                                                  │
│  ┌─────────────────────────────────────────────────────────┐    │
│  │                   REQUEST HANDLER                          │    │
│  │  • Rate limiting  • Auth  • Validation  • Routing        │    │
│  └─────────────────────────┬────────────────────────────────┘    │
│                            │                                       │
│         ┌──────────────────┼──────────────────┐                  │
│         ▼                  ▼                  ▼                  │
│  ┌─────────────┐   ┌─────────────┐   ┌─────────────┐            │
│  │   INTENT    │   │  CONTEXT    │   │  MEMORY     │            │
│  │  ROUTER     │   │  MANAGER    │   │  MANAGER    │            │
│  │             │   │             │   │             │            │
│  │ • Fast Path │   │ • Conversation│   │ • Working   │            │
│  │ • LLM Path  │   │ • Session   │   │ • Episodic  │            │
│  │ • Hybrid    │   │ • User Profile│  │ • Semantic  │            │
│  │ • Fallback  │   │ • Device State│  │ • Procedural│            │
│  └──────┬──────┘   └──────┬──────┘   └──────┬──────┘            │
│         │                 │                 │                    │
│         └─────────────────┼─────────────────┘                    │
│                           ▼                                       │
│              ┌─────────────────────────┐                         │
│              │      PLANNING ENGINE     │                         │
│              │                          │                         │
│              │ • Goal Decomposition     │                         │
│              │ • Task DAG Construction  │                         │
│              │ • Resource Allocation    │                         │
│              │ • Adaptive Replanning    │                         │
│              └───────────┬──────────────┘                         │
│                          │                                         │
│                          ▼                                         │
│              ┌─────────────────────────┐                         │
│              │      TOOL EXECUTOR       │                         │
│              │                          │                         │
│              │ • Parallel Execution     │                         │
│              │ • Timeout/Retry          │                         │
│              │ • Sandbox (WASM)         │                         │
│              │ • Result Aggregation     │                         │
│              └───────────┬──────────────┘                         │
│                          │                                         │
│                          ▼                                         │
│              ┌─────────────────────────┐                         │
│              │      RESPONSE BUILDER    │                         │
│              │                          │                         │
│              │ • Streaming Response     │                         │
│              │ • Citation Injection     │                         │
│              │ • TTS Queue              │                         │
│              │ • Memory Update          │                         │
│              └──────────────────────────┘                         │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

### 2.3 Skill Framework

```
┌─────────────────────────────────────────────────────────────────┐
│                      SKILL FRAMEWORK                             │
├─────────────────────────────────────────────────────────────────┤
│                                                                  │
│  ┌──────────────┐    ┌──────────────┐    ┌──────────────┐      │
│  │   SKILL      │    │   SKILL      │    │   SKILL      │      │
│  │  MANIFEST    │    │  REGISTRY    │    │  SANDBOX     │      │
│  │              │    │              │    │              │      │
│  │ • name       │    │ • Discovery  │    │ • WASM       │      │
│  │ • version    │    │ • Resolution │    │ • Capabilities│     │
│  │ • capabilities│   │ • Loading    │    │ • Resource   │      │
│  │ • deps       │    │ • Lifecycle  │    │   Limits     │      │
│  │ • config     │    │ • Updates    │    │ • Monitoring │      │
│  │ • schema     │    │ • Health     │    │ • Isolation  │      │
│  └──────────────┘    └──────────────┘    └──────────────┘      │
│         │                   │                   │               │
│         └───────────────────┼───────────────────┘               │
│                             ▼                                    │
│              ┌─────────────────────────┐                         │
│              │      SKILL RUNTIME       │                         │
│              │                          │                         │
│              │ • Hot Reload (Dev)       │                         │
│              │ • Config Validation      │                         │
│              │ • Event Bus Access       │                         │
│              │ • Tool Registration      │                         │
│              │ • State Persistence      │                         │
│              │ • Inter-Skill Comm       │                         │
│              └──────────────────────────┘                         │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

**Skill Manifest Schema:**
```json
{
  "$schema": "https://alpha.dev/schemas/skill-manifest.json",
  "name": "home-automation",
  "version": "1.0.0",
  "description": "Home Assistant integration",
  "capabilities": ["device_control", "automation", "scene_management"],
  "permissions": [
    { "resource": "home_assistant", "actions": ["read", "write"] },
    { "resource": "mqtt", "actions": ["publish", "subscribe"] }
  ],
  "config": {
    "type": "object",
    "properties": {
      "ha_url": { "type": "string", "format": "uri" },
      "ha_token": { "type": "string", "secret": true }
    },
    "required": ["ha_url", "ha_token"]
  },
  "entry": "dist/index.js",
  "sdk_version": ">=1.0.0"
}
```

---

## 3. Data Flow

### 3.1 Voice Request Flow

```
User Speech
    │
    ▼
[Audio Pipeline] ──▶ Wake Word Detected
    │
    ▼
[STT] ──▶ Text Transcript
    │
    ▼
[Message Bus: "stt.result"] ──▶ [Orchestrator]
    │
    ▼
[Intent Router] ──▶ Fast Path Match?
    │                    │
    │ No                 │ Yes
    ▼                    ▼
[LLM Function Call]  [Direct Skill]
    │                    │
    └────────┬───────────┘
             ▼
    [Planning Engine] ──▶ Task DAG
             │
             ▼
    [Tool Executor] ──▶ Parallel Skill Execution
             │
             ▼
    [Response Builder] ──▶ Streaming Text + Citations
             │
             ▼
    [TTS Queue] ──▶ Audio Chunks
             │
             ▼
    [Audio Output] ──▶ User Hears Response
             │
             ▼
    [Memory Update] ──▶ Episodic + Semantic Store
```

### 3.2 Proactive Suggestion Flow

```
[Pattern Learner] (Background)
    │
    ▼
[Anomaly/Opportunity Detected]
    │
    ▼
[Message Bus: "proactive.suggestion"]
    │
    ▼
[Orchestrator] ──▶ Context Check (Focus mode? Time? User prefs?)
    │
    ▼
[Should Notify?] ──▶ Yes ──▶ [Notification Builder]
    │                    │
    │ No                 ▼
    ▼              [TTS/Visual Notification]
    │                    │
    └────────────────────┘
                         ▼
                  [User Response] ──▶ [Feedback Loop]
```

---

## 4. Technology Stack

### 4.1 Core Runtime

| Layer | Technology | Version | Rationale |
|-------|------------|---------|-----------|
| **API Server** | Node.js + TypeScript | 22 LTS | Type safety, ecosystem |
| **ML Services** | Python | 3.12+ | ML ecosystem, async |
| **Message Bus** | NATS | 2.10+ | Low latency, persistence, clustering |
| **API Protocol** | tRPC + WebSockets | Latest | Type-safe, real-time |
| **Primary DB** | SQLite (embedded) | 3.45+ | Zero-config, reliable |
| **Multi-user DB** | PostgreSQL | 16+ | Scalability, JSONB |
| **Vector DB** | ChromaDB | 0.5+ | Embedded, filtering, HNSW |
| **Cache/Queue** | Redis | 7.2+ | Sessions, rate limiting, BullMQ |
| **Config** | YAML + JSON Schema | - | Human + machine readable |
| **Logging** | Pino (JS) / structlog (Py) | Latest | Structured, fast |
| **Metrics** | Prometheus Client | Latest | Industry standard |
| **Tracing** | OpenTelemetry | Latest | Vendor-neutral |
| **Containers** | Docker + Compose | Latest | Universal deployment |

### 4.2 ML/AI Stack

| Component | Local (Primary) | Cloud (Fallback) | Selection |
|-----------|-----------------|------------------|-----------|
| **STT** | Faster-Whisper Large-v3 | OpenAI Whisper API | Privacy → Local |
| **TTS** | Piper (Speed) / Coqui (Quality) | ElevenLabs / OpenAI | Speed → Piper |
| **Wake Word** | Porcupine | - | Accuracy critical |
| **LLM** | Llama 3.1 8B/70B (Ollama) | GPT-4o / Claude 3.5 | Privacy → Local |
| **Embeddings** | BGE-M3 / E5-Mistral | OpenAI / Voyage | Local default |
| **Vision** | LLaVA / Moondream | GPT-4o / Claude | Local for privacy |
| **OCR** | PaddleOCR | - | Local only |

### 4.3 Frontend Stack

| Layer | Technology |
|-------|------------|
| **Web Dashboard** | React 19 + TypeScript + Vite |
| **State** | TanStack Query + Zustand |
| **Real-time** | tRPC WebSocket Links |
| **UI Components** | Radix UI + Tailwind CSS |
| **Charts** | Recharts / Tremor |
| **PWA** | Vite PWA Plugin |
| **Mobile** | React Native (Expo) / Capacitor |
| **Desktop** | Tauri (Rust + WebView) |

---

## 5. Deployment Architecture

### 5.1 Single-Node (Recommended for Personal)

```
┌─────────────────────────────────────────────────────────────┐
│                    HOST MACHINE                              │
│  ┌─────────────────────────────────────────────────────┐    │
│  │                  DOCKER COMPOSE                      │    │
│  │  ┌────────┐ ┌────────┐ ┌────────┐ ┌────────┐       │    │
│  │  │  API   │ │Dashboard│ │ NATS   │ │ Chroma │       │    │
│  │  │ Server │ │ (Nginx) │ │        │ │  DB    │       │    │
│  │  └────────┘ └────────┘ └────────┘ └────────┘       │    │
│  │  ┌────────┐ ┌────────┐ ┌────────┐ ┌────────┐       │    │
│  │  │ Ollama │ │ Mosquitto│ │ Redis  │ │ Prometheus│    │
│  │  │ (LLM)  │ │ (MQTT)  │ │        │ │ + Grafana │    │
│  │  └────────┘ └────────┘ └────────┘ └────────┘       │    │
│  │  ┌────────┐ ┌────────┐                             │    │
│  │  │ STT    │ │ TTS    │                             │    │
│  │  │ Service│ │ Service│                             │    │
│  │  └────────┘ └────────┘                             │    │
│  └─────────────────────────────────────────────────────┘    │
│                                                             │
│  Hardware: Mini PC / Old Laptop / NAS                       │
│  Min Specs: i5+ / 16GB RAM / 256GB NVMe / GPU optional     │
│                                                             │
└─────────────────────────────────────────────────────────────┘
```

### 5.2 Raspberry Pi 5 Deployment

```
┌─────────────────────────────────────────────────────────────┐
│                  RASPBERRY PI 5 (8GB)                        │
│                                                              │
│  ┌─────────────────────────────────────────────────────┐    │
│  │                  DOCKER COMPOSE (ARM64)              │    │
│  │  ┌────────┐ ┌────────┐ ┌────────┐ ┌────────┐       │    │
│  │  │  API   │ │Dashboard│ │ NATS   │ │ Chroma │       │    │
│  │  │ Server │ │ (Nginx) │ │        │ │  DB    │       │    │
│  │  └────────┘ └────────┘ └────────┘ └────────┘       │    │
│  │  ┌────────┐ ┌────────┐ ┌────────┐                   │    │
│  │  │ Ollama │ │ Mosquitto│ │ Redis  │                  │    │
│  │  │(llama.cpp)│ │ (MQTT) │ │        │                  │    │
│  │  └────────┘ └────────┘ └────────┘                   │    │
│  │  ┌────────┐ ┌────────┐ ┌────────┐                   │    │
│  │  │Whisper.cpp│ │ Piper  │ │ HA     │                  │    │
│  │  │ (STT)   │ │ (TTS)  │ │ Core   │                  │    │
│  │  └────────┘ └────────┘ └────────┘                   │    │
│  └─────────────────────────────────────────────────────┘    │
│                                                              │
│  Accelerators: Coral TPU / Hailo-8 (Optional)               │
│  Storage: NVMe HAT + SSD (Required for performance)         │
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

### 5.3 Multi-Node / Production

```
┌─────────────────────────────────────────────────────────────┐
│                    KUBERNETES CLUSTER                        │
│                                                              │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐          │
│  │  API Pods   │  │ Dashboard   │  │  Worker     │          │
│  │  (HPA)      │  │  (Static)   │  │  Pods       │          │
│  └──────┬──────┘  └──────┬──────┘  └──────┬──────┘          │
│         │                │                │                  │
│         └────────────────┼────────────────┘                  │
│                          ▼                                   │
│              ┌─────────────────────┐                         │
│              │   NATS Cluster      │                         │
│              │   (3+ nodes)        │                         │
│              └──────────┬──────────┘                         │
│                         │                                    │
│         ┌───────────────┼───────────────┐                   │
│         ▼               ▼               ▼                   │
│  ┌─────────────┐ ┌─────────────┐ ┌─────────────┐           │
│  │ PostgreSQL  │ │  ChromaDB   │ │   Redis     │           │
│  │  (Primary)  │ │  (Cluster)  │ │  (Cluster)  │           │
│  └─────────────┘ └─────────────┘ └─────────────┘           │
│                                                              │
│  ┌─────────────┐ ┌─────────────┐ ┌─────────────┐           │
│  │  Ollama     │ │  GPU Nodes  │ │  HA Proxy   │           │
│  │  (LLM)      │ │  (STT/TTS)  │ │  (Ingress)  │           │
│  └─────────────┘ └─────────────┘ └─────────────┘           │
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

---

## 6. Security Architecture

### 6.1 Trust Boundaries

```
┌─────────────────────────────────────────────────────────────┐
│                      TRUST ZONES                             │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  ┌─────────────────────────────────────────────────────┐    │
│  │              ZONE 0: HARDWARE ROOT OF TRUST         │    │
│  │  TPM 2.0 / Secure Enclave / Hardware Keys           │    │
│  └─────────────────────────────────────────────────────┘    │
│                              │                               │
│  ┌─────────────────────────────────────────────────────┐    │
│  │              ZONE 1: CORE SYSTEM (TRUSTED)          │    │
│  │  Orchestrator, Message Bus, Memory, Auth, Crypto    │    │
│  │  Runs with minimal privileges, signed binaries      │    │
│  └─────────────────────────────────────────────────────┘    │
│                              │                               │
│  ┌─────────────────────────────────────────────────────┐    │
│  │              ZONE 2: SKILL RUNTIME (SANDBOXED)      │    │
│  │  WASM / gVisor / Firecracker                        │    │
│  │  Capability-based permissions, resource limits      │    │
│  └─────────────────────────────────────────────────────┘    │
│                              │                               │
│  ┌─────────────────────────────────────────────────────┐    │
│  │              ZONE 3: EXTERNAL SERVICES (UNTRUSTED)  │    │
│  │  Cloud APIs, Web Services, User Code                │    │
│  │  Network policies, egress control, rate limiting    │    │
│  └─────────────────────────────────────────────────────┘    │
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

### 6.2 Data Encryption

| Data Type | At Rest | In Transit | Key Management |
|-----------|---------|------------|----------------|
| **User Config** | AES-256-GCM | TLS 1.3 | User password → PBKDF2 → DEK |
| **Conversations** | AES-256-GCM | TLS 1.3 | Per-session keys, rotated |
| **Memory/Embeddings** | AES-256-GCM | TLS 1.3 | Master key in TPM |
| **Skill Data** | AES-256-GCM | TLS 1.3 | Per-skill keys |
| **Backups** | Age/GPG | TLS 1.3 | User-controlled keys |
| **Model Weights** | Verified checksums | TLS 1.3 | Cosign signatures |

### 6.3 Network Policies

```yaml
# Example Kubernetes NetworkPolicy
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: skill-sandbox-egress
spec:
  podSelector:
    matchLabels:
      zone: skill-runtime
  policyTypes:
  - Egress
  egress:
  - to:
    - podSelector:
        matchLabels:
          service: message-bus
    ports:
    - protocol: TCP
      port: 4222
  - to:
    - podSelector:
        matchLabels:
          service: vector-db
    ports:
    - protocol: TCP
      port: 8000
  # NO direct internet access
```

---

## 7. Observability Architecture

### 7.1 Metrics Collection

```
┌─────────────────────────────────────────────────────────────┐
│                    METRICS PIPELINE                          │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  [Services] ──▶ [Prometheus Client] ──▶ [Prometheus Server] │
│      │                                           │           │
│      │                    ┌──────────────────────┘           │
│      │                    ▼                                  │
│      │              [Alertmanager] ──▶ [Notifications]       │
│      │                    │                                  │
│      │                    ▼                                  │
│      │              [Grafana Dashboards]                     │
│      │                    │                                  │
│      └───────────────────┘                                  │
│                          │                                  │
│                          ▼                                  │
│              [Long-term Storage: Thanos/VictoriaMetrics]   │
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

**Key Metrics:**
- **Latency**: p50, p95, p99 for each pipeline stage
- **Throughput**: Requests/sec, tokens/sec, audio chunks/sec
- **Errors**: Rate, types, by component
- **Resources**: CPU, Memory, GPU, Disk, Network
- **Business**: Active users, skill usage, task success rate

### 7.2 Distributed Tracing

```
Request: "Turn on living room lights"
│
├── [API Gateway] (5ms)
│   └── Auth Check (1ms)
│
├── [Intent Router] (50ms)
│   ├── Fast Path Check (2ms) ✓
│   └── Skill Resolution (3ms)
│
├── [Planning] (10ms)
│   └── Task DAG Build (5ms)
│
├── [Tool Executor] (1200ms)
│   ├── [Home Assistant Skill] (1100ms)
│   │   ├── WebSocket Connect (50ms)
│   │   ├── Service Call (1000ms)
│   │   └── Response Parse (10ms)
│   └── [Confirmation TTS] (800ms) ───┐
│                                        │ PARALLEL
├── [Memory Update] (20ms) ◄────────────┘
│
└── [Response] (5ms)
```

### 7.3 Structured Logging

```json
{
  "timestamp": "2026-11-23T21:00:00.123Z",
  "level": "info",
  "service": "orchestrator",
  "trace_id": "abc123",
  "span_id": "def456",
  "event": "skill.execution.complete",
  "skill": "home-automation",
  "action": "light.turn_on",
  "entity": "light.living_room",
  "duration_ms": 1100,
  "success": true,
  "user_id": "user_123",
  "session_id": "sess_789"
}
```

---

## 8. Configuration Architecture

### 8.1 Config Hierarchy

```
┌─────────────────────────────────────────────────────────────┐
│                    CONFIG LAYERS (Priority Order)            │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  1. DEFAULTS (Baked into binary/image)                      │
│     └── sensible defaults for all settings                  │
│                                                              │
│  2. SYSTEM CONFIG (/etc/alpha/config.yaml)                  │
│     └── Machine-specific: hardware, paths, network          │
│                                                              │
│  3. USER CONFIG (~/.config/alpha/config.yaml)               │
│     └── Personal preferences, API keys, integrations        │
│                                                              │
│  4. ENVIRONMENT VARIABLES (ALPHA_*)                         │
│     └── Overrides for containers, CI/CD                     │
│                                                              │
│  5. RUNTIME OVERRIDES (API / UI)                            │
│     └── Hot-reloadable settings via dashboard               │
│                                                              │
│  MERGE STRATEGY: Deep merge, arrays replace                 │
│  VALIDATION: JSON Schema at each layer                      │
│  SECRETS: Referenced by key, resolved from secret store     │
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

### 8.2 Config Schema (Excerpt)

```yaml
# config.yaml
system:
  data_dir: "/var/lib/alpha"
  log_level: "info"
  log_format: "json"

audio:
  input_device: "default"
  output_device: "default"
  sample_rate: 16000
  channels: 1
  vad_threshold: 0.5
  buffer_duration_sec: 5

wake_word:
  engine: "porcupine"
  sensitivity: 0.7
  keywords:
    - "alpha"
    - "hey alpha"
  custom_keywords: []

stt:
  engine: "faster-whisper"
  model: "large-v3"
  device: "cuda"  # cpu, cuda, auto
  compute_type: "float16"
  language: "auto"
  beam_size: 5
  cloud_fallback:
    enabled: false
    provider: "openai"
    threshold_confidence: 0.7

tts:
  engine: "piper"
  voice: "en_US-lessac-medium"
  speed: 1.0
  streaming: true
  cloud_fallback:
    enabled: false
    provider: "elevenlabs"

llm:
  router:
    strategy: "privacy_first"  # privacy_first, quality_first, cost_first
  local:
    enabled: true
    provider: "ollama"
    models:
      - name: "llama3.1:8b"
        tasks: ["chat", "function_calling"]
      - name: "nemotron-3-ultra"
        tasks: ["reasoning", "coding"]
  cloud:
    enabled: true
    providers:
      - name: "openai"
        models: ["gpt-4o", "gpt-4o-mini"]
      - name: "anthropic"
        models: ["claude-3-5-sonnet"]

memory:
  working:
    max_tokens: 8192
  episodic:
    vector_db: "chroma"
    collection: "conversations"
    embedding_model: "bge-m3"
    max_results: 10
  semantic:
    vector_db: "chroma"
    collection: "knowledge"
    embedding_model: "bge-m3"

skills:
  auto_load: true
  sandbox: "wasm"
  resource_limits:
    cpu_percent: 50
    memory_mb: 512
    timeout_sec: 30
  marketplace:
    enabled: true
    auto_update: false

home_assistant:
  enabled: true
  url: "http://homeassistant.local:8123"
  token: "${HA_TOKEN}"
  auto_discover: true

observability:
  metrics:
    enabled: true
    port: 9090
  tracing:
    enabled: true
    sampling_rate: 0.1
  logging:
    level: "info"
    format: "json"
    outputs: ["stdout", "file"]
```

---

## 9. API Design

### 9.1 tRPC Router Structure

```typescript
// Server-side router
export const appRouter = createTRPCRouter({
  // Health & System
  health: healthRouter,
  system: systemRouter,
  config: configRouter,
  
  // Voice Pipeline
  audio: audioRouter,
  stt: sttRouter,
  tts: ttsRouter,
  wakeWord: wakeWordRouter,
  
  // Conversation
  chat: chatRouter,
  memory: memoryRouter,
  
  // Skills & Automation
  skills: skillsRouter,
  automations: automationsRouter,
  
  // Integrations
  homeAssistant: homeAssistantRouter,
  email: emailRouter,
  calendar: calendarRouter,
  browser: browserRouter,
  computer: computerRouter,
  
  // Knowledge
  documents: documentsRouter,
  rag: ragRouter,
  
  // Observability
  metrics: metricsRouter,
  logs: logsRouter,
  traces: tracesRouter,
});

// Example: Chat Router
const chatRouter = createTRPCRouter({
  // Streaming chat completion
  stream: protectedProcedure
    .input(z.object({
      messages: z.array(messageSchema),
      model: z.string().optional(),
      tools: z.array(toolSchema).optional(),
      stream: z.boolean().default(true),
    }))
    .subscription(async function* ({ input, ctx }) {
      for await (const chunk of ctx.llm.streamChat(input)) {
        yield chunk;
      }
    }),

  // Get conversation history
  history: protectedProcedure
    .input(z.object({
      sessionId: z.string().optional(),
      limit: z.number().default(50),
      before: z.string().datetime().optional(),
    }))
    .query(async ({ input, ctx }) => {
      return ctx.memory.getConversationHistory(input);
    }),

  // Delete conversation
  delete: protectedProcedure
    .input(z.object({ sessionId: z.string() }))
    .mutation(async ({ input, ctx }) => {
      return ctx.memory.deleteConversation(input.sessionId);
    }),
});
```

### 9.2 WebSocket Events

```typescript
// Client → Server
interface ClientEvents {
  // Audio streaming
  'audio:chunk': { data: ArrayBuffer; sampleRate: number };
  'audio:end': { sessionId: string };
  
  // Chat
  'chat:message': { text: string; sessionId?: string };
  'chat:interrupt': { sessionId: string };
  
  // Skills
  'skill:call': { skill: string; action: string; params: unknown };
  'skill:install': { source: string; config: Record<string, unknown> };
  
  // System
  'config:update': { key: string; value: unknown };
  'system:restart': void;
}

// Server → Client
interface ServerEvents {
  // Audio
  'audio:tts_chunk': { data: ArrayBuffer; sampleRate: number; isFinal: boolean };
  'audio:stt_partial': { text: string; isFinal: boolean };
  'audio:stt_final': { text: string; confidence: number };
  'audio:wake_word': { keyword: string; confidence: number };
  
  // Chat
  'chat:token': { token: string; sessionId: string };
  'chat:tool_call': { tool: string; args: unknown };
  'chat:tool_result': { tool: string; result: unknown };
  'chat:complete': { sessionId: string; usage: Usage };
  'chat:error': { code: string; message: string };
  
  // System
  'system:status': { status: 'starting' | 'ready' | 'busy' | 'error' };
  'system:metrics': MetricsSnapshot;
  'skill:installed': SkillManifest;
  'skill:updated': SkillManifest;
  'skill:error': { skill: string; error: string };
  
  // Proactive
  'proactive:suggestion': ProactiveSuggestion;
  'notification:new': Notification;
}
```

---

## 10. Development Workflow

### 10.1 Monorepo Structure

```
ALPHA/
├── package.json              # Root package.json with workspaces
├── turbo.json                # Turborepo config
├── tsconfig.base.json        # Base TypeScript config
├── eslint.config.js          # ESLint flat config
├── prettier.config.js        # Prettier config
├── .github/
│   └── workflows/            # CI/CD pipelines
├── apps/
│   ├── api/                  # tRPC API server
│   ├── dashboard/            # React web dashboard
│   ├── mobile/               # React Native app
│   ├── desktop/              # Tauri desktop app
│   └── cli/                  # CLI tool
├── packages/
│   ├── core/                 # Shared types, utils, constants
│   ├── audio/                # Audio pipeline (Node + Rust)
│   ├── stt/                  # STT integrations
│   ├── tts/                  # TTS integrations
│   ├── wake-word/            # Wake word bindings
│   ├── llm/                  # LLM router + providers
│   ├── memory/               # Memory management
│   ├── skills/               # Skill framework
│   ├── automations/          # Automation engine
│   ├── rag/                  # RAG pipeline
│   ├── computer/             # OS automation
│   ├── browser/              # Browser automation
│   ├── comms/                # Email, calendar, messaging
│   ├── security/             # Auth, crypto, sandbox
│   └── observability/        # Logging, metrics, tracing
├── services/                 # Docker services (NATS, Chroma, etc.)
├── infrastructure/           # Docker, K8s, Nix, scripts
├── docs/                     # Architecture, API, guides
├── research/                 # Competitive analysis
└── tests/                    # Unit, integration, e2e, benchmarks
```

### 10.2 CI/CD Pipeline

```yaml
# .github/workflows/ci.yml
name: CI
on: [push, pull_request]
jobs:
  lint:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
      - run: pnpm install --frozen-lockfile
      - run: pnpm lint
      - run: pnpm typecheck
  
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
      - run: pnpm install --frozen-lockfile
      - run: pnpm test:unit
      - run: pnpm test:integration
  
  build:
    needs: [lint, test]
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
      - run: pnpm install --frozen-lockfile
      - run: pnpm build
      - uses: docker/build-push-action@v5
        with:
          push: false
          tags: alpha/api:test
          load: true

  e2e:
    needs: build
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: pnpm test:e2e
  
  release:
    needs: [lint, test, build, e2e]
    if: github.ref == 'refs/heads/main'
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: pnpm release
      - uses: docker/build-push-action@v5
        with:
          push: true
          tags: ghcr.io/alpha/api:${{ github.sha }}
```

---

## 11. Performance Targets

| Metric | Target | Measurement |
|--------|--------|-------------|
| **Wake Word Detection** | <200ms | Audio → Detection |
| **STT (Local)** | <500ms | Speech → Text |
| **TTS First Byte** | <200ms | Text → Audio Start |
| **End-to-End (Simple)** | <1.5s | Wake → Response Start |
| **End-to-End (Complex)** | <5s | Wake → Action Complete |
| **STT WER (Clean)** | <5% | Word Error Rate |
| **STT WER (Noisy)** | <15% | Word Error Rate |
| **Uptime** | 99.9% | Local deployment |
| **Memory (Idle)** | <4GB | RSS |
| **Memory (Active)** | <16GB | RSS |
| **CPU (Idle)** | <10% | Average |
| **CPU (Active)** | <80% | Peak (local LLM) |
| **Skill Cold Start** | <100ms | Load + Init |
| **Skill Hot Reload** | <50ms | Dev mode |

---

## 12. Future Extensibility

### 11.1 Plugin Protocol (Open)

```typescript
// External assistants can connect via standard protocol
interface AlphaProtocol {
  // Capability negotiation
  negotiate: (caps: ClientCapabilities) => ServerCapabilities;
  
  // Session management
  createSession: (params: SessionParams) => Session;
  closeSession: (sessionId: string) => void;
  
  // Streaming chat
  chat: (sessionId: string, input: ChatInput) => AsyncIterable<ChatChunk>;
  
  // Tool invocation
  invokeTool: (sessionId: string, tool: ToolCall) => ToolResult;
  
  // Skill management
  listSkills: () => SkillManifest[];
  installSkill: (source: string) => SkillManifest;
  
  // Events
  onEvent: (event: AlphaEvent) => void;
}
```

### 11.2 Federation Protocol

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│  ALPHA      │     │  ALPHA      │     │  ALPHA      │
│  (Home)     │◄───►│  (Phone)    │◄───►│  (Laptop)   │
└─────────────┘     └─────────────┘     └─────────────┘
       │                   │                   │
       └───────────────────┼───────────────────┘
                           ▼
              ┌─────────────────────────┐
              │   ENCRYPTED P2P SYNC    │
              │   (libp2p / WebRTC)     │
              │   - Conversations       │
              │   - Preferences         │
              │   - Memories            │
              │   - Skills              │
              └─────────────────────────┘
```

---

## 13. Appendix: Decision Log

| Date | Decision | Rationale | Alternatives Considered |
|------|----------|-----------|------------------------|
| 2026-11-23 | TypeScript + Python polyglot | Best of both ecosystems | Pure TS (ml limited), Pure Py (API weak) |
| 2026-11-23 | NATS for message bus | Low latency, persistence, clustering | Redis Streams, Kafka, RabbitMQ |
| 2026-11-23 | tRPC for API | Type-safe end-to-end, WebSocket native | GraphQL, REST, gRPC |
| 2026-11-23 | SQLite + ChromaDB embedded | Zero-config, local-first | PostgreSQL + pgvector, Pinecone |
| 2026-11-23 | WASM for skill sandbox | Portable, fast, secure | gVisor, Firecracker, containers |
| 2026-11-23 | Porcupine for wake word | Best accuracy, free personal | OpenWakeWord, Precise, Snowboy |
| 2026-11-23 | Faster-Whisper for STT | 4x speed, same accuracy | Whisper.cpp, Vosk, Cloud only |
| 2026-11-23 | Piper for TTS | Fast, 100+ voices, local | Coqui, Bark, Cloud only |
| 2026-11-23 | Llama 3.1 via Ollama | Easy local LLM, good perf | llama.cpp direct, vLLM, TGI |
| 2026-11-23 | Tauri for desktop | Small, secure, native | Electron, Wails, Native |

---

*Document Version: 1.0*
*Status: Draft - Review Required*
*Next Update: After prototype validation*