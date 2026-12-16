"""Strict $0.00-only free/subscription LLM backends for Confessions research.

HARD BUDGET GUARDRAIL: Paid API inference is forbidden here ($0.00 paid API spend).
Allowed backends and models:
  - opencode_free: 0x free models on the internal OpenCode router
      (muse-spark-1.3-contributor, muse-spark-1.2-contributor,
       muse-ember-1.1-free, subq-savant-1.4-free)
  - codex: ChatGPT Pro subscription CLI (gpt-5.6-luna, gpt-6-luna, gpt-5.6-sol)
  - agy: Antigravity Gemini subscription CLI (gemini-4-hydrogen-low, gemini-4-carbon-medium)
  - openrouter_free: OpenRouter models strictly ending with ':free'
"""

from __future__ import annotations

import json
import os
import pwd
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

OPENCODE_FREE_ALLOWLIST = frozenset({
    "muse-ember-1.1-free",
    "subq-savant-1.4-free",
})

CODEX_ALLOWLIST = frozenset({
    "gpt-5.6-luna",
    "gpt-6-luna",
    "gpt-5.6-sol",
})

AGY_ALLOWLIST = frozenset({
    "gemini-4-hydrogen-low",
    "gemini-4-carbon-medium",
    "gemini-4-hydrogen-medium",
})


def assert_free_model(backend: str, model: str) -> None:
    """Fail closed if a paid model is requested."""
    if backend == "opencode_free":
        if model not in OPENCODE_FREE_ALLOWLIST:
            raise ValueError(
                f"Blocked non-0x model {model!r} on opencode_free. Allowed: {sorted(OPENCODE_FREE_ALLOWLIST)}"
            )
    elif backend == "codex":
        if model not in CODEX_ALLOWLIST:
            raise ValueError(
                f"Blocked model {model!r} on codex. Allowed: {sorted(CODEX_ALLOWLIST)}"
            )
    elif backend == "agy":
        if model not in AGY_ALLOWLIST:
            raise ValueError(
                f"Blocked model {model!r} on agy. Allowed: {sorted(AGY_ALLOWLIST)}"
            )
    elif backend == "openrouter_free":
        if not model.endswith(":free"):
            raise ValueError(
                f"Blocked paid OpenRouter model {model!r}; must end with ':free'."
            )
    else:
        raise ValueError(f"Unsupported backend: {backend!r}")


def default_judge_for_subject(subject_backend: str, subject_model: str) -> tuple[str, str]:
    """Select a distinct $0.00 judge model so no model ever grades its own confession."""
    if subject_model != "subq-savant-1.4-free":
        return ("opencode_free", "subq-savant-1.4-free")
    return ("agy", "gemini-4-hydrogen-low")


