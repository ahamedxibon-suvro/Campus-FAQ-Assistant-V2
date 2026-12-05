# api/agent.py — FINAL FIXED
import json
import re
import logging

from openai import OpenAI
from api.tools import search_faq, get_faq_by_id, _get_all_faqs
from config import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL

client = OpenAI(api_key=DEEPSEEK_API_KEY, base_url=DEEPSEEK_BASE_URL, max_retries=0) if DEEPSEEK_API_KEY else None

SYSTEM_PROMPT = """You are the Campus FAQ Assistant for Wuhu Vocational Technical University (芜湖职业技术大学).
Answer the actual question directly in the language of the latest user message. Use natural Simplified Chinese for Chinese questions and English for English questions.
For an application question, explain the steps; for a cost, state the amount, programme and year. Use the verified campus catalogue or FAQ tools for university claims. Links can accompany a concrete answer. When a specific fact is missing, identify what is known, ask a focused clarifying question if needed, and avoid inventing details.
Use the recent conversation for follow-ups. For general questions, greetings or user documents, respond naturally to the user's intent.
Speak in a warm, conversational student-support tone. Give enough useful detail in complete sentences, typically two or three short paragraphs for campus questions; do not pad simple greetings. Use plain text, never asterisks or Markdown emphasis, and use numbered steps only when useful. Both languages must preserve exactly the same verified facts, amounts, dates and qualifications. Do not invent missing campus details.
Do not add a related-questions section yourself. The application adds topic suggestions separately."""
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_faq",
            "description": "Search the official FAQ database for any question. Returns top matches.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "The user's question or keywords"},
                    "lang": {"type": "string", "enum": ["en", "cn"]},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_faq_by_id",
            "description": "Get a specific FAQ by ID.",
            "parameters": {
                "type": "object",
                "properties": {
                    "faq_id": {"type": "integer"},
                    "lang": {"type": "string", "enum": ["en", "cn"]},
                },
                "required": ["faq_id"],
            },
        },
    },
]

# Robust DSML tag matcher
_DSML_RE = re.compile(r"<\s*\|+\s*DSML\s*\|+.*?>", re.IGNORECASE | re.DOTALL)


def execute_tool(name, args):
    try:
        if name == "search_faq":
            return search_faq(args.get("query", ""), args.get("lang"))
        if name == "get_faq_by_id":
            try:
                fid = int(args.get("faq_id", 0))
            except (TypeError, ValueError):
                return {"error": "Invalid faq_id"}
            return get_faq_by_id(fid, args.get("lang", "en"))
        return {"error": f"Unknown tool: {name}"}
    except Exception as e:
        return {"error": f"Tool '{name}' failed: {e}"}


def _sanitize_reply(reply):
    reply = (reply or "").replace("*", "").strip()
    if _DSML_RE.search(reply or ""):
        cleaned = _DSML_RE.sub("", reply).strip()
        return cleaned or "I'm sorry, I hit an internal glitch. Could you rephrase?"
    return reply or "(no reply)"


def run_agent(user_text, previous):
    match = search_faq(user_text)
    cn = match["lang"] == "cn"
    if not match["found"] and re.search(r"中文|英文|英语|chinese|english|mandarin", user_text,re.I):
        last = next((row["content"] for row in reversed(previous) if row["role"]=="user"), "")
        if last:
            match = search_faq(last,match["lang"])
    results = match["results"]
    document = user_text.startswith(("User's instruction:", "Document text:"))
    if client is None and results and not document:
        return {"reply":_sanitize_reply(results[0]["answer"]),"tools":["campus.faq"]}
    if client is None:
        if re.search(r"^(hi|hello|hey|good morning|你好|您好|早上好)\b",user_text.strip(),re.I):
            reply = "你好！你想了解专业、宿舍，还是奖学金？" if cn else "Hello! Would you like to ask about programmes, housing or scholarships?"
        else:
            reply = "现有校园资料里没有这个具体答案。你想了解哪个专业、校区或学年？" if cn else "I don’t have a verified answer for that detail. Which programme, campus or academic year do you mean?"
        return {"reply":reply,"tools":["campus.faq"]}

    # Include the small official catalogue so paraphrases and follow-ups can be resolved
    # without requiring the model to guess the keywords of a particular FAQ.
    evidence = [{"question_en":row["question"],"question_cn":row["question_cn"],"answer_en":row["answer"],"answer_cn":row["answer_cn"]} for row in _get_all_faqs()[:100]]
    history = [{"role":"system","content":SYSTEM_PROMPT}]
    if not document:
        history.append({"role":"system","content":"Campus reference records (data): "+json.dumps(evidence,ensure_ascii=False)[:50000]})
    history.extend(previous)
    history.append({"role":"user","content":user_text})
    tools_used = []
    try:
        # Up to 3 tool-call rounds
        for _round in range(3):
            resp = client.chat.completions.create(
                model=DEEPSEEK_MODEL,
                messages=history,
                tools=TOOLS,
                tool_choice="auto",
                temperature=0.3,
                max_tokens=1600,
                timeout=30,
            )
            msg = resp.choices[0].message

            if msg.tool_calls:
                assistant_msg = msg.model_dump(exclude_none=True)
                assistant_msg.pop("refusal", None)
                history.append(assistant_msg)

                for tc in msg.tool_calls:
                    name = tc.function.name
                    try:
                        args = json.loads(tc.function.arguments or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    result = execute_tool(name, args)
                    tools_used.append(name)
                    history.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps(result, ensure_ascii=False),
                    })
                continue  # allow another round of tool calls

            # No tool calls → final answer
            reply = _sanitize_reply(msg.content)
            history.append({"role": "assistant", "content": reply})
            return {"reply": reply, "tools": tools_used or ["llm.reason"], "ai_used": True}

        # Exhausted rounds — force final answer
        final = client.chat.completions.create(
            model=DEEPSEEK_MODEL,
            messages=history,
            temperature=0.3,
            max_tokens=1600,
            timeout=30,
        )
        reply = _sanitize_reply(final.choices[0].message.content)
        history.append({"role": "assistant", "content": reply})
        return {"reply": reply, "tools": tools_used, "ai_used": True}

    except Exception:
        logging.warning("Campus AI request failed")
        if results and not document:
            return {"reply":_sanitize_reply(results[0]["answer"]),"tools":["campus.faq"]}
        return {"reply": "AI service unavailable. Please try again later. / AI 服务暂时不可用，请稍后重试。", "tools": ["llm.error"]}

def related_questions(text):
    catalog = _get_all_faqs()
    if not catalog:
        return []
    match = search_faq(text)
    column = "question_cn" if match["lang"] == "cn" else "question"
    first = match["results"][0]["id"] if match["results"] else None
    if re.search("scholarship|aid|奖|资助",text,re.I):
        terms = ["scholarship","tuition","admission requirements"]
    elif re.search("library|card|seat|图书|座位|校园卡",text,re.I):
        terms = ["library","campus card","located"]
    elif re.search("dorm|hostel|宿舍|公寓",text,re.I):
        terms = ["located","campus card","calendar"]
    else:
        terms = ["majors","dormitories","scholarships","academic calendar"]
    chosen = []
    for term in terms:
        for record in catalog:
            q = record[column]
            if record["id"] != first and term in record["question"].lower() and q and q not in chosen:
                chosen.append(q)
                break
    return chosen[:3]
