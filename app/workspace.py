"""Browser-scoped model clients and private reference documents for local mode."""

from __future__ import annotations

import os
import re
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Literal

import httpx
from fastapi import HTTPException
from langchain_core.messages import AIMessageChunk
from pydantic import BaseModel, Field, SecretStr

from app.demo import Handbook


def endpoints():
    # The browser can select a trusted endpoint, never direct the server to an arbitrary URL.
    values = os.getenv("CHBOT_WEB_API_BASES", "https://api.openai.com/v1,https://api.deepseek.com")
    return [v.strip().rstrip("/") for v in values.split(",") if v.strip().startswith("https://")]


def ollama():
    return os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").strip().rstrip("/")


class Selection(BaseModel):
    provider: Literal["local", "ollama", "openai"] = "local"
    model: str = Field(default="", max_length=128)
    base: str = Field(default="", max_length=500)
    key: SecretStr = Field(default=SecretStr(""), max_length=2048)
    consent: bool = False


def request_model(url, *, payload=None, headers=None, timeout=25):
    try:
        with httpx.Client(trust_env=False, timeout=timeout, follow_redirects=False) as client:
            response = (
                client.get(url)
                if payload is None
                else client.post(url, json=payload, headers=headers)
            )
            response.raise_for_status()
            return response.json()
    except httpx.TimeoutException:
        raise HTTPException(504, "模型响应超时，请确认模型已加载后重试。") from None
    except (httpx.HTTPError, ValueError, UnicodeError):
        raise HTTPException(502, "连接失败，请检查模型服务、模型名和密钥。") from None


def installed():
    result = request_model(ollama() + "/api/tags", timeout=5)
    if not isinstance(result, dict) or not isinstance(result.get("models"), list):
        raise HTTPException(502, "Ollama 未返回模型列表。")
    return [
        m["name"]
        for m in result["models"]
        if isinstance(m, dict) and isinstance(m.get("name"), str)
    ]


class WebModel:
    def __init__(self, options):
        self.remote = options.provider == "openai"
        self.model = options.model.strip()
        self.base = options.base if self.remote else ollama()
        self.key = options.key if self.remote else SecretStr("")
        if not self.model or not self.model.isprintable():
            raise HTTPException(400, "请填写模型名称。")
        if self.remote and (
            self.base not in endpoints()
            or not options.consent
            or not re.fullmatch(r"[!-~]+", self.key.get_secret_value())
        ):
            raise HTTPException(400, "请确认服务地址、密钥和发送授权。")
        if not self.remote and self.model not in installed():
            raise HTTPException(400, "请先在 Ollama 下载该模型，再刷新列表。")

    def complete(self, messages, *, test=False):
        payload = {"model": self.model, "messages": messages, "stream": False}
        headers = {}
        if self.remote:
            headers["Authorization"] = "Bearer " + self.key.get_secret_value()
            url = self.base + "/chat/completions"
        else:
            url = self.base + "/api/chat"
        result = request_model(url, payload=payload, headers=headers, timeout=45 if test else 120)
        try:
            answer = (result["choices"][0]["message"] if self.remote else result["message"])[
                "content"
            ]
            if isinstance(answer, str) and answer.strip():
                return answer
        except (TypeError, KeyError, IndexError):
            pass
        raise HTTPException(502, "模型没有返回有效的回答，请检查接口格式。")

    def stream(self, prompt):
        messages = [
            {"role": "system" if m.type == "system" else "user", "content": m.content}
            for m in prompt
        ]
        yield AIMessageChunk(content=self.complete(messages))


class Workspaces:
    def __init__(self):
        self.clients = OrderedDict()
        self.indexes = OrderedDict()
        self.lock = threading.RLock()

    def client(self, owner):
        with self.lock:
            return self.clients.get(owner)

    def settings(self, owner):
        model = self.client(owner)
        return {
            "provider": ("openai" if model.remote else "ollama") if model else "local",
            "base": model.base if model and model.remote else "",
            "model": model.model if model else "",
            "bases": endpoints(),
        }

    def configure(self, owner, options, save):
        model = None
        if options.provider != "local":
            model = WebModel(options)
            model.complete([{"role": "user", "content": "Reply only with OK."}], test=True)
        if save:
            with self.lock:
                self.clients.pop(owner, None)
                if model:
                    self.clients[owner] = model
                if len(self.clients) > 64:
                    self.clients.popitem(last=False)
        return self.settings(owner)

    @staticmethod
    def documents(db, owner):
        return dict(
            db.execute(
                "SELECT name,body FROM web_documents WHERE owner=? ORDER BY name",
                (owner,),
            )
        )

    def index(self, owner, files):
        if not files:
            self.indexes.pop(owner, None)
            return None
        with tempfile.TemporaryDirectory() as folder:
            for name, body in files.items():
                (Path(folder) / name).write_text(body, encoding="utf-8")
            catalog = Handbook(folder)
        if set(files) != {d.metadata["source"] for d in catalog.documents}:
            raise HTTPException(
                400, "资料未能解析，请检查内容和格式，每个文件至少需要 10 个有效字符。"
            )
        self.indexes[owner] = catalog
        if len(self.indexes) > 8:
            self.indexes.popitem(last=False)
        return catalog

    def lookup(self, store, owner, fallback):
        with self.lock:
            if owner in self.indexes:
                return self.indexes[owner]
            with store.connection() as db:
                files = self.documents(db, owner)
            return self.index(owner, files) or fallback

    def update(self, store, owner, name, raw=None):
        if not re.fullmatch(
            r"[\w][\w .()-]{0,95}\.(?:txt|md|json)", name, re.IGNORECASE
        ) or name.split(".")[0].upper() in {
            "CON",
            "AUX",
            "NUL",
            "PRN",
            *[f"{p}{i}" for p in ("COM", "LPT") for i in range(10)],
        }:
            raise HTTPException(400, "请使用简短文件名，支持 .md、.txt 和 .json。")
        with self.lock, store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            files = self.documents(db, owner)
            if raw is None:
                if name not in files:
                    raise HTTPException(404, "资料不存在。")
                files.pop(name)
                db.execute("DELETE FROM web_documents WHERE owner=? AND name=?", (owner, name))
            else:
                if len(raw) > 131072:
                    raise HTTPException(413, "单个文件不能超过 128 KiB。")
                try:
                    body = raw.decode("utf-8-sig").strip()
                except UnicodeError:
                    raise HTTPException(400, "请上传 UTF-8 编码的文件。") from None
                if len(body) < 10 or "\0" in body:
                    raise HTTPException(400, "请上传至少 10 个字符的有效文本。")
                if name.casefold() in {n.casefold() for n in files}:
                    raise HTTPException(409, "同名文件已存在，请先删除或改名。")
                files[name] = body
                if len(files) > 12 or sum(len(s.encode()) for s in files.values()) > 262144:
                    raise HTTPException(413, "每个工作区最多 12 个文件，合计 256 KiB。")
                db.execute("INSERT INTO web_documents VALUES(?,?,?)", (owner, name, body))
            self.index(owner, files)
            return {"files": list(files)}
