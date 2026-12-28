"""Decyzje organu o ratach, przedawnienie i nadpłaty z korekt (art. 47, 49, 67a, 70, 77 OP).

Wartości policzone ręcznie z przepisów:
- 20.03.2027 to sobota, więc termin raty przesuwa się na poniedziałek 22.03.2027 (art. 12 § 5 OP).
- Art. 49 § 2 i art. 47 § 3 OP: niezapłacona rata podatku samoobliczanego wraca do ustawowego terminu za okres
  decyzji, niezależnie od doręczenia. VAT za 2026-12 ma termin 25.01.2027 (poniedziałek), dopłata z zeznania
  za 2026 ma termin 30.04.2027 (piątek).
- Art. 70 § 1 OP: podatek przedawnia się z końcem 5. roku po roku terminu płatności.
  PIT-36L za 2026 ma termin 30.04.2027 (piątek), więc przedawnienie to 31.12.2032.
- Art. 24 ust. 4 SUS: składka przedawnia się po 5 latach od dnia wymagalności.
- Art. 77 § 1 pkt 6 lit. a OP: korekta po terminie na deklarację VAT, 2 miesiące od złożenia korekty.
  Dolnej granicy 3 miesięcy od deklaracji nie ma, bo art. 73 § 2 OP nie wymienia deklaracji VAT.
  Korekta 10.02.2027 daje 10.04.2027 (sobota), więc zwrot przypada na 12.04.2027 (art. 12 § 5 OP).
- Art. 77 § 2 pkt 3 OP: korekta przed upływem terminu na deklarację: 3 miesiące od korekty.
"""

from __future__ import annotations

import shutil
import sqlite3
from datetime import date
from decimal import Decimal
from typing import cast

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.podatki import wplaty
from eliczydlo.podatki.cit import CzestotliwoscZaliczek
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import decyzje_organu, nadplaty
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.zlozenia import model as zlozenia_model
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi.zaleglosci import Zaleglosc
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

#: Dodawanie i zapis nie czytają konfiguracji (tylko kontekst), więc przekazujemy pusty
#: obiekt zgodny z sygnaturą.
_CFG = cast(Konfiguracja, None)

_RATY_12000 = [
    ("2027-03-20", "2000"),
    ("2027-04-20", "2000"),
    ("2027-05-20", "2000"),
    ("2027-06-20", "2000"),
    ("2027-07-20", "2000"),
    ("2027-08-20", "2000"),
]


@pytest.fixture
def cfg_zaplaty(tmp_path) -> Konfiguracja:
    """Prawdziwa konfiguracja dla `zaplac`: zapis wpłaty (`uslugi.podatki.zapisz_wplate`) i składek płatnika czyta
    `cfg`. `_CFG = None` wystarcza tylko dla `dodaj` i walidacji, które przerywają przed zapisem."""
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": {"nazwa": "Testowa Sp. z o.o.", "nip": NIP_TESTOWY, "forma_prawna": "sp_zoo"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "decyzje.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _dodaj_vat(conn, kontekst: Kontekst, *, doreczono: str | None = None) -> int:
    return decyzje_organu.dodaj(
        _CFG,
        conn,
        kontekst=kontekst,
        zobowiazanie="vat",
        okres="2026-12",
        rodzaj="podatek",
        data_decyzji="2027-03-01",
        doreczono=doreczono,
        kwota="12000",
        raty=_RATY_12000,
    )


def test_raty_z_dokumentu_musza_dac_kwote_decyzji(conn, kontekst):
    with pytest.raises(NieprawidloweDaneError, match="Raty dają"):
        decyzje_organu.dodaj(
            _CFG,
            conn,
            kontekst=kontekst,
            zobowiazanie="doplata-zeznania",
            okres="2026",
            rodzaj="podatek",
            data_decyzji="2027-03-01",
            doreczono=None,
            kwota="12000",
            raty=_RATY_12000[:5] + [("2027-08-20", "1999")],
        )
    assert decyzje_organu.lista(conn) == ()


def test_zaleglosc_pokazuje_rate_a_nie_cala_kwote(conn, kontekst):
    _dodaj_vat(conn, kontekst)
    pozycje = uslugi_zaleglosci._przez_decyzje_organu(conn, [], date(2027, 3, 23))
    assert len(pozycje) == 1
    rata = pozycje[0]
    assert rata.brakuje == Decimal("2000")
    assert rata.termin == date(2027, 1, 25)
    assert rata.termin_ustawowy == date(2027, 3, 20)
    assert "12 000" not in rata.zdanie


def test_rata_w_dniu_terminu_nie_jest_jeszcze_zaleglosc(conn, kontekst):
    _dodaj_vat(conn, kontekst)
    assert uslugi_zaleglosci._przez_decyzje_organu(conn, [], date(2027, 3, 22)) == []


def test_zaplacona_rata_schodzi_z_zaleglosci(conn, kontekst, cfg_zaplaty):
    decyzja_id = _dodaj_vat(conn, kontekst)
    decyzje_organu.zaplac(
        cfg_zaplaty, conn, kontekst=kontekst, decyzja_id=decyzja_id, rata_nr=1, data_wplaty="2027-03-21", kwota="2000"
    )
    assert uslugi_zaleglosci._przez_decyzje_organu(conn, [], date(2027, 3, 23)) == []


def test_wplata_ponad_rate_jest_odmowa(conn, kontekst, cfg_zaplaty):
    decyzja_id = _dodaj_vat(conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="przekracza"):
        decyzje_organu.zaplac(
            cfg_zaplaty, conn, kontekst=kontekst, decyzja_id=decyzja_id, rata_nr=1, data_wplaty="2027-03-21", kwota="2001"
        )


def test_zastepuje_pozycje_wplaty_tego_zobowiazania(conn, kontekst):
    decyzje_organu.dodaj(
        _CFG,
        conn,
        kontekst=kontekst,
        zobowiazanie="vat",
        okres="2026-12",
        rodzaj="podatek",
        data_decyzji="2027-02-01",
        doreczono=None,
        kwota="1000",
        raty=[("2027-03-01", "1000")],
    )
    z_vat = Zaleglosc(
        obowiazek="VAT",
        czego_brak="wpłata",
        okres="2026-12",
        termin=date(2027, 1, 25),
        termin_ustawowy=date(2027, 1, 25),
        dni_po_terminie=0,
        brakuje=Decimal("1000"),
        zdanie="VAT za 2026-12.",
        naprawa="",
    )
    zlozenie = Zaleglosc(
        obowiazek="VAT",
        czego_brak="złożenie",
        okres="2026-12",
        termin=date(2027, 1, 25),
        termin_ustawowy=date(2027, 1, 25),
        dni_po_terminie=0,
        brakuje=None,
        zdanie="JPK za 2026-12.",
        naprawa="",
    )
    pozycje = uslugi_zaleglosci._przez_decyzje_organu(conn, [z_vat, zlozenie], date(2027, 3, 5))
    # Rata 1 wpłaty VAT jest zaległością (termin ustawowy 25.01, art. 47 § 3 OP), a złożenie JPK zostaje, bo decyzja go nie obejmuje.
    assert [p.czego_brak for p in pozycje] == ["złożenie", "wpłata raty 1 decyzji 1"]
    assert pozycje[1].termin == date(2027, 1, 25)


def _dodaj_pit(conn, kontekst: Kontekst, *, doreczono: str | None = None) -> int:
    return decyzje_organu.dodaj(
        _CFG,
        conn,
        kontekst=kontekst,
        zobowiazanie="doplata-zeznania",
        okres="2026",
        rodzaj="podatek",
        data_decyzji="2027-03-01",
        doreczono=doreczono,
        kwota="12000",
        raty=_RATY_12000,
    )


def _zeznanie_2026() -> Zaleglosc:
    return Zaleglosc(
        obowiazek="Dopłata z zeznania",
        czego_brak="wpłata",
        okres="2026",
        termin=date(2027, 4, 30),
        termin_ustawowy=date(2027, 4, 30),
        dni_po_terminie=0,
        brakuje=Decimal("12000"),
        zdanie="Dopłata z zeznania za 2026.",
        naprawa="",
    )


def test_niezaplacona_rata_doplaty_wraca_do_30_kwietnia(conn, kontekst):
    """Dopłatę z zeznania podatnik sam oblicza, więc po niezapłaceniu raty (art. 49 § 2 OP) termin to 30.04.2027
    (art. 47 § 3 OP). Doręczenie decyzji 1.03.2027 + 14 dni (art. 47 § 1) to termin dla decyzji ustalającej
    zobowiązanie, której tu nie ma. 5.05.2027 zaległe są raty 1 (22.03) i 2 (20.04), każda 5 dni po terminie."""
    _dodaj_pit(conn, kontekst, doreczono="2027-03-01")
    pozycje = uslugi_zaleglosci._przez_decyzje_organu(conn, [_zeznanie_2026()], date(2027, 5, 5))
    assert [p.czego_brak for p in pozycje] == ["wpłata raty 1 decyzji 1", "wpłata raty 2 decyzji 1"]
    for pozycja in pozycje:
        assert pozycja.termin == date(2027, 4, 30)
        assert pozycja.dni_po_terminie == 5
        assert "art. 47 § 3 OP" in pozycja.zdanie
        assert "art. 47 § 1" not in pozycja.zdanie


def test_rata_przed_terminem_zobowiazania_nie_jest_zaleglosca(conn, kontekst):
    """Do 30.04.2027 (art. 47 § 3 OP) niezapłacona rata nie jest jeszcze zaległością, także gdy decyzja z
    doręczeniem 1.03.2027 wygasła w tej części. Dawny termin 15.03.2027 dawał odsetki przed terminem podatku."""
    _dodaj_pit(conn, kontekst, doreczono="2027-03-01")
    assert uslugi_zaleglosci._przez_decyzje_organu(conn, [_zeznanie_2026()], date(2027, 3, 23)) == []


def test_niezaplacona_rata_wraca_do_terminu_z_art_47_par_3(conn, kontekst):
    _dodaj_vat(conn, kontekst, doreczono="2027-03-01")
    pozycje = uslugi_zaleglosci._przez_decyzje_organu(conn, [], date(2027, 3, 23))
    # VAT za 2026-12: termin ustawowy 25.01.2027. Od 25.01 do 23.03.2027 to 57 dni (31 + 26).
    assert len(pozycje) == 1
    assert pozycje[0].termin == date(2027, 1, 25)
    assert pozycje[0].dni_po_terminie == 57
    assert "wygasła" in pozycje[0].zdanie
    assert "art. 47 § 3 OP" in pozycje[0].zdanie


