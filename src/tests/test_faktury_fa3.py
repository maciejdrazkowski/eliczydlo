"""Testy `faktury.fa3.buduj_fa3` — walidacja XML wygenerowanego dla obu
trybów VAT (status VAT sprzedawcy
jest parametrem, oba tryby muszą działać bez zmiany kodu) wprost wobec
prawdziwej schemy `schemat_FA(3)_v1-0E.xsd` — nie mock, realny
`xmlschema.XMLSchema.iter_errors`.

Sumy netto/vat/brutto w asercjach policzone ręcznie, nie odczytane z
`DaneFaktury` (to samo źródło co kod pod testem — nie byłoby dowodem)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from lxml import etree

from eliczydlo.bledy import FakturyError
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.odtworz import dane_z_fa3, sprawdz_odtworzenie
from eliczydlo.faktury.model import (
    _GRUPA_STAWKI,
    STAWKI_DOPUSZCZONE,
    DaneFaktury,
    Podmiot,
    PodmiotTrzeci,
    PozycjaFaktury,
)
from tests.stare_fikstury import REPO_ROOT, XSD_DIR

_XSD_SCIEZKA = XSD_DIR / "schemat_FA(3)_v1-0E.xsd"

_SPRZEDAWCA = Podmiot(
    nip="1122003017",
    nazwa="kowalski.example Jan Kowalski",
    adres_l1="ul. Testowa 1",
    adres_l2="00-001 Warszawa",
)
_NABYWCA = Podmiot(
    nip="1111111111",
    nazwa="Gmina Testowa",
    adres_l1="ul. Urzędowa 5",
    adres_l2="00-002 Testowo",
)


@pytest.fixture(scope="module")
def walidator() -> WalidatorXSD:
    return WalidatorXSD(_XSD_SCIEZKA)


def test_faktura_zwolniona_113_waliduje_sie_i_ma_poprawne_sumy(walidator):
    dane = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/1",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa='Usługa programistyczna & "specjalna" <test>',
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1500.00"),
                stawka_vat="zw",
            ),
        ),
    )

    xml = buduj_fa3(dane, data_wytworzenia=datetime(2026, 8, 25, 12, 0, 0))
    wynik = walidator.waliduj(xml)

    assert wynik.bledy == []
    assert wynik.ok is True

    # Ręcznie: 1 szt x 1500.00 = 1500.00 netto, zwolnienie -> vat 0.00.
    assert dane.netto == Decimal("1500.00")
    assert dane.vat == Decimal("0.00")
    assert dane.brutto == Decimal("1500.00")

    # Sprzedaż zwolniona musi trafić do P_13_7 (suma sprzedaży zwolnionej), a nie do P_13_8 (poza terytorium kraju).
    # Sama walidacja XSD tego nie łapie, bo oba pola mają minOccurs=0.
    fa = etree.fromstring(xml).find("{*}Fa")
    assert Decimal(fa.find("{*}P_13_7").text) == Decimal("1500.00")
    assert fa.find("{*}P_13_8") is None
    assert Decimal(fa.find("{*}P_15").text) == Decimal("1500.00")

    # Escapowanie XML: znaki specjalne z nazwy pozycji muszą przejść przez
    # lxml jako encje, nie jako surowy XML wstrzyknięty do dokumentu —
    # `&` i `<`/`>` MUSZĄ być zescapowane w treści elementu (inaczej XML
    # byłby niepoprawny albo, gorzej, wstrzykiwałby znaczniki); prosty
    # cudzysłów w treści elementu (nie w atrybucie) jest poprawny bez
    # escapowania, więc jego obecność wprost dowodzi, że parser XSD
    # zaakceptował dosłowny tekst kontrahenta, nie zniekształcony.
    assert b"&amp;" in xml
    assert b"&lt;test&gt;" in xml
    assert '"specjalna"'.encode() in xml


def test_faktura_zwolniona_sme_niesie_p_19c_z_numerem_ex_i_panstwem_w_xsd(walidator):
    dane = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2027/1",
        data_wystawienia=date(2027, 3, 10),
        data_sprzedazy=date(2027, 3, 10),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="zwolniony_113",
        zwolnienie_sme_kraj="DE",
        zwolnienie_sme_ex="PL123456EX",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usluga",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("5000.00"),
                stawka_vat="zw",
            ),
        ),
    )

    xml = buduj_fa3(dane, data_wytworzenia=datetime(2027, 3, 10, 12, 0, 0))
    wynik = walidator.waliduj(xml)

    assert wynik.bledy == []
    assert wynik.ok is True

    # Zwolnienie SME idzie w P_19C (art. 113b ust. 1), a P_19A (art. 113 ust. 1) nie występuje.
    root = etree.fromstring(xml)
    zwolnienie = root.find(".//{*}Adnotacje/{*}Zwolnienie")
    assert zwolnienie is not None
    assert zwolnienie.find("{*}P_19") is not None
    assert zwolnienie.find("{*}P_19A") is None
    assert zwolnienie.find("{*}P_19C").text == (
        "art. 113b ust. 1 ustawy o podatku od towarów i usług, numer EX PL123456EX, państwo DE"
    )
    # Ręcznie: 5 000,00 zł netto, zwolnienie, VAT 0,00.
    assert dane.netto == Decimal("5000.00")
    assert dane.vat == Decimal("0.00")


def test_faktura_vat_wielostawkowa_waliduje_sie_i_ma_poprawne_sumy(walidator):
    dane = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/2",
        data_wystawienia=date(2026, 9, 1),
        data_sprzedazy=date(2026, 9, 1),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa programistyczna",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("2000.00"),
                stawka_vat="23",
            ),
            PozycjaFaktury(
                nazwa="Materiały",
                ilosc=Decimal("10"),
                jm="szt",
                cena_netto=Decimal("50.00"),
                stawka_vat="8",
            ),
        ),
    )

    xml = buduj_fa3(dane, data_wytworzenia=datetime(2026, 9, 1, 9, 30, 0))
    wynik = walidator.waliduj(xml)

    assert wynik.bledy == []
    assert wynik.ok is True

    # Ręcznie:
    # linia 1: 1 x 2000.00 = 2000.00 netto, 23% vat = 460.00, brutto 2460.00
    # linia 2: 10 x 50.00 = 500.00 netto, 8% vat = 40.00, brutto 540.00
    # razem: netto 2500.00, vat 500.00, brutto 3000.00
    assert dane.netto == Decimal("2500.00")
    assert dane.vat == Decimal("500.00")
    assert dane.brutto == Decimal("3000.00")

    sumy = dane.sumy_per_stawka()
    assert sumy["23"] == (Decimal("2000.00"), Decimal("460.00"))
    assert sumy["8"] == (Decimal("500.00"), Decimal("40.00"))


def test_faktura_z_terminem_platnosci_waliduje_sie(walidator):
    """ kreator zbiera termin płatności —
    `DaneFaktury.termin_platnosci` dopisuje `Fa/Platnosc/TerminPlatnosci/Termin`
    (kolejność zweryfikowana wprost w schemie, patrz komentarz w
    `faktury.fa3.buduj_fa3`). Ten test dowodzi, że dopisany element nie
    łamie `xsd:sequence` — nie tylko zakłada."""
    dane = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/4",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa programistyczna",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1000.00"),
                stawka_vat="zw",
            ),
        ),
        termin_platnosci=date(2026, 9, 24),
    )
    xml = buduj_fa3(dane, data_wytworzenia=datetime(2026, 8, 25, 12, 0, 0))
    wynik = walidator.waliduj(xml)

    assert wynik.bledy == []
    assert wynik.ok is True
    assert b"<TerminPlatnosci><Termin>2026-09-24</Termin></TerminPlatnosci>" in xml


def test_faktura_bez_terminu_platnosci_nie_dodaje_elementu_platnosc():
    dane = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/5",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("100.00"),
                stawka_vat="zw",
            ),
        ),
    )
    xml = buduj_fa3(dane, data_wytworzenia=datetime(2026, 8, 25, 12, 0, 0))
    assert b"Platnosc" not in xml


def _dane_z_rachunkiem(**nadpisania) -> DaneFaktury:
    domyslne = dict(
        numer="FV/2026/6",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("100.00"),
                stawka_vat="zw",
            ),
        ),
    )
    domyslne.update(nadpisania)
    return DaneFaktury(jst=False, gv=False, **domyslne)


def test_faktura_z_rachunkiem_bankowym_waliduje_sie_i_dopisuje_platnosc_rachunek(walidator):
    """`Fa/Platnosc/RachunekBankowy` istniało w schemie od
    zawsze (`minOccurs="0"`) — ten test dowodzi, że dopisany element
    NAPRAWDĘ przechodzi walidację wobec prawdziwej schemy, nie tylko że
    generator go wypisuje."""
    dane = _dane_z_rachunkiem(
        rachunek_iban="PL61109010140000071219812874", rachunek_bank="mBank",
    )
    xml = buduj_fa3(dane, data_wytworzenia=datetime(2026, 8, 25, 12, 0, 0))
    wynik = walidator.waliduj(xml)

    assert wynik.bledy == []
    assert wynik.ok is True
    assert (
        b"<Platnosc><RachunekBankowy><NrRB>PL61109010140000071219812874</NrRB>"
        b"<NazwaBanku>mBank</NazwaBanku></RachunekBankowy></Platnosc>" in xml
    )


def test_faktura_z_rachunkiem_bez_nazwy_banku_pomija_element_nazwabanku(walidator):
    """`nazwa_banku` jest opcjonalna w kartotece `rachunek_bankowy`
    (migracja 0026) NIEZALEŻNIE od tego, czy IBAN jest znany — element
    `NazwaBanku` (też opcjonalny w schemie) ma więc zniknąć z XML
    całkowicie, nie zostać pustym tagiem."""
    dane = _dane_z_rachunkiem(rachunek_iban="PL61109010140000071219812874", rachunek_bank=None)
    xml = buduj_fa3(dane, data_wytworzenia=datetime(2026, 8, 25, 12, 0, 0))
    wynik = walidator.waliduj(xml)

    assert wynik.bledy == []
    assert b"NazwaBanku" not in xml
    assert b"<NrRB>PL61109010140000071219812874</NrRB>" in xml


def test_faktura_bez_rachunku_ale_z_terminem_dodaje_platnosc_bez_rachunku_bankowego():
    """Dwie NIEZALEŻNE przyczyny budowy `Platnosc` (termin i rachunek) —
    ten test dowodzi, że są NAPRAWDĘ niezależne: termin obecny, rachunek
    `None`, `RachunekBankowy` nie ma prawa się pojawić znikąd."""
    dane = _dane_z_rachunkiem(termin_platnosci=date(2026, 9, 24), rachunek_iban=None)
    xml = buduj_fa3(dane, data_wytworzenia=datetime(2026, 8, 25, 12, 0, 0))

    assert b"<TerminPlatnosci><Termin>2026-09-24</Termin></TerminPlatnosci>" in xml
    assert b"RachunekBankowy" not in xml


def test_faktura_bez_terminu_ale_z_rachunkiem_dodaje_platnosc_bez_terminu_platnosci():
    dane = _dane_z_rachunkiem(rachunek_iban="PL61109010140000071219812874")
    xml = buduj_fa3(dane, data_wytworzenia=datetime(2026, 8, 25, 12, 0, 0))

    assert b"TerminPlatnosci" not in xml
    assert b"<NrRB>PL61109010140000071219812874</NrRB>" in xml


def test_faktura_z_rachunkiem_ze_spacjami_i_myslnikami_zapisuje_czysty_numer():
    """`rachunek_bankowy.iban` (migracja 0026) trzyma numer W POSTACI,
    W JAKIEJ PODAŁ GO CZŁOWIEK — może mieć spacje/myślniki. `NrRB` w
    XML ma dostać czysty numer (`faktury.fa3._numer_rachunku_do_xml`),
    nie wizualne formatowanie z kartoteki."""
    dane = _dane_z_rachunkiem(rachunek_iban="PL61 1090-1014 0000-0712 1981 2874")
    xml = buduj_fa3(dane, data_wytworzenia=datetime(2026, 8, 25, 12, 0, 0))

    assert b"<NrRB>PL61109010140000071219812874</NrRB>" in xml
    assert b" " not in xml.split(b"<NrRB>")[1].split(b"</NrRB>")[0]


def _dane_ze_stawkami(*stawki: str) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/9",
        data_wystawienia=date(2026, 10, 1),
        data_sprzedazy=date(2026, 10, 1),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=tuple(
            PozycjaFaktury(
                nazwa=f"Pozycja {stawka}",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("100.00"),
                stawka_vat=stawka,
            )
            for stawka in stawki
        ),
    )


def _grupy_stawek_w_xml(xml: bytes) -> list[str]:
    fa = etree.fromstring(xml).find("{http://crd.gov.pl/wzor/2025/06/25/13775/}Fa")
    nazwy = [etree.QName(e).localname for e in fa]
    return [n for n in nazwy if n.startswith(("P_13_", "P_14_"))]


# Pozycje celowo w kolejności innej niż XSD: dowód, że o kolejności grup
# decyduje sekwencja schemy, a nie kolejność pozycji ani napis stawki
# (dawny `sorted` dawał "0" przed "23" i "5" przed "8").
@pytest.mark.parametrize(
    ("stawki", "oczekiwane"),
    [
        (("8", "23"), ["P_13_1", "P_14_1", "P_13_2", "P_14_2"]),
        (("0", "23"), ["P_13_1", "P_14_1", "P_13_6_1"]),
        (("8", "5"), ["P_13_2", "P_14_2", "P_13_3", "P_14_3"]),
        (
            ("0", "5", "8", "23"),
            ["P_13_1", "P_14_1", "P_13_2", "P_14_2", "P_13_3", "P_14_3", "P_13_6_1"],
        ),
    ],
)
def test_faktura_wielostawkowa_ma_grupy_p13_w_kolejnosci_xsd(walidator, stawki, oczekiwane):
    xml = buduj_fa3(_dane_ze_stawkami(*stawki), data_wytworzenia=datetime(2026, 10, 1, 9, 0, 0))

    wynik = walidator.waliduj(xml)
    assert wynik.bledy == []
    assert wynik.ok is True
    assert _grupy_stawek_w_xml(xml) == oczekiwane


def test_faktura_wielostawkowa_niesie_kwoty_p13_i_p14_w_xml(walidator):
    # Ręcznie: 8 % od 100,00 zł = 8,00 zł i 23 % od 100,00 zł = 23,00 zł; P_15 = 100 + 8 + 100 + 23 = 231,00 zł.
    xml = buduj_fa3(_dane_ze_stawkami("8", "23"), data_wytworzenia=datetime(2026, 10, 1, 9, 0, 0))

    assert walidator.waliduj(xml).ok is True
    fa = etree.fromstring(xml).find("{*}Fa")
    assert Decimal(fa.find("{*}P_13_1").text) == Decimal("100.00")
    assert Decimal(fa.find("{*}P_14_1").text) == Decimal("23.00")
    assert Decimal(fa.find("{*}P_13_2").text) == Decimal("100.00")
    assert Decimal(fa.find("{*}P_14_2").text) == Decimal("8.00")
    assert Decimal(fa.find("{*}P_15").text) == Decimal("231.00")


def test_kolejnosc_grup_stawek_zgodna_z_sekwencja_xsd():
    """`_GRUPA_STAWKI` ustala kolejność grup w XML — musi iść w porządku
    elementów P_13_x schemy, także dla "zw" (P_13_7), którego nie da się
    połączyć z innymi stawkami na jednej fakturze (`DaneFaktury`), więc
    test walidacyjny wyżej go nie obejmuje. Kolejność czytana z pliku
    XSD, nie przepisana ręcznie."""
    drzewo = etree.parse(str(_XSD_SCIEZKA))
    nazwy_xsd = [
        e.get("name")
        for e in drzewo.iter("{http://www.w3.org/2001/XMLSchema}element")
        if (e.get("name") or "").startswith("P_13_")
    ]
    pozycje = [nazwy_xsd.index(f"P_13_{grupa}") for grupa, _ma_p14 in _GRUPA_STAWKI.values()]

    # Każda grupa P_13_x ma swoje miejsce w sekwencji: powtórzony indeks to dwie grupy pod jedną pozycją.
    assert pozycje == sorted(pozycje)
    assert len(set(pozycje)) == len(pozycje)
    assert set(_GRUPA_STAWKI) == set(STAWKI_DOPUSZCZONE)


def test_faktura_zwolniona_z_pozycja_vat_odrzucona_przed_budowa_xml():
    # Spójność tryb_vat <-> stawki pozycji pilnowana już w DaneFaktury —
    # generator XML nigdy nie widzi niespójnych danych.
    with pytest.raises(ValueError, match="zw"):
        DaneFaktury(
            jst=False, gv=False,
            numer="FV/2026/3",
            data_wystawienia=date(2026, 8, 25),
            data_sprzedazy=date(2026, 8, 25),
            miejsce_wystawienia="Warszawa",
            sprzedawca=_SPRZEDAWCA,
            nabywca=_NABYWCA,
            tryb_vat="zwolniony_113",
            pozycje=(
                PozycjaFaktury(
                    nazwa="Usługa",
                    ilosc=Decimal("1"),
                    jm="szt",
                    cena_netto=Decimal("100.00"),
                    stawka_vat="23",
                ),
            ),
        )


def _wytworzenie_w_xml(xml: bytes) -> str:
    przestrzen = "{http://crd.gov.pl/wzor/2025/06/25/13775/}"
    return etree.fromstring(xml).find(f"{przestrzen}Naglowek/{przestrzen}DataWytworzeniaFa").text


def test_czas_wytworzenia_ze_strefa_idzie_do_xml_w_utc():
    """21.12.2026 21:46 czasu polskiego (CET, UTC+1) to 20:46 UTC, a 1.07.2026 12:00 (CEST, UTC+2) to 10:00 UTC.
    Stary kod wpisywał czas lokalny z literą Z: 21:46Z i 12:00Z, czyli fakturę o godzinę albo dwie za późno."""
    warszawa = ZoneInfo("Europe/Warsaw")
    zima = buduj_fa3(_dane_ze_stawkami("23"), data_wytworzenia=datetime(2026, 12, 21, 21, 46, tzinfo=warszawa))
    lato = buduj_fa3(_dane_ze_stawkami("23"), data_wytworzenia=datetime(2026, 7, 1, 12, 0, tzinfo=warszawa))
    assert _wytworzenie_w_xml(zima) == "2026-12-21T20:46:00Z"
    assert _wytworzenie_w_xml(lato) == "2026-07-01T10:00:00Z"


def test_domyslny_czas_wytworzenia_to_biezacy_utc():
    przed = datetime.now(UTC).replace(microsecond=0)
    xml = buduj_fa3(_dane_ze_stawkami("23"))
    po = datetime.now(UTC)
    wytworzenie = datetime.strptime(_wytworzenie_w_xml(xml), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    assert przed <= wytworzenie <= po


def test_jst_tak_niesie_podmiot3_rola_8_i_waliduje_sie(walidator):
    dane = replace(
        _dane_ze_stawkami("23"),
        jst=True,
        gv=False,
        podmiot3=(PodmiotTrzeci(rola=8, nip="1234563218", nazwa="Gmina Testowa"),),
    )
    xml = buduj_fa3(dane)
    walidator.waliduj_lub_wyjatek(xml)
    root = etree.fromstring(xml)
    ns = "{%s}" % root.nsmap[None]
    assert root.find(f"{ns}Podmiot2/{ns}JST").text == "1"
    assert root.find(f"{ns}Podmiot2/{ns}GV").text == "2"
    [podmiot3] = root.findall(f"{ns}Podmiot3")
    assert podmiot3.find(f"{ns}DaneIdentyfikacyjne/{ns}NIP").text == "1234563218"
    assert podmiot3.find(f"{ns}DaneIdentyfikacyjne/{ns}Nazwa").text == "Gmina Testowa"
    assert podmiot3.find(f"{ns}Rola").text == "8"
    assert [etree.QName(e).localname for e in root] == ["Naglowek", "Podmiot1", "Podmiot2", "Podmiot3", "Fa"]


def test_brak_odpowiedzi_na_jst_odmawia_przed_xml():
    with pytest.raises(FakturyError) as blad:
        buduj_fa3(replace(_dane_ze_stawkami("23"), jst=None))
    assert blad.value.kod == "faktury.znacznik_podmiotu_brak"


def test_podmiot3_bez_pasujacego_znacznika_albo_bez_podmiotu_odmawia():
    with pytest.raises(ValueError, match="rolą 8"):
        replace(_dane_ze_stawkami("23"), jst=True)
    with pytest.raises(ValueError, match="wymaga znacznika GV"):
        replace(
            _dane_ze_stawkami("23"),
            jst=False,
            gv=False,
            podmiot3=(PodmiotTrzeci(rola=10, nip="1234563218", nazwa="Grupa VAT"),),
        )


def test_gv_z_nipem_nabywcy_odmawia_w_modelu():
    # Nabywca to grupa VAT (NIP 1111111111 z `_NABYWCA`), więc członek z tym samym NIP to błąd dokumentu.
    with pytest.raises(ValueError, match="NIP nabywcy"):
        replace(
            _dane_ze_stawkami("23"),
            jst=False,
            gv=True,
            podmiot3=(PodmiotTrzeci(rola=10, nip="1111111111", nazwa="Grupa VAT"),),
        )


def test_odtworzenie_z_xml_niesie_gv_i_podmiot3_bajt_w_bajt():
    dane = replace(
        _dane_ze_stawkami("23"),
        jst=False,
        gv=True,
        podmiot3=(PodmiotTrzeci(rola=10, nip="1234563218", nazwa="Grupa VAT Testowa"),),
    )
    xml = buduj_fa3(dane)
    odtworzone = dane_z_fa3(xml, zalacznik_15_wierszy=(False,), usluga_budowlana=False)
    assert (odtworzone.jst, odtworzone.gv) == (False, True)
    assert odtworzone.podmiot3 == dane.podmiot3
    sprawdz_odtworzenie(odtworzone, xml)
