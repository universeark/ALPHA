# 🤖 ALPHA - Your Personal JARVIS

> **A truly intelligent, privacy-first, personal AI assistant that learns, reasons, anticipates, and acts on your behalf.**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.0+-blue.svg)](https://www.typescriptlang.org/)
[![Python](https://img.shields.io/badge/Python-3.12+-green.svg)](https://www.python.org/)
[![Docker](https://img.shields.io/badge/Docker-Ready-blue.svg)](https://www.docker.com/)

---

## 🎯 Vision

ALPHA is not just another voice assistant. It's a **personal AI companion** that:

- 🧠 **Understands context** - Remembers conversations, learns your patterns, anticipates needs
- 🔒 **Respects privacy** - Local-first, encrypted, zero cloud by default
- 🛠️ **Actually does things** - Controls your computer, automates your home, manages your communications
- 📚 **Grows with you** - Learns from every interaction, acquires new skills
- 🌐 **Works everywhere** - Voice, web, mobile, desktop, watch - seamless handoff

---

## ✨ Key Features

### 🎙️ **Voice-First Interface**
- **Wake Word**: "Hey ALPHA" (Porcupine - best accuracy)
- **STT**: Faster-Whisper (local, 50+ languages, <500ms)
- **TTS**: Piper + Coqui (local, expressive, voice cloning)
- **Interruptible**: Natural conversation flow

### 🧠 **Intelligent Reasoning**
- **Local LLMs**: Llama 3.1, Nemotron, Qwen via Ollama
- **Cloud Fallback**: GPT-4o, Claude 3.5, Gemini (opt-in)
- **Function Calling**: 100+ built-in tools, custom tools
- **Planning**: Goal decomposition, task DAGs, adaptive replanning
- **Memory**: Working + Episodic + Semantic + Procedural

### 🏠 **Home Automation Native**
- **Home Assistant**: First-class integration (not add-on)
- **Matter/Thread**: Direct controller support
- **Natural Language**: "Turn off lights when I leave"
- **Predictive**: Learns patterns → suggests automations

### 💻 **Computer Control**
- **Screen Understanding**: OCR + Vision LLM
- **GUI Automation**: Click, type, scroll, window management
- **Dev Assistant**: Code gen, review, debug, test, docs, git
- **System Admin**: Process mgmt, logs, resources, security

### 🌐 **Web & Communications**
- **Browser Agent**: Playwright + Vision for any website
- **Email Hub**: Multi-account, smart triage, drafting, summaries
- **Calendar**: Smart scheduling, meeting prep, conflict resolution
- **Messaging**: Signal, Slack, Discord, SMS unified inbox

### 📚 **Knowledge Management**
- **Universal Ingestion**: PDF, Office, Code, Web, Audio, Video
- **Advanced RAG**: Hybrid search, re-ranking, citations, Graph RAG
- **Personal Wiki**: Auto-organized, linked, exportable
- **Spaced Repetition**: Anki-style review of important info

### 🔒 **Privacy & Security First**
- **Local-First**: Zero cloud by default
- **Encryption**: AES-256 at rest, TLS 1.3 in transit, TPM keys
- **Sandbox**: WASM/gVisor for skills, capability-based permissions
- **Zero Trust**: Verify everything, network segmentation
- **Data Ownership**: Export anytime, delete forever, portability

---

## 🏗️ Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                         ALPHA SYSTEM                             │
├─────────────────────────────────────────────────────────────────┤
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐           │
│  │  VOICE   │ │  TEXT    │ │  VISION  │ │ SENSORS  │           │
│  └────┬─────┘ └────┬─────┘ └────┬─────┘ └────┬─────┘           │
│       └─────────────┼─────────────┼─────────────┘               │
│                     ▼                                           │
│          ┌─────────────────────┐                                │
│          │  MULTIMODAL FUSION  │                                │
│          └──────────┬──────────┘                                │
│                     ▼                                           │
│          ┌─────────────────────┐                                │
│          │   CORE ORCHESTRATOR  │                                │
│          │  • Intent Router     │                                │
│          │  • Context Manager   │                                │
│          │  • Memory Manager    │                                │
│          │  • Planning Engine   │                                │
│          │  • Tool Executor     │                                │
│          └──────────┬──────────┘                                │
│                     ▼                                           │
│          ┌─────────────────────┐                                │
│          │   MESSAGE BUS (NATS) │                                │
│          └──────────┬──────────┘                                │
│                     ▼                                           │
│          ┌─────────────────────┐                                │
│          │    SKILL ECOSYSTEM   │                                │
│          │  Home Auto • Comms  │                                │
│          │  Web/Browser • OS   │                                │
│          │  Custom Skills...   │                                │
│          └─────────────────────┘                                │
└─────────────────────────────────────────────────────────────────┘
```

---

## 🚀 Quick Start

### Option 1: Direct Local Run (No Docker Required)
You can run ALPHA directly with Python on your machine:
```powershell
# 1. Start ALPHA (starts FastAPI backend and opens Neural HUD in browser)
.\start_alpha_local.ps1

# Or with auto-reload for development:
.\start_alpha_local.ps1 -Reload
```
Access points:
- **Neural HUD Dashboard**: `http://localhost:8000`
- **Interactive API Docs**: `http://localhost:8000/docs`
- **WebSocket Endpoint**: `ws://localhost:8000/ws`

---

### Option 2: Hands-Free Standalone Voice Assistant (100% Free & Local)
Run ALPHA in pure hands-free voice mode directly from your microphone and speakers:
```powershell
.\start_alpha_voice.ps1
```
*Listens through your PC mic, transcribes with local Faster-Whisper, reasons with the AI brain, and speaks out loud with local Piper neural TTS.*

---

### Option 3: Full-Stack Docker Deployment
Starts the complete multi-container ecosystem (NATS, ChromaDB, Redis, Mosquitto, Ollama, Prometheus, Grafana, Backend, Nginx):

```powershell
# Windows PowerShell:
.\start_alpha.ps1 -Detach

# Linux / macOS:
./start_alpha.sh -d
```

Access points in Docker mode:
- **HUD Dashboard**: `http://localhost:3000`
- **Backend API**: `http://localhost:8000/docs`
- **Grafana Monitoring**: `http://localhost:3001` (admin / `alpha123`)
- **Prometheus**: `http://localhost:9090`
- **Ollama**: `http://localhost:11434`

---

## 📁 Project Structure

```
ALPHA/
├── apps/
│   ├── api/           # tRPC API server (TypeScript)
│   ├── dashboard/     # React web dashboard (PWA)
│   ├── mobile/        # React Native mobile app
│   ├── desktop/       # Tauri desktop app
│   └── cli/           # CLI tool
├── packages/
│   ├── core/          # Shared types, utilities
│   ├── audio/         # Audio pipeline
│   ├── stt/           # Speech-to-text
│   ├── tts/           # Text-to-speech
│   ├── wake-word/     # Wake word detection
│   ├── llm/           # LLM router & providers
│   ├── memory/        # Memory management
│   ├── skills/        # Skill framework
│   ├── automations/   # Automation engine
│   ├── rag/           # RAG pipeline
│   ├── computer/      # OS automation
│   ├── browser/       # Browser automation
│   ├── comms/         # Email, calendar, messaging
│   ├── security/      # Auth, crypto, sandbox
│   └── observability/ # Logging, metrics, tracing
├── services/          # Docker services (NATS, Chroma, etc.)
├── infrastructure/    # Docker, K8s, Nix, scripts
├── docs/              # Architecture, API, guides
├── research/          # Competitive analysis
└── tests/             # Unit, integration, e2e, benchmarks
```

---

## 🛠️ Development

### Prerequisites
- Node.js 22+ (LTS)
- Python 3.12+
- pnpm 9+
- Docker + Compose
- Rust (for Tauri desktop)

### Setup
```bash
# Install dependencies
pnpm install

# Start dev services
docker compose -f docker-compose.dev.yaml up -d

# Run all apps in dev mode
pnpm dev

# Or individually:
pnpm --filter=api dev
pnpm --filter=dashboard dev
pnpm --filter=cli dev
```

### Testing
Run the automated test suite across config, routes, WebSockets, and LLM services:
```bash
pytest tests/
```

### Building Skills
```bash
# Scaffold new skill
pnpm alpha create skill my-skill

# Develop with hot reload
cd skills/my-skill
pnpm dev

# Package for marketplace
pnpm alpha package skill my-skill
```

---

## 📚 Documentation

| Document | Description |
|----------|-------------|
| [Architecture](docs/ARCHITECTURE.md) | System architecture, data flows, tech stack |
| [Features](docs/FEATURES.md) | Comprehensive feature specification |
| [API Reference](docs/API.md) | tRPC routes, WebSocket events |
| [Skill Development](docs/SKILLS.md) | Creating, testing, publishing skills |
| [Deployment](docs/DEPLOYMENT.md) | Docker, K8s, Pi, Nix, cloud |
| [Configuration](docs/CONFIG.md) | All config options, schema |
| [Security](docs/SECURITY.md) | Threat model, encryption, sandbox |

---

## 🗺️ Roadmap

### MVP (3 Months) ✅ *Planning Complete*
- [x] Architecture & feature specification
- [ ] Audio pipeline (VAD, Wake Word, STT, TTS)
- [ ] Core orchestrator + message bus
- [ ] LLM integration + function calling
- [ ] Memory system (ChromaDB)
- [ ] Core skills (10+)
- [ ] Home Assistant integration
- [ ] Web dashboard (React + tRPC)
- [ ] Docker Compose deployment
- [ ] Config system + UI

### v1.1 (2 Months)
- [ ] RAG pipeline (documents → knowledge)
- [ ] Email/Calendar skills
- [ ] Computer automation basics
- [ ] PWA mobile app + push
- [ ] Speaker recognition
- [ ] Local skill marketplace
- [ ] Natural language automations
- [ ] Backup/restore

### v1.2 (3 Months)
- [ ] Vision/Screen understanding
- [ ] Advanced agent (planning)
- [ ] Cross-device sync (P2P)
- [ ] Native mobile apps
- [ ] Matter/Thread controller
- [ ] Proactive suggestions
- [ ] Emotion in TTS
- [ ] Multi-user/Voice ID

### v2.0+ (Future)
- [ ] AR/VR interfaces
- [ ] Digital twin
- [ ] Federated learning
- [ ] Plugin monetization
- [ ] Enterprise features

---

## 🤝 Contributing

We welcome contributions! See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines.

### Ways to Contribute
- 🐛 **Bug Reports** - Found an issue? Let us know!
- 💡 **Feature Requests** - What should ALPHA do next?
- 🔧 **Code** - Core, skills, integrations, UI
- 📖 **Documentation** - Guides, API docs, tutorials
- 🎨 **Design** - UI/UX, icons, animations
- 🧪 **Testing** - Unit, integration, e2e, benchmarks
- 🌍 **Translations** - Make ALPHA speak your language

### Skill Development
Build skills for ALPHA and publish to the marketplace:
- **Revenue Share**: 70/30 (developer/platform)
- **Security Review**: All skills scanned before publish
- **Analytics**: Usage stats, crash reports, feedback

---

## 📊 Research Background

ALPHA is built on extensive research of 15+ major open-source projects and 15+ YouTube channels:

| Project | Stars | Key Insight |
|---------|-------|-------------|
| [Mycroft](https://github.com/MycroftAI/mycroft-core) | 6k+ | Plugin architecture, privacy-first |
| [Rhasspy](https://github.com/rhasspy/rhasspy) | 3k+ | Offline pipeline, Hermes protocol |
| [Leon](https://github.com/LeonAI/leon) | 12k+ | Web-based, modular skills |
| [Home Assistant](https://github.com/home-assistant/core) | 65k+ | Integration ecosystem, automations |
| [LangChain](https://github.com/langchain-ai/langchain) | 90k+ | Agent patterns, tool use, memory |
| [AutoGPT](https://github.com/Significant-Gravitas/AutoGPT) | 160k+ | Autonomous goal-seeking |
| [Whisper](https://github.com/openai/whisper) | 60k+ | SOTA local STT |
| [Piper](https://github.com/rhasspy/piper) | 3k+ | Fast local TTS |

**Full Research**: [GitHub Projects](research/jarvis-github-projects.md) | [YouTube Resources](research/jarvis-youtube-resources.md) | [Comparative Analysis](research/jarvis-comparative-analysis.md)

---

## 📄 License

MIT License - see [LICENSE](LICENSE) for details.

---

## 🙏 Acknowledgments

Built on the shoulders of giants:
- **OpenAI** - Whisper, GPT APIs
- **Meta** - Llama models
- **NVIDIA** - Nemotron models
- **Rhasspy Team** - Piper TTS
- **Picovoice** - Porcupine wake word
- **Ollama Team** - Local LLM serving
- **Home Assistant** - Integration patterns
- **LangChain** - Agent frameworks
- **All open-source contributors** - You make this possible

---

## 📞 Community & Support

- **Discord**: [discord.gg/alpha](https://discord.gg/alpha)
- **GitHub Discussions**: [github.com/alpha/alpha/discussions](https://github.com/alpha/alpha/discussions)
- **Twitter**: [@AlphaAI](https://twitter.com/AlphaAI)
- **Email**: hello@alpha.dev

---

<div align="center">

**Made with ❤️ for the dreamers, builders, and privacy advocates**

*ALPHA - Your Personal JARVIS*

</div>