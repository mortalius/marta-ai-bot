# Web Search & Content Extraction APIs Research
> Status: open

## Context

Current Marta setup uses **Tavily** for web search and **trafilatura** for URL content extraction (in `src/tools/mcp_tools.py`). This research evaluates alternatives and the optimal configuration for a personal Telegram AI bot with occasional search needs.

---

## 1. Web Search APIs

### Summary Table

| API | Cost per 1K queries | Free Tier | Response Time | Python SDK | AI-Native | Content Included |
|-----|---------------------|-----------|---------------|------------|-----------|-----------------|
| **DuckDuckGo** | Free | Unlimited* | ~1-2s | `duckduckgo-search` | No | Snippets only |
| **Serper.dev** | $0.30-$1.00 | 2,500 one-time | ~1-2s | REST (no SDK) | No | Snippets only |
| **Tavily** | $5-$8 | 1,000/month | 0.4-1.2s | `tavily-python` | Yes | Full content |
| **Exa.ai** | $5.00 | $10 credits (~2K) | ~1.2s | `exa-py` | Yes | Full content |
| **Brave Search** | $5.00 | $5/month credits (~1K) | ~1-2s | REST (no SDK) | Partial | Snippets + LLM API |
| **SerpAPI** | $15.00 | 250/month | ~3s avg | `google-search-results` | No | Snippets only |
| **Google CSE** | $5.00 | 100/day | ~0.5s | `googleapis` | No | Snippets only |
| **Bing Search** | **DEAD** | N/A | N/A | N/A | N/A | N/A |

\* DuckDuckGo is free but unofficial, rate-limited aggressively, and against DuckDuckGo ToS for bot use.

### Detailed Analysis

#### DuckDuckGo (via `duckduckgo-search` library)
- **Price:** Free (no API key needed)
- **Free tier:** Unlimited in theory, but aggressive rate limiting
- **Quality:** Decent for general queries, weaker for recent/niche topics
- **Rate limits:** Undocumented; IP-based throttling, returns empty results when exceeded
- **Python:** `duckduckgo-search` (PyPI, v8.1.1, Production/Stable)
- **Reliability:** LOW — frequently rate-limited, not an official API, may break without notice. IP bans are common for bots. Library explicitly states "not intended for commercial use"
- **Pros:** Zero cost, no signup, includes image search (already used in Marta for `search_images`)
- **Cons:** Unreliable for production, no guarantees, no content extraction, snippets only
- **Verdict:** Good as a free fallback or for image search only. Not reliable as primary search

#### Serper.dev
- **Price:** $0.30-$1.00 per 1K queries (volume tiers), credits valid 6 months
- **Free tier:** 2,500 free queries on signup (one-time)
- **Quality:** Google SERP results — highest quality traditional search
- **Rate limits:** Up to 300 req/sec on higher tiers
- **Python:** No official SDK; simple REST API (trivial to call with httpx)
- **Reliability:** HIGH — proxied Google results
- **Pros:** Cheapest Google SERP access, fast, clean JSON response, LangChain integration
- **Cons:** No content extraction (snippets only), limited documentation, no free monthly tier
- **Verdict:** Best budget option for Google-quality search results

#### Tavily (current)
- **Price:** $0.008 per credit; basic search = 1 credit, advanced = 2 credits
- **Free tier:** 1,000 credits/month (no rollover)
- **Quality:** HIGH — aggregates 20+ sources, proprietary AI ranking, 93.3% on SimpleQA benchmark
- **Rate limits:** Reasonable for personal use
- **Python:** `tavily-python` (official SDK)
- **Reliability:** HIGH — purpose-built for AI agents
- **Pros:** Returns full content (not just snippets), citation-ready, AI-optimized output, built-in extract mode
- **Cons:** More expensive than SERP scrapers, credits don't roll over, 1K free is tight for heavy use
- **Verdict:** Currently the best all-in-one for AI agents. Free tier sufficient for personal bot

