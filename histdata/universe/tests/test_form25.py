from mich_universe.sources import edgar_form25 as f

MILLICOM = (
    "FORM 25 NOTIFICATION OF REMOVAL Commission File Number 000-22828 Millicom International Cellular S.A. NASDAQ "
    "(Exact name of Issuer as specified in its charter, and name of Exchange where security is listed and/or registered) "
    "15 Rue Leon Lavel, L-3372 Leudelange, Luxembourg (Address, including zip code, and telephone number) "
    "Common Stock, par value $1.50 per share (Description of class of securities) "
    "Please place an X in the box to designate the rule provision relied upon: "
    "o 17 CFR 240.12d2-2(a)(1) o 17 CFR 240.12d2-2(a)(2) o 17 CFR 240.12d2-2(a)(3) o 17 CFR 240.12d2-2(a)(4) "
    "o Pursuant to 17 CFR 240.12d2-2(b), the Exchange has complied. 1 x Pursuant to 17 CFR 240.12d2-2(c), the Issuer has complied"
)

NSE_XML = """<SEC-HEADER>
ACCESSION NUMBER:\t\t0001354457-15-000006
CONFORMED SUBMISSION TYPE:\t25-NSE
FILED AS OF DATE:\t\t20150116
SUBJECT COMPANY:\t

\tCOMPANY DATA:\t
\t\tCOMPANY CONFORMED NAME:\t\t\tACTUATE CORP
\t\tCENTRAL INDEX KEY:\t\t\t0001062478
\tFORMER COMPANY:\t
\t\tFORMER CONFORMED NAME:\tACTUATE SOFTWARE CORP

FILED BY:\t\t

\tCOMPANY DATA:\t
\t\tCOMPANY CONFORMED NAME:\t\t\tNASDAQ Stock Market LLC
\t\tCENTRAL INDEX KEY:\t\t\t0001354457
</SEC-HEADER>
<notificationOfRemoval><exchange><cik>0001354457</cik><entityName>NASDAQ Stock Market LLC</entityName></exchange>
<issuer><cik>0001062478</cik><entityName>ACTUATE CORP</entityName></issuer>
<descriptionClassSecurity>Common Stock</descriptionClassSecurity>
<ruleProvision>17 CFR 240.12d2-2(a)(3)</ruleProvision></notificationOfRemoval>"""


def test_html_form25_picks_ticked_rule_and_exchange():
    r = f.parse_form25_text(MILLICOM)
    assert r["rule_provision"] == "17 CFR 240.12d2-2(c)"
    assert r["exchange"] == "nasdaq"
    assert r["security_class"].startswith("Common Stock")


def test_structured_25nse():
    r = f.parse_filing(NSE_XML)
    assert (r["cik"], r["filer_cik"], r["exchange"]) == ("1062478", "1354457", "nasdaq")
    assert r["rule_provision"].endswith("(a)(3)")
    assert r["former_names"] == ["ACTUATE SOFTWARE CORP"]
    assert r["filed_date"] == "2015-01-16"


def test_effective_date_rules():
    assert f.effective_date("2015-01-16", "17 CFR 240.12d2-2(a)(3)") == "2015-01-16"
    assert f.effective_date("2015-01-16", "17 CFR 240.12d2-2(b)") == "2015-01-26"
    assert f.effective_date("2011-12-29", "17 CFR 240.12d2-2(c)") == "2012-01-08"


def test_rule_to_reason():
    assert f.rule_to_reason("17 CFR 240.12d2-2(a)(3)", "25-NSE") == "merger"
    assert f.rule_to_reason("17 CFR 240.12d2-2(b)", "25-NSE") == "noncompliance"
    assert f.rule_to_reason("17 CFR 240.12d2-2(c)", "25") == "voluntary"
