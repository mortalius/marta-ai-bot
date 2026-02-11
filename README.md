# Telegram AI Bot with Claude Integration

A sophisticated Telegram bot powered by Anthropic's Claude AI, featuring conversation memory, intelligent insights, and personalized user interactions.

## Features

- **Claude AI Integration**: Leverages Anthropic's Claude API for natural, context-aware conversations
- **Tool Use**: Claude can use tools to get real-time weather, search the web, and fetch web page content
- **DateTime Awareness**: Claude always knows the current date and time
- **Conversation Memory**: Maintains conversation history and context across sessions
- **Insight Generation**: Analyzes conversations to provide personalized insights and summaries
- **Admin Dashboard**: Web-based admin panel (Flask + Bootstrap 5) for user management — approve, block, delete users
- **Telegram Formatting**: Claude's Markdown responses are converted to Telegram-compatible HTML (bold, italic, code, links, blockquotes)
- **Privacy-First Logging**: User message content is never written to log files — only metadata (user ID, timestamps, token counts)
- **Persistent Storage**: SQLite database for storing user data, conversations, and insights
- **Structured Logging**: Comprehensive logging system for monitoring and debugging
- **Message Buffering**: Merges rapid-fire messages (including forwarded) with configurable debounce delay
- **Async Architecture**: Built on asynchronous Python for optimal performance

## Project Structure

```
telegram-ai-bot/
├── src/
│   ├── __init__.py
│   ├── main.py               # Entry point, wiring, startup
│   ├── admin/                # Web admin dashboard (Flask)
│   │   ├── app.py            # Flask app factory
│   │   ├── auth.py           # Session-based authentication
│   │   ├── routes.py         # Admin route handlers
│   │   └── templates/        # Jinja2 templates (Bootstrap 5)
│   ├── bot/                  # Telegram bot handlers and commands
│   ├── ai/                   # Claude API client and prompt templates
│   ├── tools/                # Tool use framework (weather, search, web fetch)
│   ├── database/             # Database models and repository
│   ├── services/             # Business logic services
│   └── utils/                # Config, logging, Markdown→HTML formatter
├── migrations/               # SQL migration scripts
├── data/                     # Database storage
├── logs/                     # Application logs
├── .env.example              # Example environment variables
├── requirements.txt          # Python dependencies
└── README.md                 # This file
```

## Prerequisites

