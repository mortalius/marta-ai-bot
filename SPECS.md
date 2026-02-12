# Personal AI Telegram Bot - Technical Specifications

**Version:** 1.0.0
**Date:** 2026-02-09
**Status:** Implemented

---

## 1. Project Overview

### 1.1 Purpose
A personal Telegram bot that serves as an intelligent AI assistant powered by Claude, featuring long-term memory and automatic insight generation to provide increasingly personalized assistance over time.

### 1.2 Key Objectives
- Store and recall conversation context across sessions
- Automatically analyze conversations to extract user insights
- Provide personalized AI responses based on learned preferences and patterns
- Maintain privacy with local-only data storage

### 1.3 Core Capabilities
1. **Long-term Memory**: Persistent conversation history stored in SQLite
2. **Automatic Insight Generation**: Periodic analysis (every N messages) to build user profile
3. **Personalized Conversations**: Context-aware responses using Claude API
4. **Insight Evolution**: Versioned insights that update as understanding improves

---

## 2. Technical Stack

### 2.1 Runtime Environment
- **Language**: Python 3.11+
- **Architecture**: Async/await (asyncio)
- **Package Manager**: pip

### 2.2 Core Dependencies
```
python-telegram-bot==21.0      # Telegram Bot API (async)
anthropic==0.40.0              # Claude API client
sqlalchemy==2.0.36             # ORM for database
aiosqlite==0.20.0              # Async SQLite driver
python-dotenv==1.0.1           # Environment configuration
pydantic==2.10.4               # Data validation
pydantic-settings==2.7.0       # Settings management
structlog==24.4.0              # Structured logging
tavily-python==0.5.0           # Web search tool (optional, requires TAVILY_API_KEY)
trafilatura>=2.0.0             # Web page content extraction tool
Flask>=3.0.0                   # Admin dashboard web framework
```

### 2.3 Development Tools
```
pytest==8.3.4                  # Testing framework
pytest-asyncio==0.24.0         # Async test support
pytest-cov==6.0.0              # Coverage reporting
black==24.10.0                 # Code formatting
ruff==0.8.4                    # Linting
mypy==1.13.0                   # Type checking
```

---

## 3. System Architecture

### 3.1 Architectural Pattern
**Layered Architecture** with clear separation of concerns:

```
┌─────────────────────────────────────┐
│     Interface Layer (Telegram)      │
│  handlers.py, commands.py, middleware│
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│      Service Layer (Orchestration)  │
│  conversation_service, insight_service│
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│    Business Logic Layer (AI)        │
│  claude_client, context_manager,     │
│  insight_generator, memory_service   │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│     Data Access Layer (Repositories)│
│  UserRepo, ConversationRepo, etc.   │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│      Persistence Layer (SQLite)     │
│         Database Models             │
└─────────────────────────────────────┘
```

### 3.2 Component Descriptions

#### Interface Layer (`src/bot/`)
- **handlers.py**: Message handler for user text messages (with message buffering)
- **commands.py**: Command handlers (/start, /insights, /stats, etc.)
- **middleware.py**: Error handling, logging, rate limiting
- **message_buffer.py**: Per-user debounce buffer that merges rapid-fire messages (including forwarded) before processing

#### Service Layer (`src/services/`)
- **conversation_service.py**: Main orchestration for message processing
- **insight_service.py**: Manages insight generation lifecycle
- **memory_service.py**: Retrieves and formats conversation context

#### Business Logic Layer (`src/ai/`)
- **claude_client.py**: Claude API wrapper with retry logic and tool use execution loop
- **context_manager.py**: Builds conversation context with history and datetime injection
- **insight_generator.py**: Extracts insights from conversations
- **prompts.py**: AI prompt templates (includes tool usage guidance)

#### Tool Layer (`src/tools/`)
- **base.py**: `BaseTool` ABC, `ToolResult` dataclass, `ToolRegistry` class
- **weather.py**: Weather tool using Open-Meteo API (free, no API key)
- **web_search.py**: Web search tool using Tavily API (requires `TAVILY_API_KEY`)
- **web_fetch.py**: Web page content extraction using httpx + trafilatura
- **insights.py**: `UpdateInsightsTool` (re-analyse profile, async) and `ForgetInsightTool` (remove specific fact via Haiku semantic matching, async). Both tools return immediately and send Telegram notifications when background work completes.

#### Data Access Layer (`src/database/`)
- **repository.py**: CRUD operations for all entities
- **models.py**: SQLAlchemy ORM models

#### Utilities (`src/utils/`)
- **config.py**: Configuration management
- **logger.py**: Structured logging setup

---

## 4. Database Schema

### 4.1 Entity-Relationship Diagram

```
┌──────────────┐         ┌──────────────────┐
│    users     │◄────────│  conversations   │
└──────────────┘ 1     * └──────────────────┘
       │ 1
       │
       │ *
┌──────▼────────┐         ┌────────────────────────┐
│   insights    │         │ insight_generation_log │
└───────────────┘         └────────────────────────┘
```

### 4.2 Table Specifications

#### `users`
Stores user metadata and settings.

