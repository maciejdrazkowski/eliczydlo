"""Golden z pola: JPK_V7M za wrzesień 2026, deklaracja zerowa kowalski.example.

Skąd przypadek:,
sekcje „JPK_V7M za wrzesień 2026”, „Wysyłka JPK_V7M 09.2026” i „UPO
JPK_V7M 09.2026”. Firma jest czynnym podatnikiem VAT, ale
we wrześniu nie miała ani sprzedaży, ani zakupów, więc `eliczydlo jpk
v7m --okres 2026-09` wygenerował 27.10.2026 o 16:29 na serwerze
deklarację zerową: P_38 = 0, P_48 = 0, P_51 = 0, 0 wierszy sprzedaży,
0 wierszy zakupów. Właściciel wgrał ją do Klienta JPK_WEB i podpisał
danymi autoryzującymi; tego samego dnia klient nadał jej status „Wysłany”
i numer referencyjny, a w notatce zapisano UPO (`Przyjeto=true`). Pliku
UPO nie ma w repo, więc przyjęcie zna tylko notatka.

Skąd jest plik w `dane/JPK_V7M_2026-09.xml`: wytworzył go obecny program
dla zamrożonego czasu (`_WYTWORZONO`), pustej bazy i configu z fikstur.
To nie jest kopia pliku z pola. Wartości pól i liczby wierszy pochodzą
z zapisu z pola w notatce. Od pliku wygenerowanego na serwerze różni się
tylko dwiema rzeczami (
ten sam rozmiar, 1396 bajtów): cudzysłowami zamiast apostrofów w nagłówku
XML oraz czasem w `DataWytworzeniaJPK` (tu 15:29:00, na serwerze
16:29:05). Z wysłaną deklaracją nikt tego pliku nie porównywał.

Dlaczego oczekiwany wynik jest poprawny: wartości P_xx to zapis z pola,
a liczba wierszy wynika z pustych rejestrów. Deklaracja musi być zgodna
ze schemą MF, bo inna nie wychodzi z programu. Nagłówek XML ma być
w cudzysłowach: deklaracja z apostrofami została odrzucona przez Klienta
JPK_WEB komunikatem „ma błędny format” (zob.
`jpk/__init__.py`, opis `do_bajtow`), więc plik z serwera nie może być
wzorcem.

Porównanie bajt w bajt z tym plikiem wyłapie każdą zmianę generatora,
także taką, której schema nie zabroni (np. inny urząd, inny zapis czasu
wytworzenia, inna kolejność elementów).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from lxml import etree

from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import v7m
from tests.golden_pole.przypadki_pola import DANE, XSD_JPK_V7M

_NS = {
    "jpk": "http://crd.gov.pl/wzor/2025/12/19/14090/",
    "etd": "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/DefinicjeTypy/",
}

#: Przykładowa chwila wytworzenia: 16:29 czasu polskiego (CET), czyli 15:29 UTC.
_WYTWORZONO = datetime(2026, 10, 27, 15, 29, 0)
_ZERO = Decimal("0")


def test_jpk_v7m_2026_09_zerowa_deklaracja_jak_ta_przyjeta_przez_klienta_jpk_web(
    cfg_pole, baza
) -> None:
    wynik = v7m.generuj(baza, cfg_pole, "2026-09", data_wytworzenia=_WYTWORZONO)

    # Klient JPK_WEB MF odrzuca deklarację XML w apostrofach.
    assert wynik.xml_bytes.startswith(b'<?xml version="1.0" encoding="UTF-8"?>\n')

    # Deklaracja zerowa: wartości z notatki.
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
