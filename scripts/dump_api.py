"""mitmproxy addon: dump full Anthropic API request payload."""
import json

class AnthropicDumper:
    def request(self, flow):
        if not flow.request.path.startswith("/v1/messages"):
            return

        try:
            body = json.loads(flow.request.get_text())
        except Exception:
            return

        print("\n" + "=" * 80)
        print("ANTHROPIC API REQUEST")
        print("=" * 80)

        # Metadata
        print(f"model: {body.get('model')}")
        print(f"max_tokens: {body.get('max_tokens')}")
        print(f"stream: {body.get('stream')}")
        print(f"temperature: {body.get('temperature')}")

        # System prompt (full)
        system = body.get("system")
        if system:
            print("\n--- SYSTEM PROMPT ---")
            print(json.dumps(system, ensure_ascii=False, indent=2))

        # Tools
        tools = body.get("tools")
        if tools:
            print(f"\n--- TOOLS ({len(tools)}) ---")
            for t in tools:
                print(f"  - {t.get('name')}")

        # Messages
        messages = body.get("messages", [])
        print(f"\n--- MESSAGES ({len(messages)}) ---")
        for i, msg in enumerate(messages):
            role = msg.get("role")
            content = msg.get("content")
            if isinstance(content, str):
                preview = content
            elif isinstance(content, list):
                parts = []
                for block in content:
                    if isinstance(block, dict):
                        if block.get("type") == "text":
                            parts.append(block.get("text", ""))
                        elif block.get("type") == "tool_use":
                            parts.append(f"[tool_use: {block.get('name')}]")
                        elif block.get("type") == "tool_result":
                            parts.append(f"[tool_result: {str(block.get('content', ''))[:200]}]")
                        else:
                            parts.append(f"[{block.get('type')}]")
                preview = " | ".join(parts)
            else:
                preview = str(content)
            print(f"  [{i}] {role}: {preview[:500]}")

        # Any other top-level keys
        known = {"model", "max_tokens", "stream", "temperature", "system", "tools", "messages", "metadata"}
        extra = {k: v for k, v in body.items() if k not in known}
        if extra:
            print(f"\n--- OTHER PARAMS ---")
            print(json.dumps(extra, ensure_ascii=False, indent=2))

        print("=" * 80 + "\n")

addons = [AnthropicDumper()]