| Column                        | Type         | Constraints              | Description                          |
|-------------------------------|--------------|--------------------------|--------------------------------------|
| user_id                       | BIGINT       | PRIMARY KEY              | Telegram user ID                     |
| username                      | VARCHAR(255) | NULLABLE                 | Telegram @username                   |
| first_name                    | VARCHAR(255) | NULLABLE                 | Telegram display name (auto-synced)  |
| last_name                     | VARCHAR(255) | NULLABLE                 | Telegram last name (auto-synced)     |
| total_messages                | INTEGER      | DEFAULT 0                | Total message count                  |
| last_message_timestamp        | DATETIME     | NULLABLE                 | Last interaction time                |
| insight_generation_frequency  | INTEGER      | NULLABLE, DEFAULT NULL   | Per-user override (NULL = use global default) |
| messages_since_last_insight   | INTEGER      | DEFAULT 0                | Counter for insight trigger          |
| is_approved                   | BOOLEAN      | DEFAULT FALSE            | Whether user is approved for bot access |
| is_blocked                    | BOOLEAN      | DEFAULT FALSE            | Whether user is blocked (overrides approval) |
| is_active                     | BOOLEAN      | DEFAULT TRUE             | User active status                   |
| created_at                    | DATETIME     | DEFAULT CURRENT_TIMESTAMP| Account creation time                |
| updated_at                    | DATETIME     | AUTO UPDATE              | Last update time                     |

**Indexes:**
- PRIMARY: `user_id`

---

#### `conversations`
Stores all user and assistant messages.

| Column          | Type         | Constraints              | Description                          |
|-----------------|--------------|--------------------------|--------------------------------------|
| id              | INTEGER      | PRIMARY KEY AUTOINCREMENT| Unique message ID                    |
| user_id         | BIGINT       | FOREIGN KEY → users      | Reference to user                    |
| username        | VARCHAR(255) | NULLABLE                 | Cached username                      |
| message_role    | VARCHAR(20)  | NOT NULL                 | 'user' or 'assistant'                |
| message_content | TEXT         | NOT NULL                 | Message text                         |
| timestamp       | DATETIME     | DEFAULT CURRENT_TIMESTAMP| Message time                         |
| tokens_used     | INTEGER      | DEFAULT 0                | Tokens consumed (if assistant)       |

**Indexes:**
- PRIMARY: `id`
- COMPOSITE: `(user_id, timestamp)` for efficient history queries

**Constraints:**
- `message_role` CHECK: IN ('user', 'assistant')

---

#### `insights`
Stores extracted user insights with versioning.

| Column              | Type         | Constraints              | Description                          |
|---------------------|--------------|--------------------------|--------------------------------------|
| id                  | INTEGER      | PRIMARY KEY AUTOINCREMENT| Unique insight ID                    |
| user_id             | BIGINT       | FOREIGN KEY → users      | Reference to user                    |
| category            | VARCHAR(50)  | NOT NULL                 | Insight category                     |
| insight_key         | VARCHAR(255) | NOT NULL                 | Unique key within category           |
| insight_value       | TEXT         | NOT NULL                 | Insight description/value            |
| confidence_score    | FLOAT        | DEFAULT 0.5              | Confidence level (0.0-1.0)           |
| evidence_messages   | JSON         | DEFAULT '[]'             | Message IDs supporting this insight  |
| first_observed      | DATETIME     | DEFAULT CURRENT_TIMESTAMP| First detection time                 |
| last_updated        | DATETIME     | DEFAULT CURRENT_TIMESTAMP| Last modification time               |
| version             | INTEGER      | DEFAULT 1                | Insight version number               |
| is_active           | BOOLEAN      | DEFAULT TRUE             | Active/deprecated status             |

**Indexes:**
- PRIMARY: `id`
- COMPOSITE: `(user_id, category, is_active)` for active insights retrieval
- COMPOSITE: `(user_id, category, insight_key, is_active)` for uniqueness

**Constraints:**
- UNIQUE: `(user_id, category, insight_key)` WHERE `is_active = TRUE`
- `confidence_score` CHECK: BETWEEN 0.0 AND 1.0
- `category` CHECK: IN ('preferences', 'goals', 'communication_patterns', 'personal_context', 'recurring_topics', 'learning_style', 'pain_points')

---

#### `insight_generation_log`
Tracks insight generation performance metrics.

| Column                    | Type         | Constraints              | Description                          |
|---------------------------|--------------|--------------------------|--------------------------------------|
| id                        | INTEGER      | PRIMARY KEY AUTOINCREMENT| Unique log entry ID                  |
| user_id                   | BIGINT       | FOREIGN KEY → users      | Reference to user                    |
| messages_analyzed         | INTEGER      | NOT NULL                 | Number of messages processed         |
| insights_created          | INTEGER      | DEFAULT 0                | New insights count                   |
| insights_updated          | INTEGER      | DEFAULT 0                | Updated insights count               |
| insights_deprecated       | INTEGER      | DEFAULT 0                | Deprecated insights count            |
| generation_timestamp      | DATETIME     | DEFAULT CURRENT_TIMESTAMP| Generation time                      |
| processing_time_seconds   | FLOAT        | NOT NULL                 | Processing duration                  |
| tokens_used               | INTEGER      | DEFAULT 0                | API tokens consumed                  |

**Indexes:**
- PRIMARY: `id`
- `(user_id, generation_timestamp)` for user history queries

---

