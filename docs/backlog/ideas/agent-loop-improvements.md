# Agent Loop Improvements
> Status: in-progress (streaming implemented, rest open)

## Description
Improve the pydantic-ai agent loop with additional stages and optimizations. Currently it's a simple sequential loop: send → tool call → send result → repeat. Several enhancements could improve quality and user experience.

## Ideas

### 1. Planning Step
Before executing tools, ask the model to outline a brief plan of action. Two approaches:
- **Prompt-based:** Add instruction like "Before using tools, briefly outline your plan in 1-2 sentences" to SHARED_INSTRUCTIONS
- **Pre-flight call:** Separate `agent.run()` with `result_type=Plan` before the main run. More reliable but +1 API call per message

### 2. Streaming Responses
Use `agent.run_stream()` instead of `agent.run()` to show partial responses to the user in real-time. pydantic-ai supports this natively. Would significantly improve perceived latency, especially during multi-tool-call sequences.

### 3. Reflection / Self-Check
After generating a response, add a verification pass: "Check your response for accuracy and completeness." Adds cost (+1 API call) but improves quality for complex queries.

### 4. Smart History Windowing
Current windowing is naive `messages[-N:]` — just cuts the oldest messages. Better approaches:
- **Token-based windowing:** Count tokens instead of messages, since tool results can be 10x larger than user messages
- **Summarization on trim:** When trimming old messages, generate a summary and prepend it as context
- **Selective retention:** Keep tool-heavy messages shorter (trim tool results) while keeping user/assistant text intact

### 5. Structured Output for Specific Tasks
Use `result_type=SomeModel` for tasks with predictable output format (e.g., market briefings, weather reports) to guarantee consistent formatting.

## Trade-offs
- Each improvement adds latency and/or API cost
- Planning step is the highest ROI: low cost, noticeable quality improvement
- Streaming is high impact for UX but requires changes in Telegram message handling
- Reflection is expensive (doubles API calls) — consider only for high-stakes responses
