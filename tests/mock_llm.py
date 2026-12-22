"""A scripted OpenAI-compatible endpoint (streaming tool calls) to test the LLM planner without a key."""
import json, time
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
app = FastAPI()
def chunk(delta, finish=None, usage=None):
    c = {"id": "x", "object": "chat.completion.chunk", "created": int(time.time()), "model": "mock",
         "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    if usage: c["usage"] = usage
    return "data: " + json.dumps(c) + "\n\n"
@app.post("/v1/chat/completions")
async def cc(req: Request):
    body = await req.json()
    msgs = body["messages"]
    tools = [t["function"]["name"] for t in body.get("tools", [])]
    assert "place_order" not in tools, tools
    tool_msgs = [m for m in msgs if m["role"] == "tool"]
    if not tool_msgs:
        call = {"name": "search_restaurants", "arguments": json.dumps({"query": "dosa", "limit": 3})}
        text = None
    elif len(tool_msgs) == 1:
        data = json.loads(tool_msgs[-1]["content"])
        dish = data["restaurants"][0]["dishes"][0]["id"]
        call = {"name": "add_to_cart", "arguments": json.dumps({"dish_id": dish, "quantity": 2})}
        text = "Found a good dosa. "
    elif len(tool_msgs) == 2:
        call = {"name": "place_order", "arguments": json.dumps({"confirmation_id": "cnf_fake"})}  # must be refused
        text = None
    elif len(tool_msgs) == 3:
        call = {"name": "preview_order", "arguments": "{}"}
        text = None
    else:
        call, text = None, "Done."
    def gen():
        if text:
            yield chunk({"role": "assistant", "content": text})
        if call:
            yield chunk({"tool_calls": [{"index": 0, "id": f"call_{len(tool_msgs)}", "type": "function",
                                          "function": {"name": call["name"], "arguments": ""}}]})
            a = call["arguments"]
            for i in range(0, len(a), 10):
                yield chunk({"tool_calls": [{"index": 0, "function": {"arguments": a[i:i+10]}}]})
            yield chunk({}, "tool_calls")
        else:
            yield chunk({}, "stop")
        yield "data: " + json.dumps({"id": "x", "object": "chat.completion.chunk", "created": 0, "model": "mock", "choices": [], "usage": {"prompt_tokens": 1000, "completion_tokens": 50, "total_tokens": 1050}}) + "\n\n"
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")