## 5. API Specifications

### 5.1 External APIs

#### Claude API (Anthropic)
**Base URL**: `https://api.anthropic.com/v1/`
**Authentication**: API Key (Header: `x-api-key`)

**Endpoint Used**: `POST /messages`

**Request Format**:
```json
{
  "model": "claude-sonnet-4-5-20250929",
  "max_tokens": 4096,
  "temperature": 0.7,
  "system": "System prompt with user insights...",
  "messages": [
    {"role": "user", "content": "User message"},
    {"role": "assistant", "content": "Assistant response"}
  ]
}
```

**Response Format**:
```json
{
  "id": "msg_...",
  "type": "message",
  "role": "assistant",
  "content": [{"type": "text", "text": "Response text"}],
  "model": "claude-sonnet-4-5-20250929",
  "usage": {
    "input_tokens": 150,
    "output_tokens": 200
  }
}
```

**Tool Use Support**:
The bot uses Claude's tool use feature via `send_message_with_tools()`. When tools are registered, the API request includes a `tools` array and the client implements an execution loop:

1. Send message with tool definitions
2. If `stop_reason == "tool_use"`: execute each tool, append results, re-call API
3. Repeat up to `MAX_TOOL_ITERATIONS` (10) times
4. Return final text response with accumulated token usage

**Available Tools**:
| Tool Name | External API | API Key Required | Description |
|-----------|-------------|------------------|-------------|
| `get_weather` | Open-Meteo (geocoding + forecast) | No | Current weather for any location |
| `web_search` | Tavily | Yes (`TAVILY_API_KEY`) | Web search with AI-generated summary |
| `web_fetch` | Direct HTTP + trafilatura | No | Extract readable content from URLs (truncated to configurable limit) |
| `update_insights` | Internal (`InsightService`) | No | Re-analyse conversation and refresh user profile |
| `forget_insight` | Internal (`InsightService` + Haiku LLM) | No | Remove a specific fact using semantic matching via Haiku (LLM-as-a-judge) |

**DateTime Awareness**:
Current UTC datetime is injected into every system prompt via `ContextManager.build_system_context()`.

**Error Handling**:
- 3 automatic retries via Anthropic SDK (exponential backoff)
- httpx timeouts: connect=10s, read=120s, write=10s
- Comprehensive logging of all API calls
- Tool failures return error `ToolResult` (do not crash the loop)

---

#### Telegram Bot API
**Base URL**: `https://api.telegram.org/bot{token}/`
**Library**: `python-telegram-bot v21.0` (async)

**Methods Used**:
- `sendMessage`: Send text responses
- `sendChatAction`: Show typing indicator
- `getUpdates`: Polling for new messages
- `setMyCommands`: Register bot commands

---

### 5.2 Internal API Specifications

#### ConversationService

##### `process_message(user_id, message, username, user_context, notification_callback) -> Dict`
Main entry point for handling user messages.

**Parameters**:
- `user_id`: Telegram user ID (int)
- `message`: User message text (str)
- `username`: Telegram username (optional str)
- `user_context`: Additional user info dict (optional)
- `notification_callback`: Async callback for tool notifications (optional)

**Returns**: Dictionary with `response`, `tokens_used`, `insights_generated`, `context_used`

**Process Flow**:
1. Ensure user exists in database
2. Retrieve conversation history (last 30 messages)
3. Retrieve active insights
4. Build context with ContextManager (includes current UTC datetime)
5. Call Claude API with tools if registered (`send_message_with_tools`), otherwise `send_message`
6. Tool execution loop runs if Claude requests tool use (weather, search, fetch)
7. Store user message and AI response
8. Update user activity metrics
9. Check if insight generation needed
10. Trigger async insight generation if threshold reached

**Exceptions**:
- `ValueError`: Invalid input
- `RuntimeError`: Service initialization error
- `Exception`: General errors (logged and re-raised)

---

#### InsightService

##### `generate_and_store_insights(user_id: int) -> Dict[str, Any]`
Generate and persist new insights for a user.

**Parameters**:
- `user_id`: Telegram user ID

**Returns**:
```python
{
    "insights_created": 3,
    "insights_updated": 2,
    "insights_deprecated": 1,
    "processing_time": 2.5,
    "tokens_used": 450
}
```

**Process Flow**:
1. Retrieve messages since last generation
2. Retrieve existing active insights
3. Generate new insights via InsightGenerator
4. Compare with existing insights
5. Create new insights
6. Update modified insights (increment version)
7. Mark missing insights as deprecated
8. Log generation metrics
9. Reset user message counter

---

##### `get_active_insights(user_id: int, min_confidence: float = 0.5) -> List[Dict]`
Retrieve active insights for a user.

**Parameters**:
- `user_id`: Telegram user ID
- `min_confidence`: Minimum confidence threshold (default 0.5)

**Returns**: List of insight dictionaries

---

#### MemoryService

##### `get_conversation_context(user_id: int, max_messages: int = 30) -> Dict[str, Any]`
Build comprehensive memory context for a conversation.

**Parameters**:
- `user_id`: Telegram user ID
- `max_messages`: Maximum history messages (default 30)