#### Exa.ai
- **Price:** $5 per 1K searches; content retrieval costs extra
- **Free tier:** $10 in credits (~2K searches), no expiration, no card required
- **Quality:** EXCELLENT for research/semantic queries — neural search trained on link prediction
- **Rate limits:** Reasonable
- **Python:** `exa-py` (official SDK)
- **Reliability:** HIGH
- **Pros:** Semantic/neural search (understands intent, not just keywords), fastest response times (~1.2s), content retrieval built-in, great for research queries
- **Cons:** More expensive than SERP scrapers, smaller index than Google, may miss very recent content
- **Verdict:** Best for research-heavy or semantic search needs. Overkill for simple "what's the weather" queries

#### Brave Search API
- **Price:** $5 per 1K queries
- **Free tier:** $5/month credits for new signups (~1K queries). Legacy users may still have 2K-5K free queries
- **Quality:** GOOD — independent index (35B+ pages), not Google-dependent
- **Rate limits:** 1 req/sec baseline (low!), higher on paid tiers
- **Python:** No official SDK; REST API
- **Reliability:** MEDIUM-HIGH — independent index means some queries may have gaps vs Google
- **Pros:** Privacy-focused, independent index, no tracking, LLM Context API for AI-ready output
- **Cons:** Low baseline rate limit, removed generous free tier, smaller index than Google
- **Verdict:** Good privacy-conscious option. LLM Context API is interesting for AI use

#### SerpAPI
- **Price:** $75+ per 5K searches ($15/1K)
- **Free tier:** 250/month
- **Quality:** HIGH — 40+ search engines including Google, YouTube, Amazon, Scholar
- **Rate limits:** Up to 100 req/sec
- **Python:** `google-search-results` (official SDK)
- **Reliability:** VERY HIGH — enterprise SLA 99.9%
- **Pros:** Multi-engine support, most reliable, enterprise-grade
- **Cons:** EXPENSIVE (3-5x more than alternatives), overkill for personal bot, snippets only
- **Verdict:** Enterprise tool. Way too expensive for a personal Telegram bot

#### Google Custom Search API
- **Price:** $5 per 1K queries after free tier
- **Free tier:** 100 queries/day (3K/month)
- **Quality:** Google results directly
- **Rate limits:** 10K queries/day max
- **Python:** Google API client library
- **Reliability:** HIGH — but **CLOSING TO NEW CUSTOMERS**. Existing customers must migrate by Jan 2027
- **Cons:** Being shut down, complex setup (requires Custom Search Engine configuration), snippets only
- **Verdict:** DO NOT adopt — being deprecated by Google

#### Bing Web Search API
- **Status:** **SHUT DOWN on August 11, 2025**
- Microsoft replaced it with "Grounding with Bing Search" inside Azure AI Agents (requires Azure commitment)
- **Verdict:** Dead. Not an option

---

## 2. Web Content Extraction

### Summary Table

| Tool | Type | JS Rendering | Price | Quality (F1) | Best For |
|------|------|-------------|-------|---------------|----------|
| **trafilatura** (current) | Python lib | No | Free | 0.937 | General extraction, multilingual |
| **readability-lxml** | Python lib | No | Free | 0.922 | Article content, fast parsing |
| **newspaper4k** | Python lib | No | Free | 0.949 | News articles, metadata |
| **Jina Reader** | API | Yes (headless Chrome) | Free 10M tokens, then ~$0.02/M | ML-based | Clean markdown, image captions |
| **Firecrawl** | API/OSS | Yes (Chromium) | Free 500 pages, $16/mo | High | LLM-ready markdown, schema extraction |
| **Crawl4AI** | Python lib | Yes (Playwright) | Free (self-hosted) | High | Self-hosted, RAG pipelines |
| **BeautifulSoup + readability** | Python lib | No | Free | ~0.90 | Custom extraction, full control |

### Detailed Analysis