def test_bez_daty_doreczenia_termin_z_art_47_par_3_i_odsetki(conn, kontekst):
    # Termin z art. 47 § 3 OP nie zależy od doręczenia, więc odsetki są liczone, nie odmawiane.
    _dodaj_vat(conn, kontekst)
    pozycja = uslugi_zaleglosci._przez_decyzje_organu(conn, [], date(2027, 3, 23))[0]
    assert pozycja.termin == date(2027, 1, 25)
    assert pozycja.odsetki_odmowa is None
    # 2000 zł × 10,5 % × 57 dni / 365 = 32,79 zł, zaokrąglone do 33 zł (stawka 10,5 % bez końca od 05.03.2026).
    assert pozycja.odsetki == Decimal("33")


def test_vat_po_decyzji_liczy_od_terminu_ustawowego_a_nie_od_raty(conn, kontekst):
    # Przykład z uwagi: VAT 2026-12, termin 25.01.2027. Decyzja doręczona 01.06.2027, rata 20.06.2027
    # (niedziela, przesunięta na 21.06) niezapłacona. Zaległość wraca do 25.01.2027, nie do 15.06.2027.
    decyzje_organu.dodaj(
        _CFG,
        conn,
        kontekst=kontekst,
        zobowiazanie="vat",
        okres="2026-12",
        rodzaj="podatek",
        data_decyzji="2027-06-01",
        doreczono="2027-06-01",
        kwota="1000",
        raty=[("2027-06-20", "1000")],
    )
    (pozycja,) = uslugi_zaleglosci._przez_decyzje_organu(conn, [], date(2027, 6, 22))
    assert pozycja.termin == date(2027, 1, 25)
    assert pozycja.termin_ustawowy == date(2027, 6, 20)
    # 25.01.2027 do 22.06.2027: 148 dni. 1000 zł × 10,5 % × 148 / 365 = 42,58 zł, zaokrąglone do 43 zł.
    assert pozycja.dni_po_terminie == 148
    assert pozycja.odsetki == Decimal("43")


def test_decyzja_zaliczki_pit_nie_zdejmuje_zaliczki_pit4_platnika(conn, kontekst):
    # Zaliczka PIT za 2027-03 (termin 20.04.2027, art. 44 ust. 6 ustawy o PIT) i PIT-4 płatnika za ten sam
    # miesiąc to dwa zobowiązania. Decyzja na zaliczkę zdejmuje tylko pozycję „Zaliczka PIT”.
    decyzje_organu.dodaj(
        _CFG,
        conn,
        kontekst=kontekst,
        zobowiazanie="zaliczka-pit",
        okres="2027-03",
        rodzaj="podatek",
        data_decyzji="2027-04-21",
        doreczono="2027-04-21",
        kwota="500",
        raty=[("2027-05-20", "500")],
    )
    pit4 = Zaleglosc(
        obowiazek="Zaliczka PIT-4",
        czego_brak="wpłata",
        okres="2027-03",
        termin=date(2027, 4, 20),
        termin_ustawowy=date(2027, 4, 20),
        dni_po_terminie=0,
        brakuje=Decimal("300"),
        zdanie="PIT-4 za 2027-03.",
        naprawa="",
    )
    pozycje = uslugi_zaleglosci._przez_decyzje_organu(conn, [pit4], date(2027, 5, 21))
    assert [(p.obowiazek, p.czego_brak) for p in pozycje] == [
        ("Zaliczka PIT-4", "wpłata"),
        ("Zaliczka PIT", "wpłata raty 1 decyzji 1"),
    ]


def test_skladka_niezaplacona_rata_czyni_reszte_wymagalna(conn, kontekst):
    decyzje_organu.dodaj(
        _CFG,
        conn,
        kontekst=kontekst,
        zobowiazanie="zus-dra",
        okres="2027-01",
        rodzaj="skladka",
        data_decyzji="2027-02-01",
        doreczono=None,
        kwota="900",
        raty=[("2027-02-20", "300"), ("2027-03-22", "300"), ("2027-04-20", "300")],
    )
    pozycje = uslugi_zaleglosci._przez_decyzje_organu(conn, [], date(2027, 3, 23))
    # Pierwsza rata (20.02) nie zapłacona: wymagalne 300 + 300 + 300 (art. 29 ust. 3 SUS).
    assert len(pozycje) == 1
    assert pozycje[0].brakuje == Decimal("900")
    assert pozycje[0].termin == date(2027, 2, 22)


def test_przedawnienie_pit36l_za_2026_to_31_12_2032():
    zeznanie = Zaleglosc(
        obowiazek="Zeznanie PIT-36L",
        czego_brak="złożenie",
        okres="2026",
        termin=date(2027, 4, 30),
        termin_ustawowy=date(2027, 4, 30),
        dni_po_terminie=0,
        brakuje=None,
        zdanie="Zeznanie za 2026.",
        naprawa="",
    )
    wynik = uslugi_zaleglosci._z_przedawnieniem(zeznanie, date(2027, 5, 5))
    assert wynik.przedawnienie == date(2032, 12, 31)
    assert "31.12.2032" in wynik.zdanie


def test_przedawnienie_skladki_liczy_sie_od_wymagalnosci():
    skladka = Zaleglosc(
        obowiazek="Składka zdrowotna",
        czego_brak="wpłata",
        okres="2027-01",
        termin=date(2027, 2, 22),
        termin_ustawowy=date(2027, 2, 22),
        dni_po_terminie=0,
        brakuje=Decimal("100"),
        zdanie="Składka.",
        naprawa="",
    )
    wynik = uslugi_zaleglosci._z_przedawnieniem(skladka, date(2027, 3, 1))
    assert wynik.przedawnienie == date(2032, 2, 22)


def _zloz_jpk(conn, okres: str, dzien: str, kwota: str | None = None) -> None:
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo, kwota) "
        "VALUES ('inny', 'JPK_V7M', ?, ?, 'przyjete', 'recznie', ?)",
        (okres, dzien, kwota),
    )


def _nadplata_vat(
    conn,
    *,
    korekta: str,
    pierwotna: str,
    wplacono: str,
    nalezne: str,
    okres: str = "2026-12",
    data_wplaty: date = date(2027, 1, 20),
) -> None:
    _zloz_jpk(conn, okres, pierwotna)
    _zloz_jpk(conn, okres, korekta, kwota=nalezne)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_VAT,
        data_wplaty=data_wplaty,
        okres=okres,
        kwota=Decimal(wplacono),
        uwagi=None,
        dokument_id=None,
        dekret_id=None,
        kpir_wpis_id=None,
    )


def test_nadplata_z_korekty_po_terminie_ma_zwrot_z_art_77(conn):
    # Wpłacono 2000 zł, deklaracja po korekcie 800 zł: nadpłata 1200 zł. Korekta 10.02.2027 jest
    # po terminie 25.01.2027. VAT nie ma dolnej granicy 3 mies. od deklaracji (art. 73 § 2 OP), więc
    # 2 mies. od korekty = 10.04.2027 (sobota), zwrot w poniedziałek 12.04.2027.
    _nadplata_vat(conn, pierwotna="2027-01-25", korekta="2027-02-10", wplacono="2000", nalezne="800")
    (pozycja,) = nadplaty.pozycje(conn)
    assert pozycja.kwota == Decimal("1200")
    assert pozycja.termin == date(2027, 4, 12)


def test_nadplata_z_korekty_przed_terminem_ma_3_miesiace_od_korekty(conn):
    # Korekta 20.01.2027 jest przed terminem 25.01.2027, więc art. 77 § 2 pkt 3: 3 miesiące od korekty.
    _nadplata_vat(conn, pierwotna="2027-01-15", korekta="2027-01-20", wplacono="2000", nalezne="800")
    (pozycja,) = nadplaty.pozycje(conn)
    assert pozycja.termin == date(2027, 4, 20)


def test_korekta_przed_1_pazdziernika_2026_po_terminie_ma_3_miesiace_od_korekty(conn):
    # Okres 2026-03: termin 25.04.2026 (sobota) przesuwa się na 27.04.2026. Pierwotna 24.04.2026 jest przed
    # terminem, korekta 12.05.2026 po nim. Przed 1.10.2026 obowiązują dotychczasowe przepisy (art. 22 ustawy
    # Dz.U. 2026 poz. 846): art. 77 § 2 pkt 3 OP, 3 miesiące od korekty, bez dolnej granicy od pierwotnej.
    _nadplata_vat(
        conn,
        okres="2026-03",
        pierwotna="2026-04-24",
        korekta="2026-05-12",
        wplacono="2000",
        nalezne="800",
        data_wplaty=date(2026, 4, 20),
    )
    (pozycja,) = nadplaty.pozycje(conn)
    assert pozycja.kwota == Decimal("1200")
    assert pozycja.termin == date(2026, 8, 12)
    assert "art. 77 § 2 pkt 3 OP" in pozycja.opis
    assert "pkt 6 lit. a" not in pozycja.opis


@pytest.mark.parametrize(
    ("korekta", "termin"),
    [
        # 30.09.2026 przed 1.10: 3 miesiące od korekty.
        ("2026-09-30", date(2026, 12, 30)),
        # 1.10.2026 od 1.10: 2 miesiące od korekty (1.12). Pierwotna 10.09 nie podnosi terminu dla VAT.
        ("2026-10-01", date(2026, 12, 1)),
    ],
)
def test_korekta_po_terminie_na_granicy_1_pazdziernika_2026(conn, korekta, termin):
    # Okres 2026-08: termin 25.09.2026, pierwotna 10.09.2026 przed terminem.
    _nadplata_vat(
        conn,
        okres="2026-08",
        pierwotna="2026-09-10",
        korekta=korekta,
        wplacono="2000",
        nalezne="800",
    )
    (pozycja,) = nadplaty.pozycje(conn)
    assert pozycja.termin == termin


def _wplata_vat(conn, kwota: str, okres: str = "2026-12") -> None:
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_VAT,
        data_wplaty=date(2027, 1, 20),
        okres=okres,
        kwota=Decimal(kwota),
        uwagi=None,
        dokument_id=None,
        dekret_id=None,
        kpir_wpis_id=None,
    )


def test_korekta_bez_kwoty_to_pozycja_bez_kwoty(conn):
    _zloz_jpk(conn, "2026-12", "2027-01-25")
    _zloz_jpk(conn, "2026-12", "2027-02-10")
    (pozycja,) = nadplaty.pozycje(conn)
    assert pozycja.kwota is None
    assert pozycja.termin is None
    assert "nie wiadomo" in pozycja.opis


