"""Cross-encoder reranking with Qwen3-Reranker, run locally.

Qwen3-Reranker is a causal language model asked whether a document meets a query; the score is
the probability of "yes" against "no" at the next token. The prompt template and the scoring
follow the model card (https://huggingface.co/Qwen/Qwen3-Reranker-0.6B). Needs the retrieval
extra (`uv sync --extra retrieval`).
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import cache
from typing import TYPE_CHECKING, Any, Protocol

from tieout.retrieval.dense import accelerator, release_memory, require_retrieval_extra

if TYPE_CHECKING:
    import torch

QWEN3_RERANKER = "Qwen/Qwen3-Reranker-0.6B"
RERANK_INSTRUCTION = (
    "Given a question about a company's SEC filing, judge whether the passage or table from the "
    "filing contains the information that answers it"
)
_PREFIX = (
    "<|im_start|>system\nJudge whether the Document meets the requirements based on the Query "
    'and the Instruct provided. Note that the answer can only be "yes" or "no".'
    "<|im_end|>\n<|im_start|>user\n"
)
_SUFFIX = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
# Chunks are at most ~4,000 characters (~1,100 tokens), so 2,048 tokens hold the prompt, the
# query and any chunk whole while keeping a batch's activations small.
MAX_TOKENS = 2048


class Reranker(Protocol):
    @property
    def name(self) -> str: ...

    def scores(self, query: str, texts: Sequence[str]) -> list[float]: ...


@cache
def _load(model_id: str) -> tuple[Any, Any, torch.device]:
    require_retrieval_extra()
    from transformers import AutoModelForCausalLM, AutoTokenizer  # noqa: PLC0415

    device, dtype = accelerator()
    tokenizer = AutoTokenizer.from_pretrained(model_id, padding_side="left")
    model = AutoModelForCausalLM.from_pretrained(model_id, dtype=dtype).to(device).eval()
    return tokenizer, model, device


class Qwen3Reranker:
    def __init__(self, model_id: str = QWEN3_RERANKER, *, batch_size: int = 8) -> None:
        self.model_id = model_id
        self.batch_size = batch_size

    @property
    def name(self) -> str:
        return self.model_id.rsplit("/", 1)[-1].lower()

    def scores(self, query: str, texts: Sequence[str]) -> list[float]:
        import torch  # noqa: PLC0415

        tokenizer, model, device = _load(self.model_id)
        prefix = tokenizer.encode(_PREFIX, add_special_tokens=False)
        suffix = tokenizer.encode(_SUFFIX, add_special_tokens=False)
        yes = tokenizer.convert_tokens_to_ids("yes")
        no = tokenizer.convert_tokens_to_ids("no")
        out: list[float] = []
        for start in range(0, len(texts), self.batch_size):
            pairs = [
                f"<Instruct>: {RERANK_INSTRUCTION}\n<Query>: {query}\n<Document>: {text}"
                for text in texts[start : start + self.batch_size]
            ]
            encoded = tokenizer(
                pairs,
                padding=False,
                truncation="longest_first",
                return_attention_mask=False,
                max_length=MAX_TOKENS - len(prefix) - len(suffix),
            )
            encoded["input_ids"] = [prefix + ids + suffix for ids in encoded["input_ids"]]
            batch = tokenizer.pad(encoded, padding=True, return_tensors="pt").to(device)
            with torch.no_grad():
                logits = model(**batch).logits[:, -1, :]
            pair = torch.stack([logits[:, no], logits[:, yes]], dim=1).float()
            out.extend(torch.nn.functional.log_softmax(pair, dim=1)[:, 1].exp().tolist())
        release_memory()
        return out