**Returns**:
```python
{
    "user_id": 123456789,
    "username": "john_doe",
    "conversation_history": [
        {"role": "user", "content": "..."},
        {"role": "assistant", "content": "..."}
    ],
    "active_insights": {
        "preferences": [...],
        "goals": [...],
        ...
    },
    "total_messages": 150,
    "messages_since_insight": 5
}
```

---

## 6. Feature Specifications

### 6.1 Conversation Management

#### F-001: Message Processing
**Description**: Handle user text messages and generate AI responses.

**User Flow**:
1. User sends text message to bot
2. Bot shows "typing..." indicator
3. System retrieves context (history + insights)
4. Claude API generates personalized response
5. Bot sends response to user
6. Message counter incremented

**Performance Requirements**:
- Response time: < 5 seconds (95th percentile)
- Typing indicator: Shown immediately
- Max context: 30 messages (~15 exchanges)

**Error Handling**:
- API failures: Retry with backoff
- Timeout: Send error message to user
- Invalid input: Log and send generic error

---

### 6.2 Insight Generation

#### F-002: Automatic Insight Extraction
**Description**: Periodically analyze conversations to extract user insights.

**Trigger Mechanism**:
- **Default**: Every 10 messages
- **Configurable**: 5-50 messages via `/set_frequency`
- **Asynchronous**: Non-blocking background task

**Insight Categories** (7 total):
1. **preferences**: User likes, dislikes, preferences
2. **goals**: Short-term and long-term objectives
3. **communication_patterns**: Writing style, formality, emoji usage
4. **personal_context**: Life situation, background, relationships
5. **recurring_topics**: Frequently discussed subjects
6. **learning_style**: How user prefers to learn/receive information
7. **pain_points**: Challenges, frustrations, blockers

**Insight Structure**:
```python
{
    "category": "preferences",
    "insight_key": "programming_languages",
    "insight_value": "Prefers Python over JavaScript for backend work",
    "confidence_score": 0.85,
    "evidence_messages": [123, 125, 130]
}
```

**Confidence Scoring**:
- 0.0-0.3: Low confidence (requires more evidence)
- 0.4-0.6: Medium confidence
- 0.7-0.9: High confidence
- 1.0: Explicitly stated fact

**Versioning Logic**:
- New insight: Create with version=1
- Updated insight: Increment version, update last_updated
- Unchanged insight: No action
- Missing insight: Mark as deprecated (is_active=False)

**Performance Requirements**:
- Processing time: < 10 seconds per generation
- Non-blocking: User can continue conversations
- Notification: User notified when insights updated

---

### 6.3 Bot Commands

#### F-003: /start Command
**Description**: Welcome message and bot introduction.

**Response**:
```
👋 Welcome to your Personal AI Assistant!

I'm powered by Claude and I remember our conversations.
The more we talk, the better I understand your preferences and needs.

Available commands:
/help - Show detailed help
/insights - View what I've learned about you
/stats - See conversation statistics
/set_frequency - Adjust insight generation frequency

Just send me a message to start chatting!
```

---

#### F-004: /insights Command
**Description**: Display current active insights grouped by category.

**Response Format**:
```
🧠 Your Insights (15 total)

📌 Preferences (4)
• Programming Languages: Prefers Python [Confidence: 85%]
• Work Hours: Prefers morning coding sessions [Confidence: 70%]
...

🎯 Goals (3)
• Career: Wants to become a senior developer [Confidence: 90%]
...

💬 Communication Patterns (2)
• Tone: Direct and concise communication [Confidence: 75%]
...

[Additional categories...]
```

**Filtering**:
- Show only insights with confidence ≥ 50%
- Group by category
- Sort by confidence (descending)
- Limit to top 20 insights for readability

---

#### F-005: /stats Command
**Description**: Show conversation statistics and progress.

**Response Format**:
```
📊 Conversation Statistics

💬 Total Messages: 154
🤖 Assistant Responses: 77
📅 Member Since: 2026-01-15

🧠 Insights
• Total Active Insights: 15
• High Confidence (>70%): 8
• Last Generated: 2 hours ago
• Next Generation: ~5 messages away

⚙️ Settings
• Insight Frequency: Every 10 messages
• Context Window: 30 messages

🔄 Recent Generation Logs
• 2026-02-09 14:30 - 3 created, 2 updated (2.3s)
• 2026-02-08 10:15 - 2 created, 1 updated (1.8s)
...
```

---

#### F-006: /set_frequency Command
**Description**: Adjust insight generation frequency.

**Usage**: `/set_frequency <number>`

**Validation**:
- Range: 5-50 messages
- Type: Integer only

**Response (Success)**:
```
✅ Insight generation frequency updated!

New setting: Every 15 messages
Current progress: 3/15 messages

I'll analyze our conversations and update insights after 12 more messages.
```

**Response (Error)**:
```
❌ Invalid frequency!

Please use: /set_frequency <number>
Valid range: 5-50 messages

Example: /set_frequency 15
```

---

#### F-007: /help Command
**Description**: Comprehensive usage guide.

