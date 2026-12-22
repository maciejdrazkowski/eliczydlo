"""PIT-36L(21), schemat 2-0E — dochody od 1 stycznia 2026 r.

CRD: http://crd.gov.pl/wzor/2026/09/17/14379/ (wyróżnik: „wzór stosuje się
do uzyskanych dochodów lub poniesionych strat od dnia 1 stycznia 2026 r.”,
podstawa Dz.U. 2026 poz. 592). Schemat w repo bajt w bajt:
`core/schematy_xsd/PIT-36L(21)_v2-0E_schemat.xsd` (SHA-256 w
Załącznik PIT/B(23) 1-0E."""

from eliczydlo.podatki.wzory_pit36l import WzorPit36L

WZOR = WzorPit36L(
    rok=2026,
    przestrzen_nazw="http://crd.gov.pl/wzor/2026/09/17/14379/",
    plik_xsd="PIT-36L(21)_v2-0E_schemat.xsd",
    wersja_schemy="2-0E",
    pitb_przestrzen_nazw="http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITB36X/",
    pitb_kod_systemowy="PIT/B (23)",
    pitb_wariant="23",
    pitb_wersja_schemy="1-0E",
    ordzu_przestrzen_nazw="http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/28/eD/ORDZU/",
    ordzu_wersja_schemy="12-0E",
    zrodlo="http://crd.gov.pl/wzor/2026/09/17/14379/",
    pozycje_straty_zweryfikowane=True,
)