#### trafilatura (current)
- **Quality:** F1 = 0.937, Precision = 0.978, Recall = 0.92 — best overall among heuristic extractors
- **JS rendering:** No — only works on server-rendered HTML
- **Price:** Free (open source, MIT-like)
- **Speed:** Fast — pure Python, no browser needed
- **Pros:** Excellent precision, multilingual support, well-maintained, academic backing, CLI + library
- **Cons:** No JS rendering (SPAs/dynamic content will fail), no structured output (markdown/JSON)
- **Verdict:** Excellent for the current use case. The main gap is JS-heavy sites

#### readability-lxml
- **Quality:** F1 = 0.922, highest median score (0.970), most predictable
- **JS rendering:** No
- **Price:** Free (open source)
- **Speed:** 3x faster than BeautifulSoup-based alternatives
- **Pros:** Very fast, predictable results, Mozilla's algorithm, battle-tested
- **Cons:** Lower recall than trafilatura, article-focused (may miss non-article content)
- **Verdict:** Good complement to trafilatura, not a replacement

#### newspaper4k
- **Quality:** F1 = 0.949 — slightly better than trafilatura on benchmarks
- **JS rendering:** No
- **Price:** Free (open source)
- **Speed:** 15x faster than single-threaded alternatives for batch downloading
- **Pros:** Excellent article extraction, metadata (authors, dates, images), NLP features, active fork of newspaper3k
- **Cons:** News-article focused (may underperform on non-article pages), no JS rendering
- **Verdict:** Best for news articles specifically. Could replace trafilatura if news is the primary content type

#### Jina Reader API (r.jina.ai)
- **Quality:** ML-based using ReaderLM-v2 (1.5B model) — strips boilerplate, captions images
- **JS rendering:** Yes (headless Chrome with selector-based waiting)
- **Price:** Free 10M tokens across all endpoints; then ~$0.02/M tokens (pay-as-you-go)
- **Speed:** Slower than local libs (network overhead + rendering)
- **Pros:** JS rendering, ML-powered cleaning, image captioning, markdown/JSON output, Apache-2.0 license, no monthly commitment
- **Cons:** API dependency, token-based pricing can be unpredictable, slower than local
- **Verdict:** Best free-tier cloud option. Great for JS-heavy sites. Use `r.jina.ai/{url}` — dead simple

#### Firecrawl
- **Quality:** High — schema-driven extraction, LLM-optimized markdown
- **JS rendering:** Yes (Chromium, optional agent mode for clicks/pagination)
- **Price:** Free 500 pages; Hobby $16/mo (3K pages); Standard $83/mo (100K pages)
- **Speed:** Moderate (browser-based)
- **Pros:** LLM-ready markdown, schema extraction via natural language, built-in search, agent mode for complex pages
- **Cons:** AGPL-3.0 license (copyleft!), more expensive than alternatives, overkill for simple extraction
- **Verdict:** Powerful but expensive and AGPL-licensed. Best for production at scale, not personal bot

#### Crawl4AI
- **Quality:** High — clean markdown, BM25 content filtering, LLM-based extraction
- **JS rendering:** Yes (Playwright)
- **Price:** Free (open source, Apache-2.0). Self-hosted = infrastructure costs
- **Stars:** 60K+ GitHub stars, Apache Top-Level Project since June 2025
- **Speed:** Good — parallel crawling support
- **Pros:** Fully self-hosted, no API costs, Playwright for JS, clean markdown, RAG-optimized, MCP server available
- **Cons:** Heavier dependency (Playwright + Chromium), requires running your own infra, more complex setup
- **Verdict:** Best self-hosted option for JS-heavy content. Good if you need full control

#### BeautifulSoup + readability-lxml
- **Quality:** Depends on implementation, ~F1 0.90
- **JS rendering:** No (add Playwright/Selenium separately)
- **Price:** Free
- **Pros:** Full control, customize extraction logic, well-understood libraries
- **Cons:** More code to write/maintain, lower quality than purpose-built tools
- **Verdict:** Only if you need very custom extraction logic