**Response**:
```
📚 Help & Usage Guide

🔹 How I Work
I'm an AI assistant with memory. I store our conversations
and periodically analyze them to learn about your preferences,
goals, and communication style. This helps me provide more
personalized assistance over time.

🔹 Privacy
All data is stored locally on your device. Nothing is shared
with third parties except Claude API for AI processing.

🔹 Commands
/start - Welcome message and introduction
/insights - View insights I've learned about you
/stats - See conversation statistics
/set_frequency - Change how often insights are generated
/help - Show this help message

🔹 Insight Categories
I track insights in 7 categories:
• Preferences - Your likes and dislikes
• Goals - Your objectives and aspirations
• Communication Patterns - Your interaction style
• Personal Context - Your background and situation
• Recurring Topics - Frequently discussed subjects
• Learning Style - How you prefer to learn
• Pain Points - Challenges you face

🔹 Tips
• Talk naturally - the more we chat, the better I understand you
• Check /insights periodically to see what I've learned
• Use /stats to track our conversation progress
• Adjust /set_frequency if insights update too often/rarely

Questions? Just ask me anything!
```

---

### 6.4 Message Buffering

#### F-011: Per-User Message Buffer
**Description**: Merge rapid-fire messages from the same user before processing.

**Problem Solved**: Telegram sends forwarded messages with captions as two separate updates, and users often type in quick fragments. Without buffering, each fragment triggers a separate Claude API call.

**Mechanism**:
- Configurable debounce delay (`MESSAGE_BUFFER_DELAY_MS`, default 500ms)
- Each new message resets the timer for that user
- After the delay expires with no new messages, all buffered messages are merged and processed as one
- Forwarded messages include a `[Forwarded from ...]` prefix in the merged text
- Typing indicator is shown immediately on first message
- Per-user locks prevent race conditions

**Configuration**:
- `MESSAGE_BUFFER_DELAY_MS=500` — delay in milliseconds (0 disables buffering)

---

### 6.5 Error Handling & Middleware

#### F-008: Global Error Handler
**Coverage**: All command and message handlers

**Error Types**:
| Exception Type           | User Message                              | Logging Level |
|--------------------------|-------------------------------------------|---------------|
| RateLimitError           | "Too many requests. Please try again."    | WARNING       |
| APIError                 | "Service temporarily unavailable."        | ERROR         |
| DatabaseError            | "Database error. Please try again."       | ERROR         |
| ValidationError          | "Invalid input. Please check format."     | INFO          |
| Generic Exception        | "Something went wrong. Please try again." | ERROR         |

**Behavior**:
- User-friendly error messages (no technical details)
- Full exception logged with traceback
- No bot crash (graceful degradation)

---

#### F-009: Rate Limiting
**Configuration**:
- Limit: 30 requests per minute per user
- Window: Rolling 60 seconds
- Action: Return error message

**Response**:
```
⏳ Rate limit exceeded!

You're sending messages too quickly. Please wait a moment and try again.

Limit: 30 messages per minute
```

---

#### F-010: Logging Middleware
**Logged Information**:
- Timestamp
- User ID and username
- Command/message type
- Processing time
- Success/failure status

**Format** (structured JSON):
```json
{
  "timestamp": "2026-02-09T14:30:00Z",
  "user_id": 123456789,
  "username": "john_doe",
  "action": "message",
  "processing_time_ms": 1250,
  "success": true
}
```

---

## 7. Configuration Specifications

### 7.1 Environment Variables
Required configuration in `.env` file:

```bash
# Telegram Configuration
TELEGRAM_BOT_TOKEN=<your_telegram_bot_token>
ALLOWED_USER_IDS=  # Comma-separated Telegram user IDs (empty = allow all)

# Anthropic Configuration
ANTHROPIC_API_KEY=<your_anthropic_api_key>
ANTHROPIC_MODEL=claude-sonnet-4-5-20250929
ANTHROPIC_MAX_TOKENS=4096
ANTHROPIC_TEMPERATURE=0.7
ANTHROPIC_HAIKU_MODEL=claude-haiku-4-5-20251001  # For semantic matching in forget_insight

# Tool Configuration (optional)
TAVILY_API_KEY=<your_tavily_api_key>  # Enables web search tool
WEB_FETCH_MAX_LENGTH=5000  # Max characters to extract from web pages

# Database Configuration
DATABASE_PATH=./data/bot_database.db

# Logging Configuration
LOG_LEVEL=INFO  # DEBUG, INFO, WARNING, ERROR, CRITICAL
LOG_FILE=./logs/bot.log

# Application Settings
MAX_CONVERSATION_HISTORY=30  # Messages retained in context window
INSIGHT_GENERATION_FREQUENCY=10  # Messages between automatic insight generation
MIN_CONFIDENCE_SCORE=0.5  # Minimum confidence for insight display (0.0-1.0)
MESSAGE_BUFFER_DELAY_MS=500  # Debounce delay for merging rapid messages (0 disables)

# Admin Dashboard (optional)
ADMIN_ENABLED=false  # Enable web admin panel
ADMIN_PORT=8080  # Admin dashboard port
ADMIN_USERNAME=admin  # Admin login username
ADMIN_PASSWORD=<password>  # Admin login password (auto-generated if not set)
```

### 7.2 Configuration Validation
All configuration values are validated at startup:
- Required values must be present (TELEGRAM_BOT_TOKEN, ANTHROPIC_API_KEY)
- Numeric values within valid ranges (max_tokens > 0, temperature 0.0-1.0, etc.)
- Confidence score between 0.0 and 1.0
- Log level must be one of DEBUG, INFO, WARNING, ERROR, CRITICAL