def test_korekta_bez_kwoty_nie_bierze_kwoty_z_deklaracji(conn):
    # Wpłacono 1000 zł. Korekta odnotowana bez kwoty P_51; deklaracja za 2026-12 istnieje (500 zł),
    # ale nie jest plikiem złożonym. Z niej kwota byłaby 1000 - 500 = 500 zł, więc pozycja bez kwoty.
    _zloz_jpk(conn, "2026-12", "2027-01-25", kwota="1000")
    _zloz_jpk(conn, "2026-12", "2027-02-10")
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2026-12', 'v7m.xml', '0', '0', '0', '500', '0', '0')"
    )
    _wplata_vat(conn, "1000")
    (pozycja,) = nadplaty.pozycje(conn)
    assert pozycja.kwota is None
    assert pozycja.termin is None


def test_nadplata_z_wyslanej_korekty_bierze_p_51_z_pliku_nie_z_szkicu(conn):
    # Pierwotna 25.01.2027 odnotowana, korekta 10.02.2027 wysłana programem z P_51 = 800 zł.
    # Potem deklaracja za 2026-12 wygenerowana ponownie jako szkic z P_51 = 500 zł. Wpłacono 1000 zł:
    # nadpłata z korekty to 1000 - 800 = 200 zł, a nie 1000 - 500 = 500 zł.
    _zloz_jpk(conn, "2026-12", "2027-01-25")
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2026-12', 'v7m.xml', '0', '0', '0', '500', '0', '0')"
    )
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, numer_referencyjny, "
        "wyslano_ts, p_51_do_zaplaty) "
        "VALUES ('2026-12', 'token_eus', 'prod', 'przetworzone', 'REF-1', '2027-02-10T10:00:00Z', '800')"
    )
    _wplata_vat(conn, "1000")
    (pozycja,) = nadplaty.pozycje(conn)
    assert pozycja.kwota == Decimal("200")
    assert pozycja.korekta_zlozona == date(2027, 2, 10)


def test_opis_po_terminie_cytuje_art_77_pkt_6_lit_a(conn):
    _nadplata_vat(conn, pierwotna="2027-01-25", korekta="2027-02-10", wplacono="2000", nalezne="800")
    (pozycja,) = nadplaty.pozycje(conn)
    assert "art. 77 § 1 pkt 6 lit. a OP" in pozycja.opis
    assert "art. 77 § 2 pkt 3" not in pozycja.opis


def test_opis_przed_terminem_cytuje_art_77_paragraf_2_pkt_3(conn):
    _nadplata_vat(conn, pierwotna="2027-01-15", korekta="2027-01-20", wplacono="2000", nalezne="800")
    (pozycja,) = nadplaty.pozycje(conn)
    assert "art. 77 § 2 pkt 3 OP" in pozycja.opis
    assert "pkt 6 lit. a" not in pozycja.opis


def _zloz_jpk_v7k(conn, okres: str, dzien: str, kwota: str | None = None) -> None:
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo, kwota) "
        "VALUES ('inny', 'JPK_V7K', ?, ?, 'przyjete', 'recznie', ?)",
        (okres, dzien, kwota),
    )


def test_nadplata_kwartalna_z_korekty_jpk_v7k(conn):
    # Deklaracja kwartalna za 1/2027 jest w pliku za marzec. Pierwotna 10.04.2027, korekta 20.04.2027,
    # przed terminem 25.04.2027 (niedziela, więc 26.04). Art. 77 § 2 pkt 3: 3 miesiące od korekty = 20.07.2027.
    # Wpłacono 2000 zł za kwartał, P_51 korekty 800 zł: nadpłata 2000 - 800 = 1200 zł.
    _zloz_jpk_v7k(conn, "2027-03", "2027-04-10")
    _zloz_jpk_v7k(conn, "2027-03", "2027-04-20", kwota="800")
    _wplata_vat(conn, "2000", okres="2027-03")
    (pozycja,) = nadplaty.pozycje(conn)
    assert pozycja.rodzaj == "JPK_V7K"
    assert pozycja.kwota == Decimal("1200")
    assert pozycja.termin == date(2027, 7, 20)
    assert "kwartał do 2027-03" in pozycja.opis


def test_jpk_v7k_korekta_bez_kwoty_to_pozycja_bez_kwoty(conn):
    _zloz_jpk_v7k(conn, "2027-03", "2027-04-10")
    _zloz_jpk_v7k(conn, "2027-03", "2027-04-20")
    (pozycja,) = nadplaty.pozycje(conn)
    assert pozycja.rodzaj == "JPK_V7K"
    assert pozycja.kwota is None
    assert "nie wiadomo" in pozycja.opis


def test_nadplata_z_korekty_z_kwota_z_przecinkiem_liczy_sie(conn):
    # P_51 korekty zapisany jako „800,00” to 800 zł, tak jak „800”. Wpłacono 2000 zł za kwartał, więc nadpłata
    # 2000 − 800 = 1200 zł, termin 20.07.2027. Przed poprawką kwota z przecinkiem była brakiem: pozycja bez kwoty.
    _zloz_jpk_v7k(conn, "2027-03", "2027-04-10")
    _zloz_jpk_v7k(conn, "2027-03", "2027-04-20", kwota="800,00")
    _wplata_vat(conn, "2000", okres="2027-03")
    (pozycja,) = nadplaty.pozycje(conn)
    assert pozycja.kwota == Decimal("1200")
    assert pozycja.termin == date(2027, 7, 20)


def test_zapis_zlozenia_zapisuje_kwote_w_groszach_z_kropka(conn):
    # Złożenie z kwotą „800,00” trafia do bazy jako „800.00”, tę samą postacią, którą czyta nadpłata i wysyłka.
    zlozenia_model.zapisz(
        conn, kanal="jpk_v7k", rodzaj="JPK_V7K", okres="2027-03", zlozono="2027-04-20", kwota="800,00"
    )
    assert conn.execute("SELECT kwota FROM zlozenie").fetchone() == ("800.00",)


@pytest.mark.parametrize("okres", ["2027", None])
def test_jpk_v7k_korekta_bez_miesiaca_w_okresie_daje_nie_wiadomo_zamiast_wyjatku(conn, okres):
    # Złożenie JPK_V7K z okresem „2027” (sam rok) albo bez okresu nie mówi, za który kwartał jest. Przed poprawką
    # wyliczenie wywracało się na okresie miesiąca (ValueError albo TypeError). Teraz pozycja ma kwotę i termin puste
    # i opis z powodem.
    _zloz_jpk_v7k(conn, okres, "2027-04-10")
    _zloz_jpk_v7k(conn, okres, "2027-04-20", kwota="800")
    (pozycja,) = nadplaty.pozycje(conn)
    assert pozycja.kwota is None
    assert pozycja.termin is None
    assert "bez okresu z miesiącem" in pozycja.opis


def test_jpk_v7k_plik_za_miesiac_bez_deklaracji_nie_daje_nadplaty(conn):
    # Plik za styczeń kwartału niesie tylko ewidencję, więc jego korekta nie zmienia deklaracji.
    _zloz_jpk_v7k(conn, "2027-01", "2027-02-10")
    _zloz_jpk_v7k(conn, "2027-01", "2027-02-20", kwota="800")
    _wplata_vat(conn, "2000", okres="2027-01")
    assert nadplaty.pozycje(conn) == ()


def test_rozbij_rate_czyta_termin_i_kwote_z_wpisu():
    assert decyzje_organu.rozbij_rate(["2027-03-20:2000", " 2027-04-20 : 2000,50 "]) == [
        ("2027-03-20", "2000"),
        ("2027-04-20", "2000,50"),
    ]


@pytest.mark.parametrize("wpis", ["2027-03-20", "2027-03-20:", ":2000"])
def test_rozbij_rate_odmawia_wpisu_bez_czesci(wpis):
    """Brak dwukropka albo pustej części to odmowa: program nie zgaduje, którą część wpisano."""
    with pytest.raises(NieprawidloweDaneError, match="TERMIN:KWOTA"):
        decyzje_organu.rozbij_rate([wpis])


def test_decyzja_na_czesc_kwoty_zostawia_reszte_z_terminem_ustawowym(conn, kontekst):
    # VAT za 2026-12 niezapłacony 10 000 zł (termin 25.01.2027). Decyzja obejmuje 4 000 zł, jedna rata
    # 4 000 zł z terminem 20.03.2027 (sobota, przesunięta na 22.03), niezapłacona w dniu 23.03.2027.
    # Reszta 6 000 zł nie jest objęta decyzją, więc zostaje z terminem 25.01.2027: 57 dni (31 + 26).
    # Odsetki: rata 4 000 × 10,5 % × 57 / 365 = 65,59 zł, zaokr. 66 zł; reszta 6 000 × 10,5 % × 57 / 365
    # = 98,38 zł, zaokr. 98 zł.
    decyzja_id = decyzje_organu.dodaj(
        _CFG,
        conn,
        kontekst=kontekst,
        zobowiazanie="vat",
        okres="2026-12",
        rodzaj="podatek",
        data_decyzji="2027-03-01",
        doreczono=None,
        kwota="4000",
        raty=[("2027-03-20", "4000")],
    )
    z_vat = Zaleglosc(
        obowiazek="VAT",
        czego_brak="wpłata",
        okres="2026-12",
        termin=date(2027, 1, 25),
        termin_ustawowy=date(2027, 1, 25),
        dni_po_terminie=0,
        brakuje=Decimal("10000"),
        zdanie="VAT za 2026-12.",
        naprawa="",
    )
    pozycje = {
        p.czego_brak: p
        for p in uslugi_zaleglosci._przez_decyzje_organu(conn, [z_vat], date(2027, 3, 23))
    }
    assert set(pozycje) == {"wpłata", f"wpłata raty 1 decyzji {decyzja_id}"}
    reszta = pozycje["wpłata"]
    assert reszta.brakuje == Decimal("6000")
    assert reszta.termin == date(2027, 1, 25)
    assert reszta.dni_po_terminie == 57
    assert reszta.odsetki == Decimal("98")
    rata = pozycje[f"wpłata raty 1 decyzji {decyzja_id}"]
    assert rata.brakuje == Decimal("4000")
    assert rata.odsetki == Decimal("66")


