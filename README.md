# Telegram AI Bot with Claude Integration

A sophisticated Telegram bot powered by Anthropic's Claude AI, featuring conversation memory, intelligent insights, and personalized user interactions.

## Features

- **Claude AI Integration**: Leverages Anthropic's Claude API for natural, context-aware conversations
- **Tool Use**: Claude can use tools to get real-time weather, search the web, and fetch web page content
- **DateTime Awareness**: Claude always knows the current date and time
- **Conversation Memory**: Maintains conversation history and context across sessions
- **Insight Generation**: Analyzes conversations to provide personalized insights and summaries
- **Persistent Storage**: SQLite database for storing user data, conversations, and insights
- **Structured Logging**: Comprehensive logging system for monitoring and debugging
- **Async Architecture**: Built on asynchronous Python for optimal performance

## Project Structure

```
telegram-ai-bot/
├── src/
│   ├── __init__.py
│   ├── bot/              # Telegram bot handlers and commands
│   │   └── __init__.py
│   ├── ai/               # Claude API client and prompt templates
│   │   └── __init__.py
│   ├── tools/            # Tool use framework (weather, search, web fetch)
│   │   └── __init__.py
│   ├── database/         # Database models and schema
│   │   └── __init__.py
│   ├── services/         # Business logic services
│   │   └── __init__.py
│   └── utils/            # Configuration and logging utilities
│       └── __init__.py
├── data/                 # Database storage
├── logs/                 # Application logs
├── .env.example          # Example environment variables
├── requirements.txt      # Python dependencies
└── README.md            # This file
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
```

## Usage

### Running the Bot

```bash
python -m src.main
```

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
   - Telegram bot handlers
   - Command processing
   - Message routing

2. **AI Layer** (`src/ai/`)
   - Claude API client (with tool use execution loop)
   - Prompt templates
   - Context manager (with datetime injection)

3. **Tools Layer** (`src/tools/`)
   - Weather tool (Open-Meteo API, no key required)
   - Web search tool (Tavily API, optional)
   - Web fetch tool (trafilatura content extraction)
   - Insight tools (update profile, forget fact via Haiku semantic matching)

4. **Database Layer** (`src/database/`)
   - SQLite models
   - Schema definitions
   - Database migrations

5. **Services Layer** (`src/services/`)
   - Conversation management
   - Context tracking
   - Insight generation
   - Memory service

6. **Utils Layer** (`src/utils/`)
   - Configuration management
   - Logging setup
   - Helper functions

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

- **Users**: User profiles, preferences, and insight counters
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
- Error handling with retry logic (3 retries, exponential backoff)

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
- Encrypt sensitive data in the database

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
