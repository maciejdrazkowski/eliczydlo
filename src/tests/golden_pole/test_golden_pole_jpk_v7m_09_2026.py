"""Golden z pola: JPK_V7M za wrzesień 2026, deklaracja zerowa kowalski.example.

Scenariusz: firma jest czynnym podatnikiem VAT, ale we wrześniu 2026 nie ma
ani sprzedaży, ani zakupów, więc rejestry VAT za ten miesiąc są puste.
`v7m.generuj` dla okresu 2026-09 ma wytworzyć deklarację zerową: P_37 = 0,
P_38 = 0, P_48 = 0, P_51 = 0, 0 wierszy sprzedaży i 0 wierszy zakupów,
z kodem urzędu 0202 z configu i NIP firmy w `Podmiot1`.

Plik `dane/JPK_V7M_2026-09.xml` (1378 bajtów) wytwarza obecny program dla
zamrożonej chwili `_WYTWORZONO`, pustej bazy i configu z fikstur. Od
deklaracji, którą dałaby sama serializacja lxml, różni się dwiema rzeczami
przy tym samym rozmiarze: cudzysłowami zamiast apostrofów w nagłówku XML
oraz czasem w `DataWytworzeniaJPK`, który pochodzi z `_WYTWORZONO`
(pełne sekundy w UTC), a nie z zegara biegu.

Deklaracja idzie przez `uslugi.jpk.generuj_v7m` (ta sama droga co okno i CLI), więc
bramka VAT stoi przed generatorem: fikstura `baza` ma czynnego podatnika od 1.09.2026.

Dlaczego oczekiwany wynik jest poprawny: przy pustych rejestrach każda
suma podatku jest zerem, a liczba wierszy kontrolnych równa się liczbie
wierszy ewidencji, czyli zeru. Deklaracja musi być zgodna ze schemą MF, bo
inna nie wychodzi z programu. Nagłówek XML ma być w cudzysłowach: Klient
JPK_WEB Ministerstwa Finansów odrzuca deklarację z apostrofami komunikatem
„ma błędny format”, choć XSD ją przyjmuje (zob. `jpk/__init__.py`, opis
`do_bajtow`), więc plik z apostrofami nie może być wzorcem.

Porównanie bajt w bajt z tym plikiem wyłapie każdą zmianę generatora,
także taką, której schema nie zabroni (np. inny urząd, inny zapis czasu
wytworzenia, inna kolejność elementów).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from lxml import etree

from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.uslugi import jpk as uslugi_jpk
from tests.golden_pole.przypadki_pola import DANE, XSD_JPK_V7M

_NS = {
    "jpk": "http://crd.gov.pl/wzor/2025/12/19/14090/",
    "etd": "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/DefinicjeTypy/",
}

#: Zamrożona chwila wytworzenia: 16:29 czasu polskiego (CET), czyli 15:29 UTC.
_WYTWORZONO = datetime(2026, 10, 27, 15, 29, 0)
_ZERO = Decimal("0")


def test_jpk_v7m_2026_09_zerowa_deklaracja_jak_ta_przyjeta_przez_klienta_jpk_web(
    cfg_pole, baza, kontekst
) -> None:
    _zapisz_nadwyzke_otwarcia_testu(baza, "2026-09", Decimal("0"))
    wynik = uslugi_jpk.generuj_v7m(cfg_pole, baza, "2026-09", kontekst=kontekst, data_wytworzenia=_WYTWORZONO)

    # Klient JPK_WEB MF odrzuca deklarację XML w apostrofach.
    assert wynik.xml_bytes.startswith(b'<?xml version="1.0" encoding="UTF-8"?>\n')

    # Deklaracja zerowa: puste rejestry dają zero w każdej sumie.
    assert (
        wynik.dane.p_38_podatek_nalezny,
        wynik.dane.p_48_podatek_naliczony,
        wynik.dane.p_51_do_zaplaty,
    ) == (_ZERO, _ZERO, _ZERO)
    assert wynik.dane.sprzedaz == ()
    assert wynik.dane.zakup == ()

    korzen = etree.fromstring(wynik.xml_bytes)
    assert korzen.findtext(".//jpk:Naglowek/jpk:KodFormularza", namespaces=_NS) == "JPK_VAT"
    assert korzen.find(".//jpk:Naglowek/jpk:KodFormularza", _NS).get("kodSystemowy") == "JPK_V7M (3)"
    assert korzen.findtext(".//jpk:Naglowek/jpk:KodUrzedu", namespaces=_NS) == "0202"
    assert korzen.findtext(".//jpk:Naglowek/jpk:Rok", namespaces=_NS) == "2026"
    assert korzen.findtext(".//jpk:Naglowek/jpk:Miesiac", namespaces=_NS) == "9"
    assert korzen.findtext(".//etd:NIP", namespaces=_NS) == "1122003017"
    assert [
        korzen.findtext(f".//jpk:P_{pole}", namespaces=_NS) for pole in ("37", "38", "48", "51")
    ] == ["0", "0", "0", "0"]
    assert korzen.findtext(".//jpk:LiczbaWierszySprzedazy", namespaces=_NS) == "0"
    assert korzen.findtext(".//jpk:LiczbaWierszyZakupow", namespaces=_NS) == "0"
    assert not korzen.findall(".//jpk:WierszSprzedazy", _NS)
    assert not korzen.findall(".//jpk:WierszZakupu", _NS)

    assert WalidatorXSD(XSD_JPK_V7M).waliduj(wynik.xml_bytes).ok is True
    assert wynik.xml_bytes == (DANE / "JPK_V7M_2026-09.xml").read_bytes()