def test_zaliczka_pit_decyzja_za_miesiac_obejmuje_czesc_rocznej_pozycji(conn, kontekst):
    # Zaliczka PIT za 2027 jest narastająco jedną pozycją na rok: okres 2027-01, 20 000 zł, termin 22.02.2027
    # (20.02 to sobota). Decyzja za 2027-03 obejmuje 5 000 zł, jedna rata 5 000 zł z terminem 20.05.2027,
    # niezapłacona w dniu 01.06.2027. Pozycja roczna nie znika i nie liczy się dwa razy.
    # Reszta 15 000 zł: 99 dni od 22.02.2027 (6 + 31 + 30 + 31 + 1), 15 000 × 10,5 % × 99 / 365 = 427,19 zł,
    # zaokr. 427 zł. Rata: termin zaległości 20.04.2027, 42 dni, 5 000 × 10,5 % × 42 / 365 = 60,41 zł, zaokr. 60 zł.
    decyzja_id = decyzje_organu.dodaj(
        _CFG,
        conn,
        kontekst=kontekst,
        zobowiazanie="zaliczka-pit",
        okres="2027-03",
        rodzaj="podatek",
        data_decyzji="2027-04-21",
        doreczono=None,
        kwota="5000",
        raty=[("2027-05-20", "5000")],
    )
    roczna = Zaleglosc(
        obowiazek="Zaliczka PIT-36L",
        czego_brak="wpłata",
        okres="2027-01",
        termin=date(2027, 2, 22),
        termin_ustawowy=date(2027, 2, 20),
        dni_po_terminie=0,
        brakuje=Decimal("20000"),
        zdanie="Zaliczka PIT-36L za 2027-01.",
        naprawa="",
    )
    pozycje = {
        p.czego_brak: p
        for p in uslugi_zaleglosci._przez_decyzje_organu(conn, [roczna], date(2027, 6, 1))
    }
    assert set(pozycje) == {"wpłata", f"wpłata raty 1 decyzji {decyzja_id}"}
    reszta = pozycje["wpłata"]
    assert reszta.brakuje == Decimal("15000")
    assert reszta.termin == date(2027, 2, 22)
    assert reszta.dni_po_terminie == 99
    assert reszta.odsetki == Decimal("427")
    rata = pozycje[f"wpłata raty 1 decyzji {decyzja_id}"]
    assert rata.brakuje == Decimal("5000")
    assert rata.termin == date(2027, 4, 20)
    assert rata.odsetki == Decimal("60")


def _nieaktualne_obnizenie_2026_12(conn) -> None:
    """Wpis obniżenia za 2026-12 z Z = 700 zł, a P_51 w deklaracji po korekcie to 800 zł: wpis jest nieaktualny."""
    _nadplata_vat(conn, okres="2026-12", pierwotna="2027-01-25", korekta="2027-02-10", wplacono="2000", nalezne="800")
    _nadplata_vat(
        conn,
        okres="2027-01",
        pierwotna="2027-02-15",
        korekta="2027-03-10",
        wplacono="2000",
        nalezne="800",
        data_wplaty=date(2027, 2, 20),
    )
    conn.execute(
        "INSERT INTO obnizenie_zobowiazania_vat (okres, zobowiazanie, data_zaplaty, termin, dni, stopa_procent, "
        "zrodlo_stopy, obnizenie) VALUES ('2026-12', '700', '2027-01-20', '2027-01-25', 5, '5,75', 'komunikat NBP', '100')"
    )


def test_nieaktualne_obnizenie_jednego_okresu_nie_chowa_nadplaty_z_innego(conn):
    # 2026-12: wpis nieaktualny, więc pozycja bez kwoty. 2027-01: bez obniżenia, wpłacono 2000 zł przy
    # należności 800 zł, nadpłata 2000 - 800 = 1200 zł. Bez poprawki wyjątek z 2026-12 przerywa całość.
    _nieaktualne_obnizenie_2026_12(conn)
    stara, nowa = nadplaty.pozycje(conn)
    assert (stara.okres, stara.kwota, stara.termin) == ("2026-12", None, None)
    assert stara.obnizenie_nieaktualne
    assert "obnizenie-usun" in stara.opis
    assert (nowa.okres, nowa.kwota) == ("2027-01", Decimal("1200"))
    assert not nowa.obnizenie_nieaktualne


def test_naprawa_nieaktualnego_obnizenia_mowi_o_usunieciu_wpisu(conn):
    # Deklaracja jest zapisana, więc naprawa to usunięcie wpisu obniżenia, a nie zapis deklaracji po korekcie.
    from eliczydlo.uslugi import skrzynka

    _nieaktualne_obnizenie_2026_12(conn)
    (pozycja,) = [
        p
        for p in skrzynka._pozycje_nadplat(conn, date(2027, 4, 1))
        if p.identyfikator == "nadplata-nieustalona:2026-12"
    ]
    assert "obnizenie-usun --id" in pozycja.naprawa
    assert "jpk v7m" not in pozycja.naprawa


def test_naprawa_nieustalonej_kwoty_korekty_wskazuje_zlozenia_dodaj_z_kwota(conn):
    # Korekta JPK_V7M bez P_51 w złożeniu: naprawa to odnotowanie złożenia z kwotą (`zlozenia dodaj`) z kanałem
    # i rodzajem, które CLI przyjmuje (JPK_V7M idzie jako e-Deklaracje), a nie `jpk v7m`, który kwoty złożenia nie niesie.
    from eliczydlo.uslugi import skrzynka

    _zloz_jpk(conn, "2026-12", "2027-01-25")
    _zloz_jpk(conn, "2026-12", "2027-02-10")
    (pozycja,) = [
        p
        for p in skrzynka._pozycje_nadplat(conn, date(2027, 4, 1))
        if p.identyfikator == "nadplata-nieustalona:2026-12"
    ]
    assert pozycja.naprawa == (
        "Odnotuj złożenie korekty z kwotą P_51: python -m eliczydlo zlozenia dodaj --kanal edeklaracje "
        "--rodzaj JPK_V7M --okres 2026-12 --zlozono 2027-02-10 --kwota <P_51>."
    )


def _wysylka_jpk_v7m(conn, wyslano_ts: str, p_51: str | None, numer: str = "REF-1") -> None:
    # Wysyłka ma rodzica: klucz obcy `jpk_v7m_wysylka.okres` wskazuje wiersz deklaracji, który program zapisuje przy
    # generowaniu pliku. P_51 deklaracji nie wpływa na nadpłatę, bo ta bierze kwotę z wysyłki i ze złożenia.
    # Okres ma jeden wiersz deklaracji, a wysyłek może być kilka.
    conn.execute(
        "INSERT OR IGNORE INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2026-12', 'dane/eksport/jpk-2026-12.xml', '0', '0', '0', '0', '0', '0')"
    )
    # Wysyłka programu ma w `zlozono` godzinę. P_51 bywa pusty, gdy wysyłka nie zapisała kwoty.
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, numer_referencyjny, "
        "wyslano_ts, p_51_do_zaplaty) VALUES ('2026-12', 'token_eus', 'prod', 'przetworzone', ?, ?, ?)",
        (numer, wyslano_ts, p_51),
    )


def test_dwie_wysylki_programu_tego_samego_dnia_daja_nadplate_z_pozniejszej(conn):
    """Dwie wysyłki JPK_V7M tego samego dnia: 10:00 z P_51 2000,00 i 14:00 z P_51 800,00, wpłacono 2000,00.
    Późniejsza wysyłka zastępuje wcześniejszą, więc należność to 800,00, a nadpłata 2000,00 − 800,00 = 1200,00.
    Przed poprawką obie wysyłki mają tę samą datę, więc para jest pomijana: `nadplaty.pozycje` zwraca pustą listę
    i rozpakowanie `(pozycja,) = ...` pada na `ValueError`. Po poprawce: jedna pozycja o kwocie 1200."""
    _wysylka_jpk_v7m(conn, "2027-02-10T10:00:00.000Z", "2000.00", numer="REF-A")
    _wysylka_jpk_v7m(conn, "2027-02-10T14:00:00.000Z", "800.00", numer="REF-B")
    _wplata_vat(conn, "2000", okres="2026-12")

    (pozycja,) = nadplaty.pozycje(conn)

    assert pozycja.kwota == Decimal("1200")


def _nadplata_2026_12_1200(conn) -> None:
    # Deklaracja pierwotna za 2026-12 (25.01.2027) i korekta z P_51 800,00 zł (ręczny wpis, 10.02.2027).
    # Wpłata 2000,00 zł: nadpłata 2000,00 − 800,00 = 1200,00 zł. Bez deklaracji pierwotnej nie ma pozycji nadpłaty.
    _zloz_jpk(conn, "2026-12", "2027-01-25")
    _zloz_jpk(conn, "2026-12", "2027-02-10", kwota="800,00")
    _wplata_vat(conn, "2000", okres="2026-12")


def test_zwrot_ponad_nadplate_odmawia_bez_wiersza(conn, kontekst):
    """Nadpłata 1200,00 zł, zwrot 1300,00 zł ją przekracza: odmowa z kodem, bez wiersza zwrotu i bez wpisu
    w dzienniku. Przed poprawką `odnotuj_zwrot` nie istnieje (AttributeError)."""
    _nadplata_2026_12_1200(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        nadplaty.odnotuj_zwrot(
            conn, kontekst, rodzaj="JPK_V7M", okres="2026-12", data=date(2027, 3, 2),
            kwota=Decimal("1300"), sposob="zwrot",
        )

    assert blad.value.kod == "nadplaty.zwrot_ponad_nadplate"
    assert conn.execute("SELECT COUNT(*) FROM nadplata_zwrot").fetchone()[0] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'nadplata_zwrot_odnotowany'"
    ).fetchone()[0] == 0


def test_zwrot_zaliczeniem_mowi_ze_wplate_na_inne_zobowiazanie_dopisuje_sie_osobno(conn, kontekst):
    """Zaliczenie nadpłaty na inne zobowiązanie nie tworzy samo wpłaty: komunikat każe dopisać ją osobno.
    Przed poprawką funkcja nie istnieje (AttributeError)."""
    _nadplata_2026_12_1200(conn)

    komunikat = nadplaty.odnotuj_zwrot(
        conn, kontekst, rodzaj="JPK_V7M", okres="2026-12", data=date(2027, 3, 2),
        kwota=Decimal("200"), sposob="zaliczenie",
    )

    assert komunikat == "Wpłatę na zobowiązanie docelowe dopisz osobno w rejestrze wpłat."
    (zwrot,) = nadplaty.lista_zwrotow(conn)
    assert (zwrot.sposob, zwrot.kwota) == ("zaliczenie", Decimal("200"))