---

## 3. Combined Search + Extract Solutions

| Solution | Search | Extract | Price | Notes |
|----------|--------|---------|-------|-------|
| **Tavily** | Yes (AI-ranked) | Yes (extract mode) | $0.008/credit | Extract: 1 credit per 5 URLs (basic) |
| **Exa.ai** | Yes (neural) | Yes (content retrieval) | $5/1K + content $ | Content retrieved alongside search results |
| **Firecrawl** | Yes (multi-source) | Yes (Chromium-based) | $83/mo for 100K | 2 credits per 10 search results |

**Analysis:**
- **Tavily** is the most practical combined solution for a personal bot. Search + extract in one API call, free tier covers light usage
- **Exa.ai** excels when you need semantic understanding of queries (e.g., "find research papers about X" rather than keyword matching)
- **Firecrawl** is overkill for personal use but excellent for production systems needing both search and deep content extraction

---

## 4. Best Practices for Web Search in AI Agents

### Rate Limit Handling
- **Exponential backoff** with jitter for retries (not fixed delays)
- **Token bucket** or sliding window tracking per API
- **Pre-check credits** before making requests (Tavily SDK supports this)
- Cache results to avoid redundant queries

### Fallback Strategy (Recommended for Marta)
```
Primary:   Tavily (AI-optimized, includes content) or DuckDuckGo (free)
Fallback:  DuckDuckGo (free, no key needed) — already integrated for image search
Emergency: Return "search unavailable" gracefully
```

A multi-provider pattern:
```python
async def search_web(query: str, max_results: int = 5) -> str:
    # Try primary provider
    try:
        return await tavily_search(query, max_results)
    except (RateLimitError, APIError):
        logger.warning("Tavily failed, falling back to DuckDuckGo")

    # Fallback to free provider
    try:
        return await ddg_search(query, max_results)
    except Exception:
        logger.warning("All search providers failed")

    return "Web search is temporarily unavailable."
```

### Caching Search Results
- **TTL-based cache**: 15-60 minutes for news queries, 24h for factual queries
- **Key**: normalized query string (lowercase, stripped)
- **Storage**: In-memory dict with TTL (for personal bot) or Redis (for production)
- **Size limit**: Cap at 100-500 cached queries to avoid memory bloat

```python
from functools import lru_cache
from datetime import datetime, timedelta

_search_cache: dict[str, tuple[str, datetime]] = {}
CACHE_TTL = timedelta(minutes=30)

def get_cached_search(query: str) -> str | None:
    key = query.strip().lower()
    if key in _search_cache:
        result, timestamp = _search_cache[key]
        if datetime.now() - timestamp < CACHE_TTL:
            return result
        del _search_cache[key]
    return None
```

### Content Cleaning/Truncation
- **Truncate to ~4K-8K chars** for LLM context (current Marta uses `web_fetch_max_length`)
- **Strip boilerplate** before truncating (trafilatura already does this)
- **Preserve structure**: Keep headings, lists, paragraphs — strip nav, footer, ads
- **Smart truncation**: Cut at sentence/paragraph boundaries, not mid-word
- **For multiple search results**: Limit to 200-300 chars per result snippet (current implementation does this)

---

## 5. Recommendation for Marta

### Current State Assessment
The current setup (Tavily + trafilatura) is actually quite good:
- Tavily's 1,000 free credits/month is sufficient for a personal bot
- trafilatura has excellent extraction quality (F1 = 0.937)
- Both are well-maintained and stable

### Recommended Changes (Priority Order)

#### 1. Keep Tavily as primary search (no change needed)
Tavily remains the best AI-native search API for the price. The free tier is sufficient for personal use. No action needed.

**Alternative if Tavily costs become a concern:** Switch to **Serper.dev** ($0.30/1K — 10x cheaper than Tavily) + use trafilatura for content extraction separately. Serper gives Google-quality results but without built-in content extraction.

