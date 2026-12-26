"""Synthetic filing documents with the quirks of real EDGAR HTML.

Small on purpose: each quirk the parser handles appears once, so a failing test points at it.
Real filings are covered by the offline fixtures built from SEC data.
"""

from __future__ import annotations

NS = " ".join(
    [
        'xmlns="http://www.w3.org/1999/xhtml"',
        'xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"',
        'xmlns:ixt="http://www.xbrl.org/inlineXBRL/transformation/2020-02-12"',
        'xmlns:ixt-sec="http://www.sec.gov/inlineXBRL/transformation/2015-08-31"',
        'xmlns:xbrli="http://www.xbrl.org/2003/instance"',
        'xmlns:xbrldi="http://xbrl.org/2006/xbrldi"',
        'xmlns:iso4217="http://www.xbrl.org/2003/iso4217"',
        'xmlns:us-gaap="http://fasb.org/us-gaap/2024"',
        'xmlns:dei="http://xbrl.sec.gov/dei/2024"',
        'xmlns:srt="http://fasb.org/srt/2024"',
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"',
    ]
)
ENTITY = (
    '<xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0000320193'
    "</xbrli:identifier>{segment}</xbrli:entity>"
)


def _context(cid: str, period: str, segment: str = "") -> str:
    entity = ENTITY.format(segment=segment)
    return (
        f'<xbrli:context id="{cid}">{entity}<xbrli:period>{period}</xbrli:period></xbrli:context>'
    )


def _duration(start: str, end: str) -> str:
    return f"<xbrli:startDate>{start}</xbrli:startDate><xbrli:endDate>{end}</xbrli:endDate>"


PRODUCTS = (
    "<xbrli:segment>"
    '<xbrldi:explicitMember dimension="srt:ProductOrServiceAxis">us-gaap:ProductMember'
    "</xbrldi:explicitMember></xbrli:segment>"
)
HEADER = f"""<div style="display:none"><ix:header>
<ix:hidden>
<ix:nonNumeric name="dei:DocumentType" contextRef="FY24">10-K</ix:nonNumeric>
<ix:nonNumeric name="dei:EntityRegistrantName" contextRef="FY24">Example Corp</ix:nonNumeric>
<ix:nonFraction id="hidden-shares" name="dei:EntityCommonStockSharesOutstanding"
  contextRef="I1018" unitRef="shares" decimals="0" format="ixt:num-dot-decimal"
  >15,115,823,000</ix:nonFraction>
</ix:hidden>
<ix:resources>
{_context("FY24", _duration("2023-10-01", "2024-09-28"))}
{_context("FY23", _duration("2022-09-25", "2023-09-30"))}
{_context("I1018", "<xbrli:instant>2024-10-18</xbrli:instant>")}
{_context("FY24-products", _duration("2023-10-01", "2024-09-28"), PRODUCTS)}
<xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
<xbrli:unit id="shares"><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unit>
<xbrli:unit id="usdPerShare"><xbrli:divide>
<xbrli:unitNumerator><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unitNumerator>
<xbrli:unitDenominator><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unitDenominator>
</xbrli:divide></xbrli:unit>
</ix:resources>
</ix:header></div>"""

SALES = "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax"
LOREM = (
    "The Company designs, manufactures and markets devices and accessories, and sells a "
    "variety of related services. Its fiscal year is the 52- or 53-week period that ends on "
    "the last Saturday of September. "
)


def _usd(fid: str, concept: str, ctx: str, shown: str, **attrs: str) -> str:
    merged = {"decimals": "-6", "scale": "6", "format": "ixt:num-dot-decimal", **attrs}
    extra = " ".join(f'{k}="{v}"' for k, v in merged.items())
    return (
        f'<ix:nonFraction id="{fid}" name="{concept}" contextRef="{ctx}" unitRef="usd" '
        f"{extra}>{shown}</ix:nonFraction>"
    )


def _page_break(n: int) -> str:
    return (
        f'<div style="text-align:center">{n}</div>'
        f"<div>Example Corp. | 2024 Form 10-K | {n}</div>"
        '<hr style="page-break-after:always"/>'
        '<div><a href="#toc">Table of Contents</a></div>'
    )