def test_usuniecie_zwrotu_przywraca_nadplate_i_zostawia_slad(conn, kontekst):
    """Zwrot 500,00 zł od nadpłaty 1200,00 zł: po usunięciu zwrotu nadpłata wraca do 1200,00 zł, a lista jest pusta.
    Dziennik ma dwa wpisy: odnotowanie i usunięcie. Przed poprawką funkcja nie istnieje (AttributeError)."""
    _nadplata_2026_12_1200(conn)
    nadplaty.odnotuj_zwrot(
        conn, kontekst, rodzaj="JPK_V7M", okres="2026-12", data=date(2027, 3, 2),
        kwota=Decimal("500"), sposob="zwrot",
    )
    (zwrot,) = nadplaty.lista_zwrotow(conn)
    assert nadplaty.pozycje(conn)[0].kwota == Decimal("700")

    nadplaty.usun_zwrot(conn, kontekst, id_zwrotu=zwrot.id)

    (pozycja,) = nadplaty.pozycje(conn)
    assert pozycja.kwota == Decimal("1200")
    assert nadplaty.lista_zwrotow(conn) == []
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja IN ('nadplata_zwrot_odnotowany', 'nadplata_zwrot_usuniety')"
    ).fetchone()[0] == 2


def test_korekta_z_godzina_bez_kwoty_bierze_kwote_z_wpisu_z_tego_samego_dnia(conn):
    # Korekta 10.02.2027 wysłana programem ma godzinę i brak P_51. Ręczny wpis z samym dniem niesie 800 zł.
    # To ten sam dzień, więc ten sam dokument. Wpłacono 2000 zł: nadpłata 2000 − 800 = 1200 zł. Korekta 10.02.2027
    # jest po terminie 25.01.2027 i po 1.10.2026, więc zwrot 2 mies. od korekty = 10.04.2027 (sobota), w poniedziałek 12.04.2027.
    _zloz_jpk(conn, "2026-12", "2027-01-25")
    _wysylka_jpk_v7m(conn, "2027-02-10T10:00:00.000Z", None)
    _zloz_jpk(conn, "2026-12", "2027-02-10", kwota="800,00")
    _wplata_vat(conn, "2000", okres="2026-12")
    (pozycja,) = nadplaty.pozycje(conn)
    assert pozycja.kwota == Decimal("1200")
    assert pozycja.termin == date(2027, 4, 12)


def test_dwa_wpisy_z_tego_samego_dnia_z_roznymi_kwotami_daja_kwote_nieustalona(conn):
    # Ten sam dzień, 800 zł i 900 zł: program nie wybiera między nimi, więc kwota i termin są nieustalone.
    # Naprawa to odrzucenie błędnego wpisu, a nie kolejny wpis z kwotą, który tylko dokładałby trzecią wartość.
    from eliczydlo.uslugi import skrzynka

    _zloz_jpk(conn, "2026-12", "2027-01-25")
    _wysylka_jpk_v7m(conn, "2027-02-10T10:00:00.000Z", None)
    _zloz_jpk(conn, "2026-12", "2027-02-10", kwota="800")
    _zloz_jpk(conn, "2026-12", "2027-02-10", kwota="900")
    (pozycja,) = nadplaty.pozycje(conn)
    assert pozycja.kwota is None
    assert pozycja.termin is None
    assert pozycja.kwota_sprzeczna
    assert "800,00 zł; 900,00 zł" in pozycja.opis
    (naprawa,) = [
        p.naprawa
        for p in skrzynka._pozycje_nadplat(conn, date(2027, 4, 1))
        if p.identyfikator == "nadplata-nieustalona:2026-12"
    ]
    assert "zlozenia status --id <id> --status odrzucone" in naprawa
    assert "zlozenia dodaj" not in naprawa


def test_dwie_wysylki_programu_z_tego_samego_dnia_bierze_ostatnia(conn):
    # Program wysłał 10.02.2027 dwie korekty: o 10:00 z P_51 800 zł, o 11:00 z P_51 900 zł. Urząd dostał obie, ale kwotę
    # do zwrotu niesie ostatnia według czasu wysłania. Wpłacono 2000 zł: nadpłata 2000 − 900 = 1100 zł, termin jak wyżej.
    _zloz_jpk(conn, "2026-12", "2027-01-25")
    _wysylka_jpk_v7m(conn, "2027-02-10T10:00:00.000Z", "800,00")
    _wysylka_jpk_v7m(conn, "2027-02-10T11:00:00.000Z", "900,00")
    _wplata_vat(conn, "2000", okres="2026-12")
    (pozycja,) = nadplaty.pozycje(conn)
    assert pozycja.kwota == Decimal("1100")
    assert pozycja.kwota_sprzeczna is False
    assert pozycja.termin == date(2027, 4, 12)


def test_reczny_wpis_rozny_od_wysylki_programu_daje_konflikt(conn):
    # Wysyłka programu 10.02.2027 niesie P_51 800 zł, a ręczny wpis z tego dnia 900 zł. Ręczny wpis z innej kwotą
    # to konflikt: program nie wie, który z nich opisuje urząd, więc kwota i termin są nieustalone.
    _zloz_jpk(conn, "2026-12", "2027-01-25")
    _wysylka_jpk_v7m(conn, "2027-02-10T10:00:00.000Z", "800,00")
    _zloz_jpk(conn, "2026-12", "2027-02-10", kwota="900")
    (pozycja,) = nadplaty.pozycje(conn)
    assert pozycja.kwota is None
    assert pozycja.termin is None
    assert pozycja.kwota_sprzeczna


def test_reczny_wpis_zgodny_z_wysylka_programu_nie_daje_konfliktu(conn):
    # Ręczny wpis 800 zł z tego samego dnia co wysyłka programu 800 zł to ten sam dokument: kwota 800 zł.
    # Wpłacono 2000 zł, więc nadpłata 2000 − 800 = 1200 zł.
    _zloz_jpk(conn, "2026-12", "2027-01-25")
    _wysylka_jpk_v7m(conn, "2027-02-10T10:00:00.000Z", "800,00")
    _zloz_jpk(conn, "2026-12", "2027-02-10", kwota="800")
    _wplata_vat(conn, "2000", okres="2026-12")
    (pozycja,) = nadplaty.pozycje(conn)
    assert pozycja.kwota == Decimal("1200")
    assert pozycja.kwota_sprzeczna is False


def test_odrzucone_zlozenie_z_ta_sama_data_nie_zmienia_kwoty(conn):
    # Wpis odrzucony z tego samego dnia (900 zł) się nie liczy: zostaje kwota 800 zł z przyjętego wpisu.
    # 2000 − 800 = 1200 zł.
    _zloz_jpk(conn, "2026-12", "2027-01-25")
    _wysylka_jpk_v7m(conn, "2027-02-10T10:00:00.000Z", None)
    _zloz_jpk(conn, "2026-12", "2027-02-10", kwota="800")
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo, kwota) "
        "VALUES ('inny', 'JPK_V7M', '2026-12', '2027-02-10', 'odrzucone', 'recznie', '900')"
    )
    _wplata_vat(conn, "2000", okres="2026-12")
    (pozycja,) = nadplaty.pozycje(conn)
    assert pozycja.kwota == Decimal("1200")


def test_grupa_z_samym_rokiem_znika_gdy_oba_dni_maja_zlozenie_z_miesiacem(conn):
    # Dwa ręczne złożenia JPK_V7K z samym rokiem „2027” (10.04 i 20.04) zgłaszają kwotę nieustaloną, dopóki te same
    # dni nie mają okresu 2027-03. Po ich odnotowaniu stara grupa znika, a nadpłata z grupy miesięcznej:
    # wpłacono 2000 zł, korekta 800 zł, nadpłata 2000 − 800 = 1200 zł, termin 20.07.2027 (korekta przed terminem 26.04).
    _zloz_jpk_v7k(conn, "2027", "2027-04-10")
    _zloz_jpk_v7k(conn, "2027", "2027-04-20", kwota="800")
    _zloz_jpk_v7k(conn, "2027-03", "2027-04-10")
    _zloz_jpk_v7k(conn, "2027-03", "2027-04-20", kwota="800")
    _wplata_vat(conn, "2000", okres="2027-03")
    (pozycja,) = nadplaty.pozycje(conn)
    assert pozycja.okres == "2027-03"
    assert pozycja.kwota == Decimal("1200")
    assert pozycja.termin == date(2027, 7, 20)


def test_grupa_z_samym_rokiem_zostaje_dopoki_jeden_dzien_nie_ma_zlozenia_z_miesiacem(conn):
    # Złożenie z 10.04 nie ma odpowiednika z miesiącem, więc grupa „2027” zostaje zgłoszona jako nieustalona.
    _zloz_jpk_v7k(conn, "2027", "2027-04-10")
    _zloz_jpk_v7k(conn, "2027", "2027-04-20", kwota="800")
    _zloz_jpk_v7k(conn, "2027-03", "2027-04-20", kwota="800")
    (pozycja,) = nadplaty.pozycje(conn)
    assert pozycja.okres == "2027"
    assert pozycja.kwota is None


def test_naprawa_grupy_z_samym_rokiem_wskazuje_oba_zlozenia_z_okresem_miesiecznym(conn):
    from eliczydlo.uslugi import skrzynka

    _zloz_jpk(conn, "2027", "2027-04-10")
    _zloz_jpk(conn, "2027", "2027-04-20", kwota="800")
    (pozycja,) = [
        p
        for p in skrzynka._pozycje_nadplat(conn, date(2027, 5, 1))
        if p.identyfikator == "nadplata-nieustalona:2027"
    ]
    assert "--okres <RRRR-MM> --zlozono 2027-04-10;" in pozycja.naprawa
    assert "--okres <RRRR-MM> --zlozono 2027-04-20 --kwota <P_51>." in pozycja.naprawa


def test_decyzja_zaliczka_pit_dopasowuje_zaliczke_ryczaltu_tylko_za_swoj_okres():
    # Ryczałtowiec: zaległa zaliczka ryczałtu za 2026-03 (1000 zł) i za 2026-04 (500 zł). Decyzja zaliczka-pit za 2026-03
    # na 1000 zł dopasowuje się do pozycji ryczałtu za marzec i tylko do niej. Nazwa pozycji ryczałtu nie zaczyna się od
    # „Zaliczka PIT”, więc dopasowanie zna ją osobno. Ryczałt nie jest narastający, więc porównanie idzie po pełnym okresie,
    # nie po roku. Bez poprawki pozycja ryczałtu nie pasuje wcale (nazwa), a kwiecień pasowałby po roku.
    from types import SimpleNamespace  # noqa: PLC0415

    from eliczydlo.terminarz import model as terminarz_model  # noqa: PLC0415

    ryczalt = terminarz_model.opis_formy("ryczalt").zaliczka
    marzec = SimpleNamespace(obowiazek=ryczalt, czego_brak="wpłata", okres="2026-03", zaliczkowa=Decimal("0"))
    kwiecien = SimpleNamespace(obowiazek=ryczalt, czego_brak="wpłata", okres="2026-04", zaliczkowa=Decimal("0"))
    decyzja = SimpleNamespace(zobowiazanie="zaliczka-pit", okres="2026-03")

    assert uslugi_zaleglosci._pasuje_do_decyzji("zaliczka-pit", marzec)
    assert uslugi_zaleglosci._okres_pasuje_do_decyzji(decyzja, marzec)
    assert not uslugi_zaleglosci._okres_pasuje_do_decyzji(decyzja, kwiecien)