**Startup Failure**: Application exits with clear error message if configuration invalid.

---

## 8. Security Specifications

### 8.1 Data Privacy
- **Local Storage Only**: All data stored in local SQLite (no cloud)
- **API Communication**: Only with Claude API (required for AI)
- **No Third-Party Sharing**: User data never shared with third parties
- **User Control**: Users can view all stored insights via `/insights`
- **Privacy-Safe Logging**: User message content is never written to logs — only metadata (user ID, timestamps, token counts)

### 8.2 API Key Security
- **Environment Variables**: API keys stored in `.env` (gitignored)
- **No Hardcoding**: Keys never committed to version control
- **Access Control**: `.env` file permissions restricted (600 recommended)

### 8.3 Input Validation
- **SQL Injection**: Protected via SQLAlchemy ORM (parameterized queries)
- **Command Injection**: No shell command execution with user input
- **Prompt Injection**: User input sanitized before Claude API calls
- **XSS Prevention**: Telegram handles message sanitization

### 8.4 Rate Limiting
- **Purpose**: Prevent abuse and API quota exhaustion
- **Implementation**: Token bucket algorithm (30 req/min per user)
- **Scope**: Per-user limits (not global)

### 8.5 User Authorization
- **DB-Based Approval**: Users must be approved (`is_approved=TRUE`) to interact with the bot
- **Block Override**: `is_blocked=TRUE` denies access regardless of approval
- **Env Whitelist**: Users in `ALLOWED_USER_IDS` are auto-approved on first interaction
- **Pending Registration**: Unapproved users are registered in DB (visible to admin) but cannot chat
- **Admin Dashboard**: Protected by username/password with rate-limited login (5 attempts per 5 min)
- **Separate Port**: Admin panel runs on its own port, not exposed to Telegram webhook

---

## 9. Performance Specifications

### 9.1 Response Time Requirements
| Operation                  | Target (95th percentile) | Maximum Acceptable |
|----------------------------|--------------------------|-------------------|
| Message response           | < 3 seconds              | 5 seconds         |
| Command execution          | < 1 second               | 2 seconds         |
| Insight generation         | < 10 seconds             | 15 seconds        |
| Database queries           | < 100ms                  | 500ms             |

### 9.2 Scalability
**Single-User Design**: Optimized for personal use (1 bot = 1 user typical)

**Multi-User Support**: Architecture supports multiple users:
- Database schema includes `user_id` in all tables
- Repository methods filter by `user_id`
- No global state (user-specific data isolated)

**Theoretical Limits**:
- Users: Unlimited (SQLite limit: 281 TB database size)
- Messages per user: Millions (conversation table auto-cleans old messages)
- Concurrent users: Limited by single-threaded Python + async I/O

### 9.3 Resource Usage
**Memory**:
- Base: ~50 MB
- Per active conversation: +5-10 MB
- Total: < 200 MB for typical usage

**Storage**:
- Messages: ~500 bytes per message
- Insights: ~1 KB per insight
- Logs: ~100 KB per day (rotated weekly)
- Total: < 100 MB per year (single active user)

**CPU**:
- Idle: < 1% CPU
- Active conversation: 10-20% CPU (during Claude API call)
- Insight generation: 20-30% CPU (short burst)

---

## 10. Deployment Specifications

### 10.1 System Requirements
**Minimum**:
- OS: Linux, macOS, or Windows (with WSL recommended)
- Python: 3.11+
- RAM: 512 MB
- Storage: 500 MB
- Network: Stable internet connection

**Recommended**:
- OS: Ubuntu 22.04 LTS or newer
- Python: 3.12
- RAM: 1 GB
- Storage: 2 GB
- Network: 10 Mbps+

### 10.2 Installation Steps
```bash
# 1. Clone repository
git clone <repository_url>
cd telegram-ai-bot

# 2. Create virtual environment
python3.11 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure environment
cp .env.example .env
# Edit .env with your API keys

# 5. Initialize database (automatic on first run)
# Database will be created at data/bot.db

# 6. Run bot
python -m src.main
```

### 10.3 Process Management

#### Development
```bash
# Run directly
python -m src.main

# With auto-reload (using nodemon or similar)
nodemon --exec python -m src.main --ext py
```

#### Production (systemd service)
Create `/etc/systemd/system/telegram-ai-bot.service`:
```ini
[Unit]
Description=Personal AI Telegram Bot
After=network.target

[Service]
Type=simple
User=botuser
WorkingDirectory=/opt/telegram-ai-bot
Environment="PATH=/opt/telegram-ai-bot/venv/bin"
ExecStart=/opt/telegram-ai-bot/venv/bin/python -m src.main
Restart=on-failure
RestartSec=10s

[Install]
WantedBy=multi-user.target
```

Enable and start:
```bash
sudo systemctl enable telegram-ai-bot
sudo systemctl start telegram-ai-bot
sudo systemctl status telegram-ai-bot
```

### 10.4 Logging & Monitoring
**Log Locations**:
- Application logs: `logs/bot.log`
- Systemd logs: `journalctl -u telegram-ai-bot`