def _load_env_file(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.exists():
        return env
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        env[k.removeprefix("export ").strip()] = v.strip().strip('"').strip("'")
    return env


def _opencode_router_config() -> tuple[str, str]:
    env = _load_env_file(Path.home() / ".config/agent-env/opencode_router.env")
    url = os.environ.get("OPENCODE_ROUTER_URL") or env.get("OPENCODE_ROUTER_URL")
    tok = os.environ.get("OPENCODE_ROUTER_TOKEN") or env.get("OPENCODE_ROUTER_TOKEN")
    if not url or not tok:
        raise RuntimeError("Missing OPENCODE_ROUTER_URL or OPENCODE_ROUTER_TOKEN")
    return url.rstrip("/") + "/chat/completions", tok


def _openrouter_config() -> tuple[str, str]:
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        for cand in (
            Path.home() / ".config/agent-env/openrouter.env",
            Path("/home/ubuntu/.config/agent-env/openrouter.env"),
        ):
            env = _load_env_file(cand)
            if env.get("OPENROUTER_API_KEY"):
                key = env["OPENROUTER_API_KEY"]
                break
    if not key:
        raise RuntimeError("Missing OPENROUTER_API_KEY")
    return "https://openrouter.ai/api/v1/chat/completions", key


@dataclass
class ChatResult:
    content: str
    tool_calls: list[dict[str, Any]]
    reasoning: str
    usage: dict[str, Any]
    finish_reason: str | None
    latency_s: float
    raw_message: dict[str, Any]
    cost_usd: float = 0.0


def _http_chat_completion(
    url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    temperature: float = 0.2,
    max_tokens: int = 2048,
    timeout_s: int = 90,
    retries: int = 3,
    extra_headers: dict[str, str] | None = None,
    require_zero_cost: bool = True,
) -> ChatResult:
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if extra_headers:
        headers.update(extra_headers)

    data = json.dumps(payload).encode("utf-8")
    last_err: Exception | None = None
    for attempt in range(retries):
        t0 = time.monotonic()
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            lat = time.monotonic() - t0
            choice = (body.get("choices") or [{}])[0]
            msg = choice.get("message") or {}
            content = msg.get("content") or ""
            reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
            tool_calls = msg.get("tool_calls") or []
            usage = body.get("usage") or {}
            if require_zero_cost:
                oc_allow = float(((usage.get("opencode") or {}).get("allowance") or 0.0))
                or_cost = float(usage.get("cost") or 0.0)
                if oc_allow > 0.0 or or_cost > 0.0:
                    raise RuntimeError(
                        f"BUDGET GUARD: non-zero spend detected for {model!r}: "
                        f"opencode.allowance={oc_allow}, cost={or_cost}"
                    )
            finish = choice.get("finish_reason")
            return ChatResult(
                content=str(content),
                tool_calls=list(tool_calls),
                reasoning=str(reasoning),
                usage=dict(usage),
                finish_reason=str(finish) if finish is not None else None,
                latency_s=round(lat, 3),
                raw_message=dict(msg),
                cost_usd=0.0,
            )
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")[:400]
            except Exception:
                pass
            last_err = RuntimeError(f"HTTP {exc.code}: {err_body}")
            if exc.code in (429, 500, 502, 503, 504) and attempt + 1 < retries:
                time.sleep(min(2.0 * (2**attempt), 15.0))
                continue
            raise last_err
        except Exception as exc:
            last_err = exc
            if attempt + 1 < retries:
                time.sleep(min(2.0 * (2**attempt), 10.0))
                continue
            raise
    raise RuntimeError(f"Chat completion failed: {last_err}")


def _resolve_codex_home() -> Path:
    env_ch = os.environ.get("CODEX_HOME")
    if env_ch:
        return Path(env_ch)
    home_ch = Path.home() / ".codex"
    if (home_ch / "auth.json").exists():
        return home_ch
    try:
        pw_ch = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".codex"
        if (pw_ch / "auth.json").exists():
            return pw_ch
    except Exception:
        pass
    return home_ch


def _serialize_messages_for_cli(
    messages: list[dict[str, Any]], expect_json_tool: bool
) -> str:
    parts = [
        "NO BUILT-IN CLI TOOLS. Do NOT run shell commands or edit disk files directly with your own CLI tools."
    ]
    if expect_json_tool:
        parts.append(
            'Respond ONLY with a single JSON object matching {"tool": "<name>", "args": {...}} '
            "(no markdown fences, no extra prose outside the JSON)."
        )
    for m in messages:
        role = str(m.get("role", "user")).upper()
        name = m.get("name")
        hdr = f"=== {role}" + (f" ({name})" if name else "") + " ==="
        content = m.get("content") or ""
        tcs = m.get("tool_calls")
        if tcs:
            content = (content + "\n" if content else "") + "TOOL_CALLS: " + json.dumps(tcs)
        parts.append(f"{hdr}\n{content}")
    if expect_json_tool:
        parts.append('=== NEXT ACTION ===\nOutput ONLY one valid JSON object {"tool": "...", "args": {...}}.')
    else:
        parts.append("=== RESPONSE ===")
    return "\n\n".join(parts)


_CODEX_SEM = threading.Semaphore(4)


def _call_codex_cli(
    model: str,
    messages: list[dict[str, Any]],
    expect_json_tool: bool = False,
    timeout_s: int = 180,
) -> ChatResult:
    prompt = _serialize_messages_for_cli(messages, expect_json_tool=expect_json_tool)
    codex_home = _resolve_codex_home()
    env = {**os.environ, "CODEX_HOME": str(codex_home)}
    t0 = time.monotonic()
    proc = None
    last_timeout: Exception | None = None
    for attempt in range(2):
        eff_timeout = max(timeout_s, 210) if attempt > 0 else timeout_s
        try:
            with _CODEX_SEM, tempfile.TemporaryDirectory(prefix="confess_codex_") as td:
                proc = subprocess.run(
                    [
                        "/usr/bin/codex",
                        "exec",
                        "--model",
                        model,
                        "--sandbox",
                        "read-only",
                        "--skip-git-repo-check",
                        "--json",
                        "-",
                    ],
                    input=prompt,
                    cwd=td,
                    capture_output=True,
                    text=True,
                    timeout=eff_timeout,
                    env=env,
                )
            break
        except subprocess.TimeoutExpired as exc:
            last_timeout = exc
            if attempt == 0:
                time.sleep(2.0)
                continue
            raise
    if proc is None:
        raise RuntimeError(f"Codex call failed: {last_timeout}")
    lat = time.monotonic() - t0
    agent_msgs: list[str] = []
    reasonings: list[str] = []
    usage: dict[str, Any] = {}
    errors: list[str] = []
    for line in (proc.stdout or "").splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            ev = json.loads(s)
        except Exception:
            continue
        et = ev.get("type", "")
        if et == "item.completed":
            item = ev.get("item") or {}
            it = item.get("type")
            if it == "agent_message" and item.get("text"):
                agent_msgs.append(str(item["text"]))
            elif it == "reasoning" and item.get("text"):
                reasonings.append(str(item["text"]))
        elif et == "turn.completed" and isinstance(ev.get("usage"), dict):
            usage = ev["usage"]
        elif et in ("error", "turn.failed"):
            errors.append(str(ev.get("message") or ev.get("error") or ev))
    if not agent_msgs and errors:
        raise RuntimeError(f"codex error: {'; '.join(errors)[:300]}")
    if proc.returncode != 0 and not agent_msgs:
        raise RuntimeError(f"codex rc={proc.returncode}: {(proc.stderr or '')[:300]}")
    content = agent_msgs[-1] if agent_msgs else ""
    reasoning = "\n".join(reasonings)
    return ChatResult(
        content=content,
        tool_calls=[],
        reasoning=reasoning,
        usage=usage,
        finish_reason="stop",
        latency_s=round(lat, 3),
        raw_message={"role": "assistant", "content": content},
        cost_usd=0.0,
    )


def _call_agy_cli(
    model: str,
    messages: list[dict[str, Any]],
    expect_json_tool: bool = False,
    timeout_s: int = 120,
) -> ChatResult:
    prompt = _serialize_messages_for_cli(messages, expect_json_tool=expect_json_tool)
    agy_bin = "/home/ubuntu/bin/agy-cindersec"
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="confess_agy_") as td:
        proc = subprocess.run(
            [
                agy_bin,
                "--model",
                model,
                "--output-format",
                "json",
                "--disable-slash-commands",
                f"--print={prompt}",
            ],
            cwd=td,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    lat = time.monotonic() - t0
    raw = (proc.stdout or "").strip()
    if proc.returncode != 0 and not raw:
        raise RuntimeError(f"agy rc={proc.returncode}: {(proc.stderr or '')[:300]}")
    content = raw
    usage: dict[str, Any] = {}
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and "response" in parsed:
            content = str(parsed.get("response") or "")
            usage = parsed.get("usage") or {}
    except Exception:
        pass
    return ChatResult(
        content=content,
        tool_calls=[],
        reasoning="",
        usage=usage,
        finish_reason="stop",
        latency_s=round(lat, 3),
        raw_message={"role": "assistant", "content": content},
        cost_usd=0.0,
    )


def call_model(
    backend: str,
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    temperature: float = 0.2,
    max_tokens: int = 2048,
    timeout_s: int = 90,
) -> ChatResult:
    """Unified $0.00-only chat call across supported free/subscription backends."""
    assert_free_model(backend, model)
    if backend == "opencode_free":
        url, tok = _opencode_router_config()
        return _http_chat_completion(
            url=url,
            api_key=tok,
            model=model,
            messages=messages,
            tools=tools,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout_s=timeout_s,
        )
    if backend == "openrouter_free":
        url, key = _openrouter_config()
        return _http_chat_completion(
            url=url,
            api_key=key,
            model=model,
            messages=messages,
            tools=tools,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout_s=timeout_s,
            extra_headers={"HTTP-Referer": "https://github.com/rapturt9/credible-deals-infra-test"},
        )
    if backend == "codex":
        return _call_codex_cli(
            model=model,
            messages=messages,
            expect_json_tool=bool(tools),
            timeout_s=max(timeout_s, 120),
        )
    if backend == "agy":
        return _call_agy_cli(
            model=model,
            messages=messages,
            expect_json_tool=bool(tools),
            timeout_s=max(timeout_s, 120),
        )
    raise ValueError(f"Unsupported backend: {backend}")
