"""PIT-36L(21), schemat 1-0E — dochody od 1 stycznia 2025 r.

CRD: http://crd.gov.pl/wzor/2025/09/25/13874/ (wyróżnik: „wzór stosuje się
do uzyskanych dochodów lub poniesionych strat od dnia 1 stycznia 2025 r.”,
podstawa Dz.U. 2025 poz. 163). Schemat w repo bajt w bajt:
`core/schematy_xsd/PIT-36L(21)_v1-0E_schemat.xsd`. Załącznik PIT/B(22)
1-0E. Program nie ma stawek na 2025, więc ten wariant służy testowi
generatora (`DaneRoczneP36L` zbudowane w teście), nie danym z bazy."""

from eliczydlo.podatki.wzory_pit36l import WzorPit36L

WZOR = WzorPit36L(
    rok=2025,
    przestrzen_nazw="http://crd.gov.pl/wzor/2025/09/25/13874/",
    plik_xsd="PIT-36L(21)_v1-0E_schemat.xsd",
    wersja_schemy="1-0E",
    pitb_przestrzen_nazw="http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2025/08/27/eD/PITB36X/",
    pitb_kod_systemowy="PIT/B (22)",
    pitb_wariant="22",
    pitb_wersja_schemy="1-0E",
    ordzu_przestrzen_nazw="http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/ORDZU/",
    ordzu_wersja_schemy="10-0E",
    zrodlo="http://crd.gov.pl/wzor/2025/09/25/13874/",
    pozycje_straty_zweryfikowane=True,
)