def _rejestr_wplat(conn) -> list[tuple]:
    return [
        tuple(w)
        for w in conn.execute("SELECT id, rodzaj, data_wplaty, okres, kwota FROM wplata ORDER BY id").fetchall()
    ]


def test_rata_zaplacona_trafia_do_rejestru_wplat_i_nie_schodzi_podwojnie(conn, kontekst, cfg_zaplaty):
    # VAT 10 000 zł, decyzja 4 000 zł (rata 1 000 zł, termin 21.03.2027), dziś 23.03.2027. Zapłata raty przez `zaplac` zapisuje
    # wpłatę `vat` w rejestrze i wiąże ją z ratą. Reszta poza decyzją to zaległość 10 000 zł minus decyzja 4 000 zł
    # z wpłatą 1 000 zł już w rejestrze: 6 000 zł. Bez poprawki rejestr nie dostaje wpłaty, a po ręcznym dopisaniu
    # 1 000 zł reszta wychodzi 5 000 zł (rata odjęta dwa razy).
    from eliczydlo.uslugi import decyzje_organu as uslugi_decyzje  # noqa: PLC0415

    decyzja_id = _dodaj_vat(conn, kontekst)
    _ = uslugi_decyzje  # import zachowany dla czytelności testu
    assert _rejestr_wplat(conn) == []

    decyzje_organu.zaplac(
        cfg_zaplaty, conn, kontekst=kontekst, decyzja_id=decyzja_id, rata_nr=1, data_wplaty="2027-03-21", kwota="1000"
    )

    wplaty_rejestru = _rejestr_wplat(conn)
    assert [(w[1], w[2], w[3]) for w in wplaty_rejestru] == [("vat", "2027-03-21", "2026-12")]
    assert Decimal(wplaty_rejestru[0][4]) == Decimal("1000")
    wiazanie = conn.execute(
        "SELECT wplata_id FROM decyzja_organu_wplata WHERE rata_id = (SELECT id FROM decyzja_organu_rata "
        "WHERE decyzja_id = ? AND nr = 1)",
        (decyzja_id,),
    ).fetchone()[0]
    assert wiazanie == wplaty_rejestru[0][0]


def test_usuniecie_powiazanej_wplaty_zeruje_wiazanie_a_rata_zostaje(conn, kontekst, cfg_zaplaty):
    # Rata zapłacona przez `zaplac`, potem wpłata usunięta z rejestru. `ON DELETE SET NULL` zeruje `wplata_id`, a wiersz
    # raty zostaje, więc zaległość liczy się jak dla raty bez powiązania (1 000 zł odjęte przez samą decyzję, nie przez
    # rejestr). Bez migracji 0509 kolumny nie ma, a test pada na zapytaniu.
    decyzja_id = _dodaj_vat(conn, kontekst)
    decyzje_organu.zaplac(
        cfg_zaplaty, conn, kontekst=kontekst, decyzja_id=decyzja_id, rata_nr=1, data_wplaty="2027-03-21", kwota="1000"
    )
    wplata_id = _rejestr_wplat(conn)[0][0]

    conn.execute("DELETE FROM wplata WHERE id = ?", (wplata_id,))
    conn.commit()

    assert conn.execute("SELECT wplata_id FROM decyzja_organu_wplata").fetchone()[0] is None
    assert conn.execute("SELECT COUNT(*) FROM decyzja_organu_wplata").fetchone()[0] == 1


def test_rata_zapisana_dla_kazdego_zobowiazania_trafia_w_rodzaj_pozycji(conn, kontekst, cfg_zaplaty):
    # Dla zaliczki PIT rata trafia do rodzaju `zaliczka_pit`, a dla ryczałtu do `zaliczka_ryczaltu`: to rozstrzyga
    # `forma_ryczalt_dnia` na pierwszy dzień okresu. Bez poprawki rodzaj wpłaty nie jest zapisywany wcale.
    decyzja_pit = decyzje_organu.dodaj(
        _CFG,
        conn,
        kontekst=kontekst,
        zobowiazanie="zaliczka-pit",
        okres="2026-03",
        rodzaj="zaleglosc",
        data_decyzji="2027-03-01",
        doreczono=None,
        kwota="2000",
        raty=[("2027-03-21", "2000")],
    )
    decyzje_organu.zaplac(
        cfg_zaplaty, conn, kontekst=kontekst, decyzja_id=decyzja_pit, rata_nr=1, data_wplaty="2027-03-20", kwota="2000"
    )

    assert [w[1] for w in _rejestr_wplat(conn)] == ["zaliczka_pit"]


def test_rata_skladek_dra_wchodzi_do_rejestru_skladek_platnika(conn, kontekst, cfg_zaplaty):
    # Składki płatnika (DRA) za 2026-03: rata 500 zł z terminem 20.04.2027. Zapłata przez `zaplac` idzie przez
    # `uslugi.place.zaplac_skladki_platnika`, więc wpłata ma rodzaj `skladki_zus_platnika` i okres 2026-03, a wiązanie
    # trafia na ten sam wiersz. Spółka nie ma składek społecznych JDG poza DRA, więc rodzaj nie idzie w
    # `skladki_spoleczne_wlasciciela`. Bez `cfg` (`_CFG = None`) zapłata pada na sprawdzeniu spółki.
    # Dzień zapłaty 2027-04-19 musi należeć do otwartego okresu obrotowego (zapis składek go wymaga), więc okresy 2026 i 2027
    # są założone wprost, tak jak w innych testach spółki.
    conn.execute("INSERT INTO okres_obrotowy (nazwa, data_od, data_do) VALUES ('2026', '2026-01-01', '2026-12-31')")
    conn.execute("INSERT INTO okres_obrotowy (nazwa, data_od, data_do) VALUES ('2027', '2027-01-01', '2027-12-31')")
    conn.commit()
    # Zapłata składek księguje na 225 (Rozrachunki z ZUS) i 130. Plan wzorcowy je zawiera, a księgowanie na koncie
    # spoza planu jest odmową, więc scena zasiewa ten plan jak spółka po pierwszym uruchomieniu ksiąg.
    from eliczydlo.ksiegi import plan_kont as ksiegi_plan_kont  # noqa: PLC0415

    ksiegi_plan_kont.zasiej_plan_kont(conn, obowiazuje_od=date(2026, 1, 1))
    # Zaksięgowanie wymaga osoby odpowiedzialnej za księgi na dzień zapłaty (UoR art. 14 ust. 4), a odmowa pada przed zapisem.
    from eliczydlo.ksiegi import osoba as ksiegi_osoba  # noqa: PLC0415

    ksiegi_osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 1, 1))
    decyzja_id = decyzje_organu.dodaj(
        cfg_zaplaty,
        conn,
        kontekst=kontekst,
        zobowiazanie="zus-dra",
        okres="2026-03",
        rodzaj="skladka",
        data_decyzji="2027-04-01",
        doreczono=None,
        kwota="500",
        raty=[("2027-04-20", "500")],
    )

    decyzje_organu.zaplac(
        cfg_zaplaty, conn, kontekst=kontekst, decyzja_id=decyzja_id, rata_nr=1, data_wplaty="2027-04-19", kwota="500"
    )

    assert [w[1] for w in _rejestr_wplat(conn)] == ["skladki_zus_platnika"]
    assert [w[3] for w in _rejestr_wplat(conn)] == ["2026-03"]

_RATY_VAT_DWIE = [("2027-03-20", "6000"), ("2027-04-20", "6000")]


def _kartoteka_cit(
    conn: sqlite3.Connection, kontekst: Kontekst, czestotliwosc: CzestotliwoscZaliczek = "miesieczna"
) -> None:
    """Kartoteka CIT spółki od 1.01.2026. Z niej bierze się częstotliwość zaliczek, a od niej termin raty kwartalnej.
    Stawka CIT w tych testach nie wchodzi do wyników: terminy i odsetki od rat liczą się bez niej."""
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst,
        obowiazuje_od=date(2026, 1, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek=czestotliwosc,
        podstawa="przychód poniżej limitu dla podatnika mały",
    )


def _przed_0506(tmp_path):
    """Baza zmigrowana do 0505 włącznie, z podmiotem: decyzje dodaje się jak na produkcji sprzed zmiany."""
    katalog = tmp_path / "przed0506"
    katalog.mkdir()
    for plik in db.MIGRACJE_DIR.glob("*.sql"):
        if int(plik.name[:4]) < 506:
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0506.db")
    db.migruj(conn, katalog)
    oznacz_podmiot(conn)
    return conn, katalog


def test_migracja_0506_zostawia_raty_vat_i_przyjmuje_zaliczke_cit(tmp_path, kontekst):
    """Baza sprzed 0506 z decyzją VAT na dwie raty: po migracji raty zostają, a decyzja na zaliczkę CIT rozkłada
    zaległą zaliczkę CIT na raty. Stary schemat odrzuca `zaliczka-cit` już przy zapisie (CHECK z migracji 0230).

    Oczekiwane: 2 raty VAT po migracji, zaległość Zaliczka CIT zastąpiona jedną pozycją rat tej decyzji, a obie raty VAT
    zostają jako zaległości. Dziś: `decyzja_organu` zna tylko pięć zobowiązań, więc zapis CIT pada.
    """
    conn, katalog = _przed_0506(tmp_path)
    decyzje_organu.dodaj(
        _CFG,
        conn,
        kontekst=kontekst,
        zobowiazanie="vat",
        okres="2026-12",
        rodzaj="podatek",
        data_decyzji="2027-03-01",
        doreczono=None,
        kwota="12000",
        raty=_RATY_VAT_DWIE,
    )
    shutil.copy(
        db.MIGRACJE_DIR / "0506_decyzja_organu_zaliczka_cit.sql",
        katalog / "0506_decyzja_organu_zaliczka_cit.sql",
    )
    db.migruj(conn, katalog)
    (vat,) = decyzje_organu.lista(conn)
    assert len(vat.raty) == 2

    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )
    _kartoteka_cit(conn, kontekst)
    decyzja_cit = decyzje_organu.dodaj(
        _CFG,
        conn,
        kontekst=kontekst,
        zobowiazanie="zaliczka-cit",
        okres="2027-03",
        rodzaj="podatek",
        data_decyzji="2027-04-21",
        doreczono=None,
        kwota="20000",
        raty=[("2027-05-20", "20000")],
    )
    zaliczka_cit = Zaleglosc(
        obowiazek="Zaliczka CIT",
        czego_brak="wpłata",
        okres="2027-03",
        termin=date(2027, 4, 20),
        termin_ustawowy=date(2027, 4, 20),
        dni_po_terminie=0,
        brakuje=Decimal("20000"),
        zdanie="Zaliczka CIT za 2027-03.",
        naprawa="",
    )
    pozycje = uslugi_zaleglosci._przez_decyzje_organu(conn, [zaliczka_cit], date(2027, 6, 1))
    assert [p.czego_brak for p in pozycje if p.obowiazek == "Zaliczka CIT"] == [
        f"wpłata raty 1 decyzji {decyzja_cit}"
    ]
    assert len([p for p in pozycje if p.obowiazek == "VAT"]) == 2


