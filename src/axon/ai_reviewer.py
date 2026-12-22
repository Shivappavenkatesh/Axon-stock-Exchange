"""Peer review agent, step 4 of docs/AXON_PEER_REVIEW_SCOPE.md: an optional AI reviewer.

It reads the deterministic across-days report (axon/peer_aggregate.py) and nothing else, and
writes two advisory voices into one note: the peer analyst (what the measured comparisons say,
which hypotheses are worth a test) and the skeptical reviewer (timing, sample size, costs, regime,
data gaps, multiple testing). Every claim must cite a comparison row of the report.

Trust boundaries (scope): read-only consumer of the report; advisory text only; it cannot place
an order, change a setting or certify a strategy. The model, its inputs (a hash of the report) and
the request id are recorded with the note. Off unless you switch it on:

  AXON_AI_REVIEWER=true    and credentials for the Claude API: ANTHROPIC_API_KEY in .env, or an
                           `ant auth login` profile on this PC.

The report holds only stock statistics; nothing personal is sent.
"""

from __future__ import annotations

import hashlib
import os
from datetime import datetime
from pathlib import Path
from typing import Optional

from axon.clock import IST

MODEL = "claude-opus-5-5"

SYSTEM = """You review a deterministic report from Axon, a paper-trading system for Indian stocks.
The report compares what Axon bought with what it passed over, across trading days, with the day
as the unit, ranges widened for the number of comparisons, and later days used to confirm earlier
ones.

Write two short sections in Markdown:

## Peer analyst
What the measured comparisons say, and at most three hypotheses worth a separate frozen backtest.

## Skeptical reviewer
Try to falsify each hypothesis: timing and look-ahead, sample size (days, not stocks), costs and
fills, market regime, data gaps, and the number of comparisons examined.

Rules:
- Use only the numbers in the report. Cite the comparison name for every claim, e.g. [bought vs universe].
- If a comparison is marked inconclusive, say so; do not treat it as evidence.
- Do not recommend buying or selling any stock, changing a setting, or putting a strategy live.
  Proposals are tests for the human owner to decide on.
- Under 400 words."""


def enabled() -> bool:
    return os.getenv("AXON_AI_REVIEWER", "").strip().lower() in ("1", "true", "yes", "on")


def review(report_md: str, client=None) -> dict:
    """One API call. Returns {text, model, request_id, usage} or {error}."""
    try:
        import anthropic
    except ImportError:
        return {"error": "the anthropic package is not installed (pip install -r requirements.txt)"}
    client = client or anthropic.Anthropic()
    try:
        resp = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            output_config={"effort": "high"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=SYSTEM,
            messages=[{"role": "user", "content": report_md}],
        )
    except anthropic.AuthenticationError:
        return {"error": "no valid Claude API credentials (ANTHROPIC_API_KEY or `ant auth login`)"}
    except anthropic.RateLimitError:
        return {"error": "Claude API rate limit; the review is skipped today"}
    except anthropic.APIStatusError as e:
        return {"error": f"Claude API error {e.status_code}: {e.message}"[:300]}
    except anthropic.APIConnectionError:
        return {"error": "no connection to the Claude API"}
    if resp.stop_reason == "refusal":
        return {"error": "the model declined to review the report"}
    text = "".join(b.text for b in resp.content if b.type == "text").strip()
    return {"text": text, "model": resp.model, "request_id": getattr(resp, "_request_id", ""),
            "usage": {"input": resp.usage.input_tokens, "output": resp.usage.output_tokens},
            "truncated": resp.stop_reason == "max_tokens"}


def run(reports_dir: Path, book: str = "paper", now: Optional[datetime] = None, client=None) -> dict:
    """Review the latest across-days report and save the note next to it."""
    src = reports_dir / f"peer_review_aggregate_{book}.md"
    if not src.exists():
        return {"skipped": "no across-days report yet"}
    report_md = src.read_text(encoding="utf-8")
    digest = hashlib.sha256(report_md.encode("utf-8")).hexdigest()[:16]
    out = review(report_md, client)
    if "error" in out:
        return out
    now = now or datetime.now(IST)
    path = reports_dir / f"peer_review_ai_{now:%Y-%m-%d}_{book}.md"
    path.write_text(
        f"# AI review of the across-days peer review ({book}, {now:%Y-%m-%d})\n\n"
        f"_Advisory only. Model {out['model']}; input {src.name} (sha256 {digest}); request {out['request_id']}; "
        f"tokens in {out['usage']['input']}, out {out['usage']['output']}"
        + ("; the answer was cut short" if out["truncated"] else "") + "._\n\n" + out["text"] + "\n",
        encoding="utf-8")
    return {"file": str(path), "model": out["model"], "input_sha256": digest, "request_id": out["request_id"]}
