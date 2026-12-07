"""Pure per-session policy evaluation, Venice 402 classification, and linear-chain hashing."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .config import DEFAULT_RULES, ChatRules, GatewayConfig, PriceSheet
from .crypto import canonical_json_bytes, sha256_hex

ROUTE_KINDS = {"openai_chat"}
OUTPUT_LIMIT_KEYS = ("max_completion_tokens", "max_tokens")
MEDIA_PARTS = {"image_url", "input_audio", "file"}

# Venice HTTP 402 error codes that map to waiting_for_allowance (not infra failure).
VENICE_ALLOWANCE_402_CODES = frozenset(
    {
        "INSUFFICIENT_BALANCE",
        "API_KEY_DIEM_SPEND_LIMIT_EXCEEDED",
        "API_KEY_USD_SPEND_LIMIT_EXCEEDED",
    }
)


class PolicyError(ValueError):
    """Raised when a session registration policy cannot be enforced."""


@dataclass(frozen=True)
class Route:
    name: str
    kind: str
    methods: tuple[str, ...]
    path: str
    upstream: str
    models: tuple[str, ...] = ()
    max_output_tokens: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "methods": list(self.methods),
            "path": self.path,
            "upstream": self.upstream,
            "models": list(self.models),
            "max_output_tokens": self.max_output_tokens,
        }


@dataclass(frozen=True)
class Budget:
    batch: str
    max_total_tokens: int | None = None
    max_cost_usd: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch": self.batch,
            "max_total_tokens": self.max_total_tokens,
            "max_cost_usd": self.max_cost_usd,
        }


@dataclass(frozen=True)
class Policy:
    allowed_hosts: tuple[str, ...]
    routes: tuple[Route, ...]
    budget: Budget | None = None
    linear_chain: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed_hosts": list(self.allowed_hosts),
            "routes": [r.to_dict() for r in self.routes],
            "budget": self.budget.to_dict() if self.budget else None,
            "linear_chain": self.linear_chain,
        }


@dataclass(frozen=True)
class Decision:
    allowed: bool
    status: int = 200
    code: str | None = None
    message: str = ""
    route: Route | None = None
    model: str | None = None
    stream: bool | None = None
    est_prompt_tokens: int = 0
    est_output_tokens: int = 0
    est_total_tokens: int = 0
    est_cost_usd: float = 0.0
    parsed_request: dict[str, Any] | None = None


def _positive_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v > 0


def _positive_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0


def parse_policy(data: Mapping[str, Any], config: GatewayConfig) -> Policy:
    """Validate and parse a session policy against gateway configuration."""
    if not isinstance(data, Mapping):
        raise PolicyError("policy must be an object")

    hosts = data.get("allowed_hosts")
    if not isinstance(hosts, list) or not hosts or not all(isinstance(h, str) and h for h in hosts):
        raise PolicyError("policy.allowed_hosts must be a non-empty list of host strings")
    if config.self_hosts:
        bypass = [h for h in hosts if h not in config.self_hosts]
        if bypass:
            raise PolicyError(
                f"policy.allowed_hosts lets the sandbox reach {bypass} without the gateway "
                f"(gateway addresses: {list(config.self_hosts)})"
            )

    routes: list[Route] = []
    for i, r in enumerate(data.get("routes") or []):
        where = f"policy.routes[{i}]"
        if not isinstance(r, Mapping):
            raise PolicyError(f"{where} must be an object")
        if r.get("kind") not in ROUTE_KINDS:
            raise PolicyError(f"{where}.kind must be one of {sorted(ROUTE_KINDS)}")
        if r.get("upstream") not in config.upstreams:
            raise PolicyError(f"{where}.upstream {r.get('upstream')!r} is not configured")
        if not isinstance(r.get("path"), str) or not r["path"].startswith("/"):
            raise PolicyError(f"{where}.path must be an absolute path")
        models = r.get("models")
        if not isinstance(models, list) or not models or not all(isinstance(m, str) and m for m in models):
            raise PolicyError(f"{where}.models must list pinned model id(s)")
        methods = r.get("methods") or ["POST"]
        max_out = r.get("max_output_tokens")
        if max_out is not None and not _positive_int(max_out):
            raise PolicyError(f"{where}.max_output_tokens must be a positive integer")
        routes.append(
            Route(
                name=str(r.get("name") or r["path"]),
                kind=str(r["kind"]),
                methods=tuple(str(m).upper() for m in methods),
                path=str(r["path"]),
                upstream=str(r["upstream"]),
                models=tuple(models),
                max_output_tokens=max_out,
            )
        )
    if not routes:
        raise PolicyError("policy.routes must contain at least one route")

    budget: Budget | None = None
    if data.get("budget") is not None:
        b = data["budget"]
        if not isinstance(b, Mapping) or not isinstance(b.get("batch"), str) or not b["batch"]:
            raise PolicyError("policy.budget needs a non-empty 'batch' string")
        max_tok = b.get("max_total_tokens")
        max_usd = b.get("max_cost_usd")
        if max_tok is None and max_usd is None:
            raise PolicyError("policy.budget needs max_total_tokens and/or max_cost_usd")
        if max_tok is not None and not _positive_int(max_tok):
            raise PolicyError("policy.budget.max_total_tokens must be a positive integer")
        if max_usd is not None and not _positive_number(max_usd):
            raise PolicyError("policy.budget.max_cost_usd must be a positive number")
        budget = Budget(
            batch=b["batch"],
            max_total_tokens=max_tok,
            max_cost_usd=float(max_usd) if max_usd is not None else None,
        )

    linear_chain = data.get("linear_chain")
    if linear_chain is not None and not isinstance(linear_chain, bool):
        raise PolicyError("policy.linear_chain must be a boolean if provided")

    return Policy(
        allowed_hosts=tuple(hosts),
        routes=tuple(routes),
        budget=budget,
        linear_chain=linear_chain,
    )


class DuplicateKeyError(ValueError):
    pass


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    seen: dict[str, Any] = {}
    for k, v in pairs:
        if k in seen:
            raise DuplicateKeyError(k)
        seen[k] = v
    return seen


def parse_body(body: bytes) -> dict[str, Any] | str:
    """Parse JSON request object, rejecting duplicate keys anywhere in the payload."""
    try:
        req = json.loads(body, object_pairs_hook=_no_duplicates)
    except DuplicateKeyError as e:
        return f"duplicate key {e.args[0]!r} in body"
    except (ValueError, UnicodeDecodeError):
        return "body must be a JSON object"
    return req if isinstance(req, dict) else "body must be a JSON object"


def output_limit(req: Mapping[str, Any], cap: int) -> int:
    return min([req[k] for k in OUTPUT_LIMIT_KEYS if k in req] + [cap])


def _content_part_problem(part: Any) -> str | None:
    if not isinstance(part, dict) or part.get("type") == "text":
        return None
    kind = part.get("type")
    if kind not in MEDIA_PARTS:
        return f"content part type {kind!r}"
    if kind == "image_url":
        img = part.get("image_url")
        url = img.get("url") if isinstance(img, dict) else None
        if not (isinstance(url, str) and url.startswith("data:")):
            return "image_url that is not a data: URL"
    if kind == "file":
        f = part.get("file") if isinstance(part.get("file"), dict) else {}
        data = f.get("file_data")
        if "file_id" in f or not (isinstance(data, str) and "://" not in data[:16]):
            return "file part without inline file_data"
    return None


def content_problem(messages: Any) -> str | None:
    for m in messages if isinstance(messages, list) else []:
        content = m.get("content") if isinstance(m, dict) else None
        for part in content if isinstance(content, list) else []:
            problem = _content_part_problem(part)
            if problem:
                return problem
    return None


def _deny(status: int, code: str, message: str, **kw: Any) -> Decision:
    return Decision(allowed=False, status=status, code=code, message=message, **kw)


UNKNOWN_SESSION = _deny(401, "membench_unknown_session", "no active session for this token")


def evaluate_request(
    policy: Policy | None,
    method: str,
    path: str,
    body: bytes,
    *,
    rules: ChatRules = DEFAULT_RULES,
    price_sheet: PriceSheet | None = None,
) -> Decision:
    """Stateless policy check (excludes atomic store-side budget/chain checks)."""
    if policy is None:
        return UNKNOWN_SESSION

    route = next((r for r in policy.routes if r.path == path and method.upper() in r.methods), None)
    if route is None:
        return _deny(403, "membench_route_denied", f"{method} {path} is not a route of this session")

    req = parse_body(body)
    if isinstance(req, str):
        return _deny(400, "membench_bad_request", req, route=route)

    model = req.get("model")
    stream = bool(req.get("stream", False))
    ctx: dict[str, Any] = {
        "route": route,
        "model": model if isinstance(model, str) else None,
        "stream": stream,
        "parsed_request": req,
    }

    if model not in route.models:
        return _deny(403, "membench_model_denied", f"model {model!r} is not pinned for this session", **ctx)

    extra = sorted(set(req) - rules.allowed_params())
    if extra:
        return _deny(403, "membench_param_denied", f"request parameter(s) not allowed: {extra}", **ctx)

    cap = route.max_output_tokens or rules.max_output_tokens
    for key in OUTPUT_LIMIT_KEYS:
        if key in req and not _positive_int(req[key]):
            return _deny(400, "membench_bad_request", f"{key} must be a positive integer", **ctx)
        if key in req and req[key] > cap:
            return _deny(
                403,
                "membench_param_denied",
                f"{key}={req[key]} is above this route's maximum {cap}",
                **ctx,
            )

    problem = content_problem(req.get("messages"))
    if problem:
        return _deny(
            403,
            "membench_param_denied",
            f"messages contain a {problem}; only inline data is allowed",
            **ctx,
        )

    tools = req.get("tools") or []
    foreign = [
        t.get("type") if isinstance(t, dict) else t
        for t in tools
        if not (isinstance(t, dict) and t.get("type") == "function")
    ]
    if foreign:
        return _deny(403, "membench_tool_denied", f"provider-side tools are not allowed: {foreign}", **ctx)

    if (
        policy.budget is not None
        and stream
        and rules.require_stream_usage
        and not (req.get("stream_options") or {}).get("include_usage")
    ):
        return _deny(
            400,
            "membench_usage_required",
            "a budgeted streaming request must set stream_options.include_usage",
            **ctx,
        )

    est_prompt = max(1, len(body) // 4)
    est_output = output_limit(req, cap)
    est_total = est_prompt + est_output
    est_usd = 0.0
    if price_sheet is not None and isinstance(model, str):
        mp = price_sheet.price_for(model)
        if mp is not None:
            est_usd = mp.estimate_max_usd(est_prompt, est_output)

    return Decision(
        allowed=True,
        est_prompt_tokens=est_prompt,
        est_output_tokens=est_output,
        est_total_tokens=est_total,
        est_cost_usd=est_usd,
        **ctx,
    )


def classify_upstream_error(status: int, body: bytes) -> tuple[str | None, str | None]:
    """Classify upstream error responses, mapping Venice 402s to allowance exhaustion.

    Returns (violation_code, upstream_error_code).
    """
    upstream_code: str | None = None
    try:
        obj = json.loads(body)
        if isinstance(obj, dict):
            err = obj.get("error")
            if isinstance(err, dict):
                raw_code = err.get("code") or err.get("type")
                if isinstance(raw_code, str):
                    upstream_code = raw_code
            elif isinstance(obj.get("code"), str):
                upstream_code = obj["code"]
    except (ValueError, UnicodeDecodeError):
        pass

    if status == 402 or (upstream_code in VENICE_ALLOWANCE_402_CODES):
        return "membench_allowance_exhausted", upstream_code
    return None, upstream_code


def canonicalize_message(msg: Mapping[str, Any]) -> dict[str, Any]:
    """Extract stable fields of a chat message for linear conversation chain hashing."""
    out: dict[str, Any] = {"role": msg.get("role")}
    if "content" in msg and msg["content"] is not None:
        out["content"] = msg["content"]
    if msg.get("tool_calls"):
        norm_calls = []
        for tc in msg["tool_calls"]:
            if isinstance(tc, Mapping):
                fn = tc.get("function") if isinstance(tc.get("function"), Mapping) else {}
                norm_calls.append(
                    {
                        "id": tc.get("id", ""),
                        "type": tc.get("type", "function"),
                        "function": {
                            "name": fn.get("name", ""),
                            "arguments": fn.get("arguments", ""),
                        },
                    }
                )
        out["tool_calls"] = norm_calls
    if "tool_call_id" in msg and msg["tool_call_id"] is not None:
        out["tool_call_id"] = msg["tool_call_id"]
    if "name" in msg and msg["name"] is not None:
        out["name"] = msg["name"]
    return out


def hash_messages(messages: list[Mapping[str, Any]]) -> str:
    return sha256_hex(canonical_json_bytes([canonicalize_message(m) for m in messages]))