**Log Rotation** (logrotate configuration):
```
/opt/telegram-ai-bot/logs/*.log {
    daily
    rotate 7
    compress
    delaycompress
    missingok
    notifempty
}
```

**Monitoring**:
- Health check: Bot responds to `/start` command
- Metrics: Check `insight_generation_log` table for performance trends
- Alerts: Monitor systemd service status

---

## 11. Testing Specifications

### 11.1 Test Coverage Requirements
- **Unit Tests**: 80%+ coverage for business logic
- **Integration Tests**: Critical paths covered
- **End-to-End Tests**: Manual testing for user flows

### 11.2 Test Categories

#### Unit Tests (`tests/unit/`)
```python
# Test repositories
test_user_repository.py
test_conversation_repository.py
test_insight_repository.py

# Test services
test_conversation_service.py
test_insight_service.py
test_memory_service.py

# Test AI components
test_claude_client.py
test_context_manager.py
test_insight_generator.py
```

#### Integration Tests (`tests/integration/`)
```python
# Test database integration
test_database_integration.py

# Test service coordination
test_conversation_flow.py
test_insight_generation_flow.py
```

#### Manual Test Scenarios
1. **First-Time User**: `/start` → chat → verify insights generated
2. **Insight Evolution**: Continue chat → verify insights update
3. **Command Testing**: Test all 5 commands with valid/invalid inputs
4. **Error Recovery**: Test network failures, API errors, invalid data
5. **Performance**: Send rapid messages, verify rate limiting

### 11.3 Test Data
**Mock User**:
```python
{
    "user_id": 999999999,
    "username": "test_user",
    "messages": [
        "I love Python programming",
        "I want to learn machine learning",
        ...
    ]
}
```

---

## 12. Maintenance Specifications

### 12.1 Backup Strategy
**Database Backup**:
```bash
# Daily backup
cp data/bot.db backups/bot_$(date +%Y%m%d).db

# Keep 30 days of backups
find backups/ -name "bot_*.db" -mtime +30 -delete
```

**Configuration Backup**:
- `.env` file (encrypted, separate storage)
- `requirements.txt` (version controlled)

### 12.2 Update Procedures
**Dependency Updates**:
```bash
# Check for updates
pip list --outdated

# Update specific package
pip install --upgrade anthropic

# Update all
pip install --upgrade -r requirements.txt

# Test after updates
pytest tests/
```

**Code Updates**:
1. Pull latest code
2. Activate virtual environment
3. Install updated dependencies
4. Run migrations (if database schema changed)
5. Restart service

### 12.3 Database Maintenance
**Cleanup Old Messages** (optional):
```sql
-- Delete messages older than 90 days
DELETE FROM conversations
WHERE timestamp < datetime('now', '-90 days');

-- Vacuum database to reclaim space
VACUUM;
```

**Optimize Indexes**:
```sql
-- Rebuild indexes
REINDEX DATABASE;

-- Analyze tables for query optimization
ANALYZE;
```

---

## 13. Extensibility & Future Enhancements

### 13.1 Planned Features (Post-MVP)
1. **Voice Message Support**: Transcribe voice messages using Whisper API
2. **Conversation Search**: Full-text search across message history
3. **Web Dashboard**: Visualize insights and conversation analytics
4. **Export Functionality**: Export conversations to JSON/PDF
5. **Proactive Insights**: Bot initiates conversations based on past topics
6. **Mood Tracking**: Analyze sentiment trends over time
7. **Decision Patterns**: Track and analyze decision-making patterns

### 13.2 Extension Points
**Custom Insight Categories**:
```python
# Add to src/ai/prompts.py INSIGHT_CATEGORIES
INSIGHT_CATEGORIES = [
    'preferences', 'goals', ...,
    'custom_category'  # New category
]
```

**Additional Commands**:
```python
# Add to src/bot/commands.py
async def custom_command(update, context):
    # Implementation
    pass

# Register in src/main.py
application.add_handler(CommandHandler('custom', custom_command))
```

**Custom Tools**:
```python
# Create src/tools/my_tool.py
class MyTool(BaseTool):
    name = "my_tool"
    description = "Does something useful"
    input_schema = {"type": "object", "properties": {...}, "required": [...]}

    async def execute(self, **kwargs) -> ToolResult:
        # Implementation
        return ToolResult(content="result")

# Register in src/main.py
tool_registry.register(MyTool())
```

**Alternative AI Providers**:
- Create new client in `src/ai/` (e.g., `openai_client.py`)
- Implement same interface as `claude_client.py`
- Update `conversation_service.py` to use new client

---

## 14. Compliance & Legal

### 14.1 Data Privacy Compliance
- **GDPR**: User data stored locally, easy to delete
- **Data Retention**: User controls retention via database access
- **Right to Access**: `/insights` command provides data transparency
- **Right to Deletion**: Delete `data/bot.db` file to remove all data

### 14.2 Third-Party Services
**Anthropic (Claude API)**:
- Privacy Policy: https://www.anthropic.com/privacy
- Data Processing: Conversations sent to Claude for processing
- Data Retention: Per Anthropic's policies (typically not retained)

**Telegram**:
- Privacy Policy: https://telegram.org/privacy
- Data Processing: Messages routed through Telegram servers
- End-to-End Encryption: Not used (bot API is server-based)