#### 2. Add DuckDuckGo as free fallback for web search
Already partially integrated (used for `search_images`). Add it as a fallback when Tavily is unavailable or rate-limited. This provides zero-cost resilience.

#### 3. Keep trafilatura for content extraction (no change needed)
trafilatura is excellent for the current use case. It's free, fast, and high-quality. The only gap is JS-rendered pages, which are rare for a personal bot's typical queries.

#### 4. Consider adding Jina Reader as JS fallback for web_fetch
For JS-heavy pages where trafilatura returns empty/garbage, fall back to Jina Reader API (`r.jina.ai/{url}`). Free tier is extremely generous (10M tokens). Simple HTTP call, no SDK needed.

```python
# Fallback for JS-heavy pages
async def fetch_with_jina(url: str) -> str:
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(f"https://r.jina.ai/{url}")
        return resp.text
```

#### 5. Add simple in-memory search cache
Cache search results for 30 minutes to avoid duplicate API calls when users ask follow-up questions about the same topic.

### What NOT to do
- **Don't switch to DuckDuckGo as primary** — too unreliable, rate limits are unpredictable
- **Don't adopt Firecrawl** — AGPL license is problematic, overkill for personal bot
- **Don't adopt Google CSE** — being deprecated
- **Don't adopt Bing** — already dead
- **Don't adopt SerpAPI** — 3-5x more expensive than alternatives
- **Don't add Crawl4AI** — heavy dependency (Playwright + Chromium), overkill for occasional URL fetching

### Cost Estimate (Monthly, Personal Use)
| Component | Cost |
|-----------|------|
| Tavily (1K free credits) | $0 |
| DuckDuckGo fallback | $0 |
| trafilatura | $0 |
| Jina Reader fallback (within free tier) | $0 |
| **Total** | **$0** |

Even with moderate use exceeding the free tier: ~$5-10/month worst case.

---

## Sources

- [Best Web Search APIs for AI Applications in 2026 (Firecrawl)](https://www.firecrawl.dev/blog/top_web_search_api_2025)
- [SERP API Comparison 2025 (DEV Community)](https://dev.to/ritza/best-serp-api-comparison-2025-serpapi-vs-exa-vs-tavily-vs-scrapingdog-vs-scrapingbee-2jci)
- [Beyond Tavily - Complete Guide to AI Search APIs 2025](https://websearchapi.ai/blog/tavily-alternatives)
- [Jina AI vs Firecrawl (Apify)](https://blog.apify.com/jina-ai-vs-firecrawl/)
- [Crawl4AI vs Firecrawl 2025 (Scrapeless)](https://www.scrapeless.com/en/blog/crawl4ai-vs-firecrawl)
- [Trafilatura Evaluation](https://trafilatura.readthedocs.io/en/latest/evaluation.html)
- [Content Extraction Algorithms Comparison (Chuniversiteit)](https://chuniversiteit.nl/papers/comparison-of-web-content-extraction-algorithms)
- [Brave Search API Pricing](https://api-dashboard.search.brave.com/documentation/pricing)
- [Serper.dev](https://serper.dev/)
- [Tavily Credits & Pricing](https://docs.tavily.com/documentation/api-credits)
- [Exa.ai Pricing](https://exa.ai/pricing)
- [SerpAPI Pricing](https://serpapi.com/pricing)
- [Google CSE Closing to New Customers](https://developers.google.com/custom-search/v1/overview)
- [Bing Search API Retirement (Microsoft)](https://learn.microsoft.com/en-us/lifecycle/announcements/bing-search-api-retirement)
- [duckduckgo-search on PyPI](https://pypi.org/project/duckduckgo-search/)
- [Crawl4AI Documentation](https://docs.crawl4ai.com/)
- [7 Free Web Search APIs for AI Agents (KDnuggets)](https://www.kdnuggets.com/7-free-web-search-apis-for-ai-agents)
