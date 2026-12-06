"""Registrants that replaced another one, such as holding-company reorganizations.

After such a reorganization the ticker moves to a new CIK whose XBRL history starts at the
change, while every earlier filing stays under the old CIK. SEC's JSON APIs do not link the two,
so the known pairs are listed here, each with the successor's 8-K12B as its source. Lookups do
not switch CIKs on their own: a miss carries a hint naming the predecessor, so every value stays
attributed to the registrant that actually filed it.
"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict


class Succession(BaseModel):
    model_config = ConfigDict(frozen=True)

    successor_cik: int
    predecessor_cik: int
    predecessor_name: str
    effective: date
    source_url: str  # the successor's 8-K12B (successor issuer) filing

    def hint(self) -> str:
        return (
            f"This registrant succeeded {self.predecessor_name} (CIK {self.predecessor_cik}) on "
            f"{self.effective.isoformat()}. Filings and XBRL data from before then are under "
            f"CIK {self.predecessor_cik}: pass {self.predecessor_cik} instead of the ticker."
        )


SUCCESSIONS: dict[int, Succession] = {
    s.successor_cik: s
    for s in (
        Succession(
            successor_cik=2115436,  # ExxonMobil Holdings Corp, ticker XOM since 2026-07-01
            predecessor_cik=34088,
            predecessor_name="Exxon Mobil Corp",
            effective=date(2026, 7, 1),
            source_url=(
                "https://www.sec.gov/Archives/edgar/data/2115436/000119312526291990/"
                "d71068d8k12b.htm"
            ),
        ),
    )
}


def succession_hints(cik: int) -> list[str]:
    succession = SUCCESSIONS.get(cik)
    return [succession.hint()] if succession else []