def _zaliczka_cit_2027_01(*, termin: date) -> Zaleglosc:
    return Zaleglosc(
        obowiazek="Zaliczka CIT",
        czego_brak="wpłata",
        okres="2027-01",
        termin=termin,
        termin_ustawowy=termin,
        dni_po_terminie=0,
        brakuje=Decimal("20000"),
        zdanie="Zaliczka CIT za 2027-01.",
        naprawa="",
    )


def test_zaliczka_cit_decyzja_za_miesiac_obejmuje_czesc_pozycji_okresu(conn, kontekst):
    """Zaliczka CIT za 2027-01 (20 000 zł) i decyzja za 2027-03 na 5 000 zł w jednej racie: pozycja zostaje z resztą
    15 000 zł, a rata 5 000 zł jest osobną zaległością. Okres obrotowy to rok kalendarzowy 2027.

    Stary kod nie zna `zaliczka-cit`, więc zapis decyzji pada. Oczekiwane: dwie pozycje, reszta 15 000 zł i rata 5 000 zł.
    """
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )
    _kartoteka_cit(conn, kontekst)
    decyzja_id = decyzje_organu.dodaj(
        _CFG,
        conn,
        kontekst=kontekst,
        zobowiazanie="zaliczka-cit",
        okres="2027-03",
        rodzaj="podatek",
        data_decyzji="2027-04-21",
        doreczono=None,
        kwota="5000",
        raty=[("2027-05-20", "5000")],
    )
    pozycje = {
        p.czego_brak: p
        for p in uslugi_zaleglosci._przez_decyzje_organu(
            conn, [_zaliczka_cit_2027_01(termin=date(2027, 2, 22))], date(2027, 6, 1)
        )
    }
    assert set(pozycje) == {"wpłata", f"wpłata raty 1 decyzji {decyzja_id}"}
    assert pozycje["wpłata"].brakuje == Decimal("15000")
    assert pozycje[f"wpłata raty 1 decyzji {decyzja_id}"].brakuje == Decimal("5000")


def test_decyzja_cit_nie_rozbija_zaleglosci_z_okresem_rocznym(conn, kontekst):
    """Zaległość dopłaty z zeznania ma okres roczny `RRRR`, a decyzja na zaliczkę CIT jest w tym samym przebiegu.
    Dopasowanie po okresie obrotowym czyta miesiąc z pozycji, więc najpierw musi zadziałać zgodność obowiązku.

    Stary kod sprawdzał okres przed obowiązkiem: dla `"2026"` rzucał `ValueError` zamiast wyniku. Oczekiwane: zaległość zostaje
    bez zmian, a decyzja CIT jej nie obejmuje.
    """
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )
    _kartoteka_cit(conn, kontekst)
    decyzje_organu.dodaj(
        _CFG,
        conn,
        kontekst=kontekst,
        zobowiazanie="zaliczka-cit",
        okres="2027-03",
        rodzaj="podatek",
        data_decyzji="2027-04-21",
        doreczono=None,
        kwota="5000",
        raty=[("2027-05-20", "5000")],
    )
    pozycja = _zeznanie_2026()
    pozycje = uslugi_zaleglosci._przez_decyzje_organu(conn, [pozycja], date(2027, 6, 1))
    assert [(p.obowiazek, p.brakuje) for p in pozycje if p.obowiazek == "Dopłata z zeznania"] == [
        ("Dopłata z zeznania", Decimal("12000"))
    ]


def test_decyzja_za_miesiac_zdejmuje_transze_tego_miesiaca_a_nie_najstarsze(conn, kontekst):
    """Zaliczka CIT za 2027 w trzech transzach po 5 000 zł: styczeń (termin 22.02.2027), luty (22.03.2027),
    marzec (20.04.2027). Decyzja za marzec obejmuje 5 000 zł. Ta kwota schodzi z transzy marca, a transze stycznia
    i lutego zostają ze swoimi terminami, więc odsetki od nich liczą się od 22.02 i 22.03.

    Stary kod zdejmował najstarsze transze, czyli styczeń. Zostałyby terminy 22.03 i 20.04, a odsetki od 22.02 by znikły.
    Oczekiwane: zostają transze z terminami 22.02.2027 i 22.03.2027, po 5 000 zł każda.
    """
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )
    _kartoteka_cit(conn, kontekst)
    decyzje_organu.dodaj(
        _CFG,
        conn,
        kontekst=kontekst,
        zobowiazanie="zaliczka-cit",
        okres="2027-03",
        rodzaj="podatek",
        data_decyzji="2027-04-21",
        doreczono=None,
        kwota="5000",
        raty=[("2027-05-20", "5000")],
    )
    zaliczka = Zaleglosc(
        obowiazek="Zaliczka CIT",
        czego_brak="wpłata",
        okres="2027-01",
        termin=date(2027, 2, 22),
        termin_ustawowy=date(2027, 2, 22),
        dni_po_terminie=0,
        brakuje=Decimal("15000"),
        zdanie="Zaliczka CIT za 2027-01.",
        naprawa="",
        transze=(
            (date(2027, 2, 22), Decimal("5000")),
            (date(2027, 3, 22), Decimal("5000")),
            (date(2027, 4, 20), Decimal("5000")),
        ),
    )
    pozycje = uslugi_zaleglosci._przez_decyzje_organu(conn, [zaliczka], date(2027, 6, 1))
    # Po decyzji zostają dwie zaległości z obowiązkiem „Zaliczka CIT”: reszta zaliczki za 2027-01 i rata 1 decyzji
    # za 2027-03. Rata nie jest duplikatem, tylko osobnym długiem, więc test wybiera każdą po okresie.
    # Liczby: 15 000 zł − transza marca 5 000 zł = 10 000 zł reszty; rata 5 000 zł z terminem 20.04.2027 (art. 47 § 3 OP).
    (reszta,) = [p for p in pozycje if p.obowiazek == "Zaliczka CIT" and p.okres == "2027-01"]
    (rata,) = [p for p in pozycje if p.obowiazek == "Zaliczka CIT" and p.okres == "2027-03"]
    assert reszta.brakuje == Decimal("10000")
    assert reszta.transze == ((date(2027, 2, 22), Decimal("5000")), (date(2027, 3, 22), Decimal("5000")))
    assert rata.brakuje == Decimal("5000")
    assert rata.termin == date(2027, 4, 20)


def test_pozycja_raty_cit_liczy_odsetki_do_dnia_cit8(conn, kontekst):
    """Niezapłacona rata 5 000 zł na zaliczkę CIT za 2027-03 (termin 20.04.2027, decyzja z 21.04.2027). Dziś 1.07.2028,
    CIT-8 za 2027 nie złożony, więc odsetki kończą się w dniu terminu CIT-8: 31.03.2028 (art. 53a OP).

    Liczba: od 20.04.2027 do 31.03.2028 jest 346 dni. 5 000 × 10,5 % × 346 / 365 = 497,67 zł, czyli 498 zł. Stary kod
    nie ustawiał `odsetki_do` dla rat, więc liczył do dziś: 5 000 × 10,5 % × 438 / 365 = 630 zł.
    Oczekiwane: odsetki 498 zł.
    """
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )
    _kartoteka_cit(conn, kontekst)
    decyzje_organu.dodaj(
        _CFG,
        conn,
        kontekst=kontekst,
        zobowiazanie="zaliczka-cit",
        okres="2027-03",
        rodzaj="podatek",
        data_decyzji="2027-04-21",
        doreczono=None,
        kwota="5000",
        raty=[("2027-05-20", "5000")],
    )
    dzisiaj = date(2028, 7, 1)

    raty = [
        p for p in uslugi_zaleglosci._pozycje_rat(conn, decyzje_organu.lista(conn)[0], dzisiaj) if p.obowiazek == "Zaliczka CIT"
    ]

    assert [(p.termin, p.odsetki) for p in raty] == [(date(2027, 4, 20), Decimal("498"))]


def test_kwartalna_zaliczka_cit_ma_termin_od_ostatniego_miesiaca_kwartalu(conn, kontekst):
    """Kwartalna zaliczka CIT za 2027-01 (I kwartał) płacona jest 20. dnia po kwartale: za I kwartał to 20.04.2027
    (art. 25 ust. 1c CIT). Decyzja wpisana za styczeń musi więc mieć termin zaległości 20.04.2027, a nie 20.02.2027,
    który wynikałby z samego miesiąca.

    Stary kod bierze termin z miesiąca decyzji (`_termin_art_47_par_3` z `okres=2027-01`), więc raty kończą się
    20.02.2027 i odsetki liczą się o dwa miesiące za długo. Oczekiwane: termin 20.04.2027.
    Dziś 1.07.2028, rata 5 000 zł: 5 000 × 10,5 % × (dni od 20.04.2027 do 31.03.2028 = 346) / 365 = 498 zł.
    """
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )
    _kartoteka_cit(conn, kontekst, "kwartalna")
    decyzje_organu.dodaj(
        _CFG,
        conn,
        kontekst=kontekst,
        zobowiazanie="zaliczka-cit",
        okres="2027-01",
        rodzaj="podatek",
        data_decyzji="2027-02-21",
        doreczono=None,
        kwota="5000",
        raty=[("2027-03-20", "5000")],
    )

    raty = [
        p
        for p in uslugi_zaleglosci._pozycje_rat(conn, decyzje_organu.lista(conn)[0], date(2028, 7, 1))
        if p.obowiazek == "Zaliczka CIT"
    ]

    assert [(p.okres, p.termin, p.odsetki) for p in raty] == [("2027-01", date(2027, 4, 20), Decimal("498"))]