- Python 3.11 or higher
- Telegram Bot Token (from [@BotFather](https://t.me/botfather))
- Anthropic API Key (from [Anthropic Console](https://console.anthropic.com/))

## Installation

1. Clone the repository:
```bash
git clone <repository-url>
cd telegram-ai-bot
```

2. Create a virtual environment:
```bash
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
```

3. Install dependencies:
```bash
pip install -r requirements.txt
```

4. Configure environment variables:
```bash
cp .env.example .env
```

Edit `.env` and add your credentials:
```env
TELEGRAM_BOT_TOKEN=your_telegram_bot_token_here
ANTHROPIC_API_KEY=your_anthropic_api_key_here
TAVILY_API_KEY=your_tavily_api_key_here  # Optional, enables web search tool
ANTHROPIC_MODEL=claude-sonnet-4-5-20250929
ANTHROPIC_MAX_TOKENS=4096
ANTHROPIC_TEMPERATURE=0.7
ANTHROPIC_HAIKU_MODEL=claude-haiku-4-5-20251001
DATABASE_PATH=./data/bot_database.db
LOG_LEVEL=INFO
LOG_FILE=./logs/bot.log
MAX_CONVERSATION_HISTORY=30
INSIGHT_GENERATION_FREQUENCY=10
MIN_CONFIDENCE_SCORE=0.5
MESSAGE_BUFFER_DELAY_MS=500

# Admin Dashboard (optional)
ADMIN_ENABLED=true
ADMIN_PORT=8080
ADMIN_USERNAME=admin
ADMIN_PASSWORD=your_secure_password
```

## Usage

### Running the Bot

```bash
python -m src.main
```

### Admin Dashboard

The bot includes an optional web-based admin panel for managing users (approve, block, delete).

1. Add the following to your `.env`:
```env
ADMIN_ENABLED=true
ADMIN_PORT=8080
ADMIN_USERNAME=admin
ADMIN_PASSWORD=your_secure_password
```

2. Start the bot as usual — the admin dashboard starts automatically alongside it:
```bash
python -m src.main
```

3. Open in your browser:
```
http://localhost:8080
```

4. Log in with the username and password from `.env`.

> If `ADMIN_PASSWORD` is not set, a random password is generated and printed to the console on startup.

**Features:**
- User list with status filter (Approved / Pending / Blocked) and search
- Approve, block, unblock, and delete users with one click
- User detail page with message stats, insight frequency, and active insights
- Rate-limited login (5 attempts per 5 minutes)

### Available Commands

- `/start` - Initialize the bot and create user profile
- `/help` - Display help information
- `/insights` - View current insights about your preferences and patterns
- `/stats` - View conversation statistics
- `/set_frequency <number>` - Set insight generation frequency (5-50 messages)

## Configuration

### Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `TELEGRAM_BOT_TOKEN` | Your Telegram bot token | Required |
| `ALLOWED_USER_IDS` | Comma-separated Telegram user IDs whitelist | Empty (allow all) |
| `ANTHROPIC_API_KEY` | Anthropic Claude API key | Required |
| `ANTHROPIC_MODEL` | Claude model to use | `claude-sonnet-4-5-20250929` |
| `ANTHROPIC_MAX_TOKENS` | Maximum tokens for responses | `4096` |
| `ANTHROPIC_TEMPERATURE` | Sampling temperature (0.0-1.0) | `0.7` |
| `ANTHROPIC_HAIKU_MODEL` | Haiku model for LLM-as-a-judge semantic matching | `claude-haiku-4-5-20251001` |
| `DATABASE_PATH` | SQLite database file path | `./data/bot_database.db` |
| `LOG_LEVEL` | Logging level (DEBUG, INFO, WARNING, ERROR) | `INFO` |
| `LOG_FILE` | Log file path | `./logs/bot.log` |
| `MAX_CONVERSATION_HISTORY` | Number of messages to retain in context | `30` |
| `INSIGHT_GENERATION_FREQUENCY` | Messages between insight generation | `10` |
| `MIN_CONFIDENCE_SCORE` | Minimum insight confidence for display (0.0-1.0) | `0.5` |
| `TAVILY_API_KEY` | Tavily API key for web search tool | Optional |
| `WEB_FETCH_MAX_LENGTH` | Max characters to extract from web pages | `5000` |
| `MESSAGE_BUFFER_DELAY_MS` | Debounce delay for merging rapid messages (ms) | `500` |
| `ADMIN_ENABLED` | Enable web admin dashboard | `false` |
| `ADMIN_PORT` | Admin dashboard port | `8080` |
| `ADMIN_USERNAME` | Admin login username | `admin` |
| `ADMIN_PASSWORD` | Admin login password | Auto-generated if not set |

## Development

### Running Tests

```bash
pytest
```

### Code Formatting

```bash
black src/
ruff check src/
```

### Type Checking

```bash
mypy src/
```

## Architecture

### Core Components

1. **Bot Layer** (`src/bot/`)
   - Telegram bot handlers (with Markdown→HTML formatting)
   - Command processing
   - Message routing
   - DB-based user authorization (approve/block workflow)

2. **Admin Dashboard** (`src/admin/`)
   - Flask web app with Bootstrap 5 UI
   - User management: approve, block, unblock, delete
   - User detail view with stats and insights
   - Session-based auth with rate-limited login

3. **AI Layer** (`src/ai/`)
   - Claude API client (with tool use execution loop)
   - Prompt templates
   - Context manager (with datetime injection)

4. **Tools Layer** (`src/tools/`)
   - Weather tool (Open-Meteo API, no key required)
   - Web search tool (Tavily API, optional)
   - Web fetch tool (trafilatura content extraction)
   - Insight tools (update profile, forget fact via Haiku semantic matching)

5. **Database Layer** (`src/database/`)
   - SQLite models (users with approval/block status)
   - Repository pattern with admin query methods
   - SQL migration scripts

6. **Services Layer** (`src/services/`)
   - Conversation management
   - Context tracking
   - Insight generation
   - Memory service

7. **Utils Layer** (`src/utils/`)
   - Configuration management
   - Logging setup (privacy-safe: no message content in logs)
   - Markdown→Telegram HTML formatter

### Data Flow

```
User Message → Telegram Bot → Conversation Service → Context Manager
                                        ↓
                                  Claude API Client (with tool use loop)
                                        ↓                    ↓
                                  Tool Execution ←── tool_use stop reason
                                  (weather/search/fetch)
                                        ↓
                                  Final Response → User
                                        ↓
                                  Database Storage
```

## Database Schema

- **Users**: User profiles, preferences, insight counters, approval/block status (`is_approved`, `is_blocked`)
- **Conversations**: Message history (user/assistant roles with timestamps)
- **Insights**: Generated insights by category with confidence scores
- **Insight Generation Log**: Tracks generation runs, timing, and statistics

## API Integration

The bot uses Anthropic's Claude API with the following features:
- **Tool use**: Claude can call tools (weather, web search, web fetch) and process results in a loop (max 10 iterations)
- **DateTime awareness**: Current UTC time injected into every system prompt
- Context window management with conversation history
- User insights injected into system prompt for personalization
- Token usage tracking (input/output, accumulated across tool iterations)
- Error handling with automatic retries (3 retries via Anthropic SDK, httpx timeouts: connect=10s, read=120s)

### Available Tools

| Tool | API | API Key Required | Description |
|------|-----|------------------|-------------|
| `get_weather` | Open-Meteo | No | Current weather for any location |
| `web_search` | Tavily | Yes (`TAVILY_API_KEY`) | Web search for current information |
| `web_fetch` | httpx + trafilatura | No | Extract readable content from URLs |
| `update_insights` | Internal | No | Re-analyse conversation and refresh user profile (async, sends notification) |
| `forget_insight` | Internal + Haiku LLM | No | Remove a specific fact via semantic matching (async, sends notification) |

## Security Considerations

- Store API keys in environment variables, never in code
- Use `.gitignore` to exclude `.env` files from version control
- Implement rate limiting to prevent API abuse
- Validate and sanitize user inputs
- Admin dashboard protected by username/password with rate-limited login
- Admin panel runs on a separate port (not exposed to Telegram webhook)
- User message content is never logged — only metadata (user ID, token counts)
- DB-based user authorization: users must be approved before they can chat

## Troubleshooting

### Common Issues

**Bot not responding:**
- Check if the bot token is correct
- Verify network connectivity
- Check logs in `./logs/bot.log`

**API errors:**
- Verify Anthropic API key is valid
- Check API quota and rate limits
- Review error messages in logs

**Database errors:**
- Ensure `./data/` directory exists and is writable
- Check database file permissions
- Review SQLite version compatibility

## Contributing

1. Fork the repository
2. Create a feature branch
3. Make your changes
4. Run tests and linting
5. Submit a pull request

## License

This project is licensed under the MIT License.

## Support

For issues and questions:
- Open an issue on GitHub
- Check the documentation
- Review existing issues for solutions

## Acknowledgments

- Built with [python-telegram-bot](https://python-telegram-bot.org/)
- Powered by [Anthropic Claude](https://www.anthropic.com/)
- Database: [SQLite](https://www.sqlite.org/)