### 14.3 Licenses
- **Bot Code**: MIT License (or as specified in LICENSE file)
- **Dependencies**: Various open-source licenses (see requirements.txt)
- **Claude API**: Commercial license (Anthropic terms)

---

## 15. Glossary

| Term                    | Definition                                                                 |
|-------------------------|---------------------------------------------------------------------------|
| **Insight**             | A learned fact or pattern about the user extracted from conversations     |
| **Confidence Score**    | Numerical value (0.0-1.0) representing certainty of an insight           |
| **Context Window**      | Number of recent messages included in conversation context (default: 30) |
| **Insight Frequency**   | Number of messages between automatic insight generation cycles           |
| **Versioning**          | Tracking changes to insights over time with version numbers              |
| **Deprecation**         | Marking an insight as no longer active/relevant                          |
| **Repository**          | Data access layer for database operations                                 |
| **Service**             | Business logic layer orchestrating multiple components                    |
| **Handler**             | Function processing Telegram updates (messages, commands)                 |
| **Middleware**          | Component intercepting requests for logging, error handling, etc.         |

---

## 16. References

### 16.1 External Documentation
- [Claude API Documentation](https://docs.anthropic.com/claude/reference/getting-started-with-the-api)
- [python-telegram-bot Documentation](https://docs.python-telegram-bot.org/)
- [SQLAlchemy Documentation](https://docs.sqlalchemy.org/)
- [Python asyncio Documentation](https://docs.python.org/3/library/asyncio.html)

### 16.2 Internal Documentation
- `README.md`: User-facing setup and usage guide
- `SPECS.md`: This technical specification document (you are here)
- Code docstrings: Inline API documentation

---

## Appendix A: Database Migrations

### Initial Schema Creation
Database is automatically created on first run via `src/database/models.py`:

```python
from src.database.models import create_tables
from src.utils.config import get_config

# Initialize database
config = get_config()
create_tables(config.database_path)
```

### Applied Migrations

**001_add_first_name.sql** — Adds `first_name` column to users.
**002_add_last_name.sql** — Adds `last_name` column to users.
**003_add_approval_blocked.sql** — Adds `is_approved` (BOOLEAN, default FALSE) and `is_blocked` (BOOLEAN, default FALSE) to users for admin dashboard authorization.
**004_fix_insight_frequency_nullable.sh** — Recreates `users` table to make `insight_generation_frequency` nullable (DEFAULT NULL). Includes automatic backup, rollback on failure, and idempotency check.

### Future Migration Strategy
For schema changes, use Alembic:

```bash
# Install Alembic
pip install alembic

# Initialize Alembic
alembic init alembic

# Create migration
alembic revision -m "Add new column to insights table"

# Apply migration
alembic upgrade head
```

---

## Appendix B: Sample Data Flows

### B.1 Message Processing Flow
```
User sends "I love Python" via Telegram
    ↓
Telegram API forwards to bot
    ↓
handlers.py receives message
    ↓
Register user in DB (get_or_create_user)
    ↓
Check authorization (is_user_allowed)
    ↓
message_buffer.add_message() — debounce + merge rapid messages
    ↓
Buffer timer expires → merged text
    ↓
conversation_service.process_message()
    ↓
1. Ensure user exists (get_or_create_user)
    ↓
2. memory_service.build_memory_context()
   - Retrieve last 30 messages
   - Retrieve active insights (filtered by MIN_CONFIDENCE_SCORE)
    ↓
3. context_manager.build_system_context()
   - Prepend current UTC datetime
   - Inject insights into system prompt
    ↓
4. claude_client.send_message_with_tools() (or send_message if no tools)
   - Call Claude API with tool definitions
   - If tool_use: execute tools → feed results → re-call (up to 10x)
   - Get final response + accumulated token count
    ↓
5. Save user message + assistant response to conversations table
    ↓
6. Update user activity (messages_since_last_insight++)
    ↓
7. Check if messages_since_last_insight >= frequency
    ↓
8. If yes: insight_service.generate_and_store_insights() (async)
    ↓
9. Return response to handlers.py
    ↓
10. markdown_to_telegram_html(response) — convert Markdown to Telegram HTML
    ↓
11. split_html_message() — split if > 4096 chars
    ↓
12. Send via reply_text(parse_mode="HTML"), fallback to plain text on BadRequest
```

### B.2 Insight Generation Flow
```
Triggered after N messages
    ↓
insight_service.generate_and_store_insights(user_id)
    ↓
1. Get messages since last generation (last 10-20)
    ↓
2. Get existing active insights
    ↓
3. Build insight extraction prompt
    ↓
4. insight_generator.generate_insights()
   - Call Claude API with specialized prompt
   - Parse JSON response
    ↓
5. For each new insight:
   - Check if key exists in database
   - If new: Create with version=1
   - If exists: Compare values
     - Same: No action
     - Different: Update with version++
    ↓
6. For each existing insight not in new insights:
   - Mark as deprecated (is_active=False)
    ↓
7. Log generation metrics to insight_generation_log
    ↓
8. Reset user.messages_since_last_insight = 0
    ↓
9. Notify user: "I've updated my understanding of you!"
```

---

**End of Specification Document**

**Document Version**: 1.0.0
**Last Updated**: 2026-02-09
**Maintained By**: Development Team
