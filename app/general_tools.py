"""Small allow-listed tools executed directly by the graph, with no ReAct parser."""

from __future__ import annotations

import math
import re
from datetime import datetime

import httpx
import numexpr as ne

from app.settings import env_bool


def select_tool(query: str) -> tuple[str, str] | None:
    text = query.strip(" ？?。！!")
    if re.fullmatch(
        r"(?:请问|告诉我)?(?:今天|现在|当前)?(?:是)?(?:几点钟?|时间|日期|几号|星期几|周几)|what time is it",
        text,
        re.IGNORECASE,
    ):
        return "time", ""
    match = re.fullmatch(
        r"(?:请|帮我|请帮我)?(?:计算|算一下|算算)?\s*([0-9.+\-*/%()\s]{1,128})\s*(?:=|等于多少)?",
        text,
    )
    if match and re.search(r"\d", text) and re.search(r"[-+*/%]", text):
        return "calculator", match[1].strip()
    weather = re.fullmatch(
        r"(?:查询|查一下)?([\u4e00-\u9fffA-Za-z ]{1,32}?)(?:今天的?|的)?天气(?:怎么样|如何)?", text
    )
    if weather:
        return "weather", weather[1]
    search = re.fullmatch(
        r"(?:请)?(?:帮我)?(?:联网搜索|搜索|search)\s*[:：]?\s*(.{1,250})", text, re.IGNORECASE
    )
    if search:
        return "search", search[1]
    return None


def run_tool(name: str, argument: str) -> str:
    if name == "time":
        return datetime.now().strftime("当前时间：%Y年%m月%d日 %H:%M:%S %A")
    if name == "calculator":
        if (
            "**" in argument
            or "//" in argument
            or not re.fullmatch(r"[0-9.+\-*/%()\s]{1,128}", argument)
        ):
            raise ValueError("Unsupported calculation")
        expression = re.sub(r"(\d+(?:\.\d+)?)\s*%(?=\s*(?:$|[+\-*/)]))", r"(\1/100)", argument)
        result = ne.evaluate(expression, local_dict={}, global_dict={}).item()
        if not math.isfinite(result):
            raise ValueError("Invalid numerical result")
        return f"计算结果：{result}"
    if not env_bool("CHBOT_ENABLE_WEB_TOOLS"):
        raise PermissionError("Public web tools are disabled")
    if name == "weather":
        response = httpx.get(
            f"https://wttr.in/{argument}", params={"format": "%C+%t+%w"}, timeout=10
        )
        response.raise_for_status()
        return response.text.strip()[:500]
    if name == "search":
        from ddgs import DDGS

        results = DDGS(timeout=10).text(argument, max_results=3)
        return "\n".join(item["body"] for item in results)[:2000] or "未搜索到相关结果。"
    raise ValueError("Unknown tool")