STATEMENT = f"""
<div>CONSOLIDATED STATEMENTS OF OPERATIONS</div>
<div>(In millions, except number of shares, which are reflected in thousands, and per-share
amounts)</div>
<table>
<tr><td></td><td colspan="3">Years ended</td></tr>
<tr><td></td><td>September 28, 2024</td><td></td><td>September 30, 2023</td></tr>
<tr><td>Total net sales</td><td>$</td><td>{_usd("sales24", SALES, "FY24", "391,035")}</td>
  <td></td><td>$</td><td>{_usd("sales23", SALES, "FY23", "383,285")}</td></tr>
<tr><td>Products | hardware</td><td>{_usd("products24", SALES, "FY24-products", "294,866")}</td>
  <td>298,085</td></tr>
<tr><td>Other income/(expense), net</td>
  <td>(</td><td>{_usd("other24", "us-gaap:NonoperatingIncomeExpense", "FY24", "269", sign="-")}</td>
  <td>)</td><td>(</td><td>565</td><td>)</td></tr>
<tr><td>Restructuring</td><td><ix:nonFraction id="restr24" name="us-gaap:RestructuringCharges"
  contextRef="FY24" unitRef="usd" decimals="-6" scale="6" format="ixt:fixed-zero"
  >&#8212;</ix:nonFraction></td><td>&#8212;</td></tr>
<tr><td>Diluted earnings per share</td><td>$</td><td><ix:nonFraction id="eps24"
  name="us-gaap:EarningsPerShareDiluted" contextRef="FY24" unitRef="usdPerShare" decimals="2"
  format="ixt:num-dot-decimal">6.08</ix:nonFraction></td><td>$</td><td>6.13</td></tr>
<tr><td>Effective tax rate</td><td>24.1</td><td>%</td><td>14.7</td><td>%</td></tr>
<tr><td>European format</td><td><ix:nonFraction id="comma" name="us-gaap:OtherAssets"
  contextRef="FY24" unitRef="usd" decimals="1" format="ixt:num-comma-decimal"
  >1.234,5</ix:nonFraction></td><td>0</td></tr>
<tr><td>Not reported</td><td><ix:nonFraction id="nil" name="us-gaap:OtherLiabilities"
  contextRef="FY24" unitRef="usd" xsi:nil="true"/></td><td>1</td></tr>
</table>"""


MDA_SALES = _usd("mda-sales", SALES, "FY24", "391.0", scale="9", decimals="-8")


# Amazon's layout: "Item 10." alone on its line, the title on the next. Five or more of these
# look like a repeated page artifact ("Item ##.") and must still be kept.
PART_III = "\n".join(
    f"<div>Item {n}.</div><div>{title}</div><p>Incorporated by reference to the proxy.</p>"
    for n, title in (
        (10, "Directors, Executive Officers and Corporate Governance"),
        (11, "Executive Compensation"),
        (12, "Security Ownership of Certain Beneficial Owners and Management"),
        (13, "Certain Relationships and Related Transactions, and Director Independence"),
        (14, "Principal Accountant Fees and Services"),
    )
)


def ten_k(*, risk_paragraphs: int = 3) -> bytes:
    risks = "".join(f"<p>Risk {i}. {LOREM * 3}</p>" for i in range(risk_paragraphs))
    body = f"""
<div><span style="font-weight:bold">UNITED STATES SECURITIES AND EXCHANGE COMMISSION</span></div>
<div>FORM 10-K</div>
<div id="toc">TABLE OF CONTENTS</div>
<div>Item 1. Business 1</div>
<div>Item 1A. Risk Factors 5</div>
<div>Item 7. Management&#8217;s Discussion and Analysis 20</div>
<div>Item 8. Financial Statements and Supplementary Data 28</div>
<div>Item 15. Exhibit and Financial Statement Schedules</div>
{_page_break(1)}
<div>PART I</div>
<div><b>Item 1.</b>&#160;&#160;&#160;&#160;<b>Business</b></div>
<p>{LOREM * 4}</p>
{_page_break(2)}
<div>Item 1A. Risk Factors</div>
{risks}
{_page_break(3)}
<div>PART II</div>
<table><tr><td>Item 7.</td>
<td>Management&#8217;s Discussion and Analysis of Financial Condition and Results of
Operations</td></tr></table>
<p>Total net sales increased 2% to ${MDA_SALES}
billion during 2024. The Company reports <ix:nonFraction id="segments"
name="us-gaap:NumberOfReportableSegments" contextRef="FY24" unitRef="segment" decimals="INF"
format="ixt-sec:numwordsen">five</ix:nonFraction> reportable segments.</p>
{_page_break(4)}
<div>Item 8. Financial Statements and Supplementary Data</div>
{STATEMENT}
{_page_break(5)}
<div>Part III</div>
<p>Certain information required by Part III is incorporated by reference from the proxy.</p>
{PART_III}
<div>PART IV</div>
<div>ITEM 15.</div><div>EXHIBIT AND FINANCIAL STATEMENT SCHEDULES</div>
<p>(a) Documents filed as part of this report: the financial statements listed in Item 8.</p>
{_page_break(6)}
<div>SIGNATURES</div>
<p>Pursuant to the requirements of Section 13 or 15(d) of the Securities Exchange Act of 1934.</p>
"""
    return f'<?xml version="1.0" encoding="utf-8"?>\n<html {NS}><head><title>10-K</title></head><body>{HEADER}{body}</body></html>'.encode()  # noqa: E501


