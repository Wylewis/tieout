"""Build TieOut-XBRL (evals/data/tieout_xbrl) from SEC companyfacts and lock its test split.

    uv run python scripts/build_xbrl_set.py            # needs SEC_USER_AGENT in .env
    uv run python scripts/build_xbrl_set.py --check    # rebuild in memory, compare, write nothing

Rebuilding changes the test split only if SEC's data changed; a rebuild that changes it must be
recorded in docs/STATE.md, since results on the old split no longer compare.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter

import anyio

from tieout.config import get_settings
from tieout.evals.xbrl_set import (
    COMPANIES,
    DATA_DIR,
    CompanyData,
    build_items,
    end_dates_ok,
    load_company,
    read_items,
    write_items,
)
from tieout.sec.client import SecClient
from tieout.sec.edgar import EdgarApi


async def load_all() -> dict[str, CompanyData]:
    out: dict[str, CompanyData] = {}
    async with SecClient(get_settings()) as client:
        api = EdgarApi(client)
        for ticker in COMPANIES:
            c = await load_company(api, ticker)
            years = sorted(c.year_ends)
            print(
                f"{ticker:6} fiscal years {years[0]}-{years[-1]} ({len(years)}), "
                f"{len(c.values)} values, absent: {', '.join(sorted(c.absent)) or '-'}; "
                f"dropped: {dict(c.dropped) or '-'}"
                + ("" if end_dates_ok(c) else "  !! fiscal year ends out of order"),
                flush=True,
            )
            out[ticker] = c
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    companies = anyio.run(load_all)
    bad = [t for t, c in companies.items() if not end_dates_ok(c)]
    if bad:
        sys.exit(f"fiscal years out of order for {bad}: fix the rules before building")
    items = build_items(companies)
    for split, rows in items.items():
        kinds = Counter(r.kind for r in rows if r.lang == "en")
        unanswerable = sum(not r.answerable for r in rows) // 2
        print(
            f"{split}: {len(rows) // 2} questions x 2 languages, {unanswerable} to abstain on; "
            f"{dict(sorted(kinds.items()))}"
        )
    if args.check:
        same = all(
            [r.model_dump(mode="json") for r in read_items(split)]
            == [r.model_dump(mode="json") for r in rows]
            for split, rows in items.items()
        )
        print("same as the committed set" if same else "DIFFERENT from the committed set")
        sys.exit(0 if same else 1)
    write_items(items)
    print(f"wrote {DATA_DIR}/dev.jsonl, test.jsonl and test.sha256")
    sample = next(r for r in items["dev"] if r.kind == "growth")
    print(json.dumps(sample.model_dump(mode="json"), indent=1, ensure_ascii=False)[:1500])


if __name__ == "__main__":
    main()