def test_decyzja_za_miesiac_dzielacy_dwa_okresy_odejmuje_kwote_raz(conn, kontekst):
    """Okres A 1.01–15.03.2027 i okres B 16.03–31.12.2027 dzielą marzec. Zaległości CIT: pozycja A (styczeń) 10 000 zł
    i pozycja B (październik) 8 000 zł. Decyzja za marzec na 5 000 zł pasuje do obu, ale odejmuje się od jednej:
    od pozycji A zostaje 5 000 zł, B bez zmian 8 000 zł, rata decyzji 5 000 zł. Razem 18 000 zł.

    Stary kod odejmował kwotę od każdej pasującej pozycji: A 5 000 zł, B 3 000 zł, rata 5 000 zł, razem 13 000 zł.
    Oczekiwane: suma pozycji CIT razem z ratą to 18 000 zł; pozycja B zostaje na 8 000 zł.
    """
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst,
        nazwa="2027 I",
        data_od=date(2027, 1, 1),
        data_do=date(2027, 3, 15),
        podstawa_zamkniecia="przeksztalcenie",
    )
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027 II", data_od=date(2027, 3, 16), data_do=date(2027, 12, 31)
    )
    _kartoteka_cit(conn, kontekst)
    decyzje_organu.dodaj(
        _CFG,
        conn,
        kontekst=kontekst,
        zobowiazanie="zaliczka-cit",
        okres="2027-03",
        rodzaj="podatek",
        data_decyzji="2027-04-21",
        doreczono=None,
        kwota="5000",
        raty=[("2027-05-20", "5000")],
    )

    def _pozycja(okres: str, termin: date, brakuje: str) -> Zaleglosc:
        return Zaleglosc(
            obowiazek="Zaliczka CIT",
            czego_brak="wpłata",
            okres=okres,
            termin=termin,
            termin_ustawowy=termin,
            dni_po_terminie=0,
            brakuje=Decimal(brakuje),
            zdanie=f"Zaliczka CIT za {okres}.",
            naprawa="",
        )

    pozycje = uslugi_zaleglosci._przez_decyzje_organu(
        conn,
        [_pozycja("2027-01", date(2027, 2, 22), "10000"), _pozycja("2027-10", date(2027, 11, 22), "8000")],
        date(2028, 1, 10),
    )

    cit = [p for p in pozycje if p.obowiazek == "Zaliczka CIT"]
    assert sum((p.brakuje for p in cit), Decimal("0")) == Decimal("18000")
    assert [p.brakuje for p in cit if p.okres == "2027-10"] == [Decimal("8000")]


def test_decyzja_cit_za_miesiac_bez_okresu_obrotowego_jest_odmowa(conn, kontekst):
    """Zaliczka CIT za miesiąc, który nie należy do żadnego okresu obrotowego, nie może być zapisana. Bez okresu
    nie wiadomo, do kiedy liczyć odsetki od jej rat (CIT-8 z końca okresu), a zgadywanie byłoby błędem.

    Stary kod przyjmował taki zapis, a dopiero liczenie zaległości rzucało wyjątek i wywracało całą listę. Oczekiwane:
    `NieprawidloweDaneError` z kodem `decyzja.okres_bez_okresu` i zero wierszy w tabeli decyzji.
    """
    with pytest.raises(NieprawidloweDaneError) as blad:
        decyzje_organu.dodaj(
            _CFG,
            conn,
            kontekst=kontekst,
            zobowiazanie="zaliczka-cit",
            okres="2027-03",
            rodzaj="podatek",
            data_decyzji="2027-04-21",
            doreczono=None,
            kwota="5000",
            raty=[("2027-05-20", "5000")],
        )

    assert blad.value.kod == "decyzja.okres_bez_okresu"
    assert decyzje_organu.lista(conn) == ()


def test_decyzja_cit_z_kartoteka_nie_trafia_do_nie_sprawdzono(conn, kontekst):
    """Przy kartotece CIT i okresie obrotowym powód braku jest `None`, więc decyzja się stosuje i nic nie idzie
    na listę `nie_sprawdzono`. Pozycja 20 000 zł minus decyzja 5 000 zł daje 15 000 zł, rata 5 000 zł.

    Stary kod zapisywał wpis do `nie_sprawdzono` przez słownik powodów czytany ponownie w pętli, co mypy uznało za
    możliwe `None`. Oczekiwane: `nie_sprawdzono` puste, pozycja 15 000 zł i rata 5 000 zł.
    """
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )
    _kartoteka_cit(conn, kontekst)
    decyzje_organu.dodaj(
        _CFG,
        conn,
        kontekst=kontekst,
        zobowiazanie="zaliczka-cit",
        okres="2027-03",
        rodzaj="podatek",
        data_decyzji="2027-04-21",
        doreczono=None,
        kwota="5000",
        raty=[("2027-05-20", "5000")],
    )
    nie_sprawdzono: list[uslugi_zaleglosci.Nieustalone] = []

    pozycje = uslugi_zaleglosci._przez_decyzje_organu(
        conn, [_zaliczka_cit_2027_01(termin=date(2027, 2, 22))], date(2027, 6, 1), nie_sprawdzono
    )

    assert nie_sprawdzono == []
    assert sorted(p.brakuje for p in pozycje) == [Decimal("5000"), Decimal("15000")]


def test_decyzja_cit_bez_kartoteki_nie_wywraca_zaleglosci(conn, kontekst):
    """Decyzja zapisana, gdy spółka miała kartotekę CIT, a potem kartoteki zabrakło, nie wywraca listy zaległości.

    Częstotliwość zaliczek z kartoteki wyznacza termin raty, więc bez niej decyzji nie da się rozstrzygnąć. Program
    jej nie stosuje: zaliczka CIT za 2027-01 zostaje w pełnej kwocie 20 000 zł, a na liście jest wpis do rozstrzygnięcia
    z powodem o kartotece CIT. Z decyzją 5 000 zł pozycja wyniosłaby 15 000 zł; tej kwoty program nie podaje.

    Stary kod czytał częstotliwość w `_pozycje_rat` i rzucał `PodatkiError` z całej funkcji, więc lista się nie otwierała.
    Oczekiwane: brak wyjątku, pozycja 20 000 zł, jeden wpis `nie_sprawdzono` dla zaliczki CIT z "kartoteki CIT" w powodzie.
    """
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )
    _kartoteka_cit(conn, kontekst)
    decyzje_organu.dodaj(
        _CFG,
        conn,
        kontekst=kontekst,
        zobowiazanie="zaliczka-cit",
        okres="2027-03",
        rodzaj="podatek",
        data_decyzji="2027-04-21",
        doreczono=None,
        kwota="5000",
        raty=[("2027-05-20", "5000")],
    )
    conn.execute("DELETE FROM profil_cit")
    nie_sprawdzono: list[uslugi_zaleglosci.Nieustalone] = []

    pozycje = uslugi_zaleglosci._przez_decyzje_organu(
        conn, [_zaliczka_cit_2027_01(termin=date(2027, 2, 22))], date(2027, 6, 1), nie_sprawdzono
    )

    assert [(p.obowiazek, p.brakuje) for p in pozycje if p.obowiazek == "Zaliczka CIT"] == [
        ("Zaliczka CIT", Decimal("20000"))
    ]
    assert [n.okres for n in nie_sprawdzono if "kartoteki CIT" in n.powod] == ["2027-03"]


def test_decyzja_cit_bez_kartoteki_jest_odmowa(conn, kontekst):
    """Zaliczka CIT za miesiąc z okresem obrotowym, ale bez kartoteki CIT spółki. Częstotliwość zaliczek (a z niej termin
    raty kwartalnej) czyta się z kartoteki, więc zapis odmawia przed wpisem. Inaczej jedna taka decyzja wywracałaby całą
    listę zaległości.

    Stary kod zapisywał decyzję, a `PodatkiError` wychodził dopiero przy liczeniu zaległości. Oczekiwane:
    `NieprawidloweDaneError` z kodem `decyzja.brak_kartoteki_cit` i zero wierszy w tabeli decyzji.
    """
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        decyzje_organu.dodaj(
            _CFG,
            conn,
            kontekst=kontekst,
            zobowiazanie="zaliczka-cit",
            okres="2027-03",
            rodzaj="podatek",
            data_decyzji="2027-04-21",
            doreczono=None,
            kwota="5000",
            raty=[("2027-05-20", "5000")],
        )

    assert blad.value.kod == "decyzja.brak_kartoteki_cit"
    assert decyzje_organu.lista(conn) == ()


def test_zaliczka_cit_dopasowuje_sie_po_okresie_obrotowym_a_nie_roku(conn, kontekst):
    """Okres obrotowy 1.07.2026–30.06.2027. Zaliczka CIT za 2026-10 i decyzja za 2027-03 leżą w tym samym okresie,
    więc decyzja obejmuje część pozycji tak jak przy roku kalendarzowym. Porównanie roku dałoby brak dopasowania
    (2026 ≠ 2027), a decyzja zostałaby bez skutku.

    Stary kod nie zna `zaliczka-cit`. Oczekiwane: reszta 15 000 zł i rata 5 000 zł.
    """
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026/2027", data_od=date(2026, 7, 1), data_do=date(2027, 6, 30)
    )
    _kartoteka_cit(conn, kontekst)
    decyzja_id = decyzje_organu.dodaj(
        _CFG,
        conn,
        kontekst=kontekst,
        zobowiazanie="zaliczka-cit",
        okres="2027-03",
        rodzaj="podatek",
        data_decyzji="2027-04-21",
        doreczono=None,
        kwota="5000",
        raty=[("2027-05-20", "5000")],
    )
    pozycja = Zaleglosc(
        obowiazek="Zaliczka CIT",
        czego_brak="wpłata",
        okres="2026-10",
        termin=date(2026, 11, 20),
        termin_ustawowy=date(2026, 11, 20),
        dni_po_terminie=0,
        brakuje=Decimal("20000"),
        zdanie="Zaliczka CIT za 2026-10.",
        naprawa="",
    )
    pozycje = {
        p.czego_brak: p for p in uslugi_zaleglosci._przez_decyzje_organu(conn, [pozycja], date(2027, 6, 1))
    }
    assert set(pozycje) == {"wpłata", f"wpłata raty 1 decyzji {decyzja_id}"}
    assert pozycje["wpłata"].brakuje == Decimal("15000")
    assert pozycje[f"wpłata raty 1 decyzji {decyzja_id}"].brakuje == Decimal("5000")