def ten_q() -> bytes:
    body = f"""
<div>PART I &#8212; FINANCIAL INFORMATION</div>
<div>Item 1. Financial Statements</div><p>{LOREM}</p>
<div>Item 2. Management&#8217;s Discussion and Analysis</div><p>Quarterly MD&amp;A. {LOREM}</p>
<div>Item 4. Controls and Procedures</div><p>{LOREM}</p>
<div>PART II &#8212; OTHER INFORMATION</div>
<div>Item 1. Legal Proceedings</div><p>Legal text. {LOREM}</p>
<div>Item 1A. Risk Factors</div><p>Quarterly risk factors. {LOREM}</p>
<div>Part II, Item 6. Exhibits</div><p>31.1 Certification.</p>
"""
    return f"<html {NS}><body>{body}</body></html>".encode()


def eight_k() -> bytes:
    body = f"""
<div>FORM 8-K</div>
<div>Item 2.02 Results of Operations and Financial Condition.</div>
<p>On October 31, 2024, Example Corp. issued a press release, attached as Exhibit 99.1. {LOREM}</p>
<div>Item 9.01 Financial Statements and Exhibits.</div>
<p>(d) Exhibits.</p>
<table><tr><td>Exhibit Number</td><td>Exhibit Description</td></tr>
<tr><td>99.1</td><td>Press release issued by Example Corp. on October 31, 2024.</td></tr></table>
"""
    return f"<html {NS}><body>{body}</body></html>".encode()


def press_release() -> bytes:
    return f"""<html><body>
<p>Example Corp. reports fourth quarter results</p>
<p>Revenue of $94.9 billion, up 6 percent year over year. {LOREM}</p>
<table><tr><td></td><td>Q4 2024</td><td>Q4 2023</td></tr>
<tr><td>Net sales</td><td>$</td><td>94,930</td><td>$</td><td>89,498</td></tr>
<tr><td>Net income</td><td>$</td><td>14,736</td><td>$</td><td>22,956</td></tr></table>
</body></html>""".encode()


def ten_k_f_pages() -> bytes:
    body = f"""
<div>Item 7. Management&#8217;s Discussion and Analysis</div><p>{LOREM * 3}</p>
<div>Item 8. Financial Statements and Supplementary Data</div>
<p>The financial statements required by this item begin on page F-1.</p>
<div>Item 9A. Controls and Procedures</div><p>{LOREM}</p>
<div>Item 15. Exhibits and Financial Statement Schedules</div><p>{LOREM}</p>
<div>Item 16. Form 10-K Summary</div><p>None.</p>
<div>Report of Independent Registered Public Accounting Firm</div>
<p>We have audited the accompanying consolidated balance sheets. {LOREM}</p>
<table><tr><td></td><td>2024</td><td>2023</td></tr>
<tr><td>Total assets</td><td>364,980</td><td>352,583</td></tr></table>
"""
    return f"<html {NS}><body>{body}</body></html>".encode()


def ten_k_financial_section_inside_item_14() -> bytes:
    """Chevron's layout: Items 7 and 8 point to a financial section printed after Item 14."""
    body = f"""
<div>Item 7. Management&#8217;s Discussion and Analysis</div>
<p>The information is on pages FS-2 to FS-25.</p>
<div>Item 8. Financial Statements and Supplementary Data</div>
<p>The information is on pages FS-26 to FS-90.</p>
<div>Item 9A. Controls and Procedures</div><p>{LOREM}</p>
<div>Item 14. Principal Accountant Fees and Services</div><p>{LOREM}</p>
<div>Millions of dollars, except per-share amounts</div>
<p>Financial results discussed by management. {LOREM}</p>
<div>Report of Independent Registered Public Accounting Firm</div>
<p>We have audited the accompanying consolidated balance sheet. {LOREM}</p>
<div>Consolidated Balance Sheet</div>
<table><tr><td>At December 31</td></tr><tr><td></td><td>2025</td><td>2024</td></tr>
<tr><td>Cash and cash equivalents</td><td>$6,293</td><td>$6,781</td></tr></table>
<div>Item 15. Exhibits and Financial Statement Schedules</div><p>{LOREM}</p>
<div>Item 16. Form 10-K Summary</div><p>None.</p>
"""
    return f"<html {NS}><body>{body}</body></html>".encode()


LEGACY_HTML = (
    b"<HTML><BODY><P>Item 1. Business<P>We make things &amp; sell them."
    b"<P>Item 7. Management&#146;s Discussion<P>Sales rose. <BR>Costs fell.</BODY></HTML>"
)
