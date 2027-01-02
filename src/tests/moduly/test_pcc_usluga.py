"""Usługa PCC na bazie z migracjami: zapis, wycofanie, odmowy, dziennik i zobowiązania.

Zegar stoi na 10.11.2026, a oczekiwane wartości są z przykładów usługi i z przepisów PCC.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.pcc import baza
from eliczydlo.moduly.pcc import operacje as pcc_operacje
from eliczydlo.moduly.pcc import usluga
from eliczydlo.moduly.pcc.dane import (
    CzasUzywania,
    FormaUmowy,
    PodgladCzynnosci,
    Pozyczkodawca,
    Rodzaj,
    RodzajZmiany,
    WycofajCzynnosc,
    WynikCzynnosci,
    ZapiszCzynnosc,
)
from eliczydlo.moduly.pcc.reguly import wybor_dla
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.wejscie_danych import z_tekstow
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik import kodek
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.dziennik import wpisy_polecenia
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.wybor import Stan
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import ID_POLECENIA_TESTOWY, baza_testowa, firma_testowa, kontekst_testowy
from tests.moduly.pcc_przepisy import PrzepisyPcc

WARSZAWA = ZoneInfo("Europe/Warsaw")


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "pcc.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    zegar = Zegar(datetime(2026, 11, 10, 12, 0, tzinfo=WARSZAWA))
    return replace(kontekst_testowy(conn), przepisy=PrzepisyPcc(), zegar=zegar)


def _zapis(k: Kontekst, dzien: date, wartosc: str) -> WynikCzynnosci:
    return usluga.zapisz_czynnosc(k, ZapiszCzynnosc(Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ, dzien, Decimal(wartosc)))


def test_zapis_z_dnia_z_przyszlosci_jest_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _zapis(k, date(2026, 11, 11), "3000.50")
    assert blad.value.kod == "pcc.dzien_z_przyszlosci"


def test_zapis_z_dzisiejszego_dnia_przechodzi(k: Kontekst) -> None:
    wynik = _zapis(k, date(2026, 11, 10), "3000.50")
    assert wynik.czynnosc.podatek == Decimal("60")


@pytest.mark.parametrize("wartosc", ["0", "-5", "3000.005"], ids=["zero", "ujemna", "ulamek-grosza"])
def test_wartosc_niedodatnia_lub_ulamek_grosza_jest_odmowa(k: Kontekst, wartosc: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _zapis(k, date(2026, 11, 10), wartosc)
    assert blad.value.kod == "pcc.wartosc_niedodatnia"


def test_zwolnienie_daje_zero_bez_terminu_i_bez_zobowiazania(k: Kontekst) -> None:
    wynik = _zapis(k, date(2026, 11, 10), "3000.00")
    assert wynik.czynnosc.podatek == Decimal("0")
    assert wynik.czynnosc.termin is None
    assert usluga.zobowiazania(k, Okres.miesiac(2026, 11)) == ()


def test_zapis_pokazuje_w_liscie_podatek_i_termin(k: Kontekst) -> None:
    _zapis(k, date(2026, 11, 10), "3000.50")
    lista = usluga.lista_czynnosci(k).wiersze
    assert len(lista) == 1
    assert lista[0].podatek == Decimal("60")
    assert lista[0].termin is not None
    assert lista[0].termin.dzien == date(2026, 11, 24)


def test_zobowiazanie_za_listopad_dla_przykladu_3_to_jedna_pozycja_60_zl(k: Kontekst) -> None:
    wynik = _zapis(k, date(2026, 11, 10), "3000.50")
    zobowiazania = usluga.zobowiazania(k, Okres.miesiac(2026, 11))
    assert len(zobowiazania) == 1
    zobowiazanie = zobowiazania[0]
    assert zobowiazanie.klucz == "pcc.zaplata"
    assert zobowiazanie.kwota == Decimal("60")
    assert zobowiazanie.termin.dzien == date(2026, 11, 24)
    assert zobowiazanie.encja == "czynnosc_cywilnoprawna"
    assert zobowiazanie.encja_id == str(wynik.czynnosc.id)
    # Bez wpłat i bez deklaracji cała kwota zostaje do zapłaty, a pozycja nie jest załatwiona.
    assert zobowiazanie.zostalo == Decimal("60")
    assert zobowiazanie.zalatwiono is None


def test_zobowiazanie_nie_pojawia_sie_poza_okresem(k: Kontekst) -> None:
    _zapis(k, date(2026, 11, 10), "3000.50")
    assert usluga.zobowiazania(k, Okres.miesiac(2026, 12)) == ()


def test_zakup_z_25_03_jest_w_kwietniu_a_nie_w_marcu(k: Kontekst) -> None:
    kk = replace(k, zegar=Zegar(datetime(2027, 4, 30, 12, 0, tzinfo=WARSZAWA)))
    wynik = _zapis(kk, date(2027, 3, 25), "3000.50")
    assert wynik.czynnosc.podatek == Decimal("60")
    assert usluga.zobowiazania(kk, Okres.miesiac(2027, 3)) == ()
    [zobowiazanie] = usluga.zobowiazania(kk, Okres.miesiac(2027, 4))
    assert zobowiazanie.kwota == Decimal("60")
    assert zobowiazanie.termin.dzien == date(2027, 4, 8)
    assert zobowiazanie.encja_id == str(wynik.czynnosc.id)


def test_termin_przesuniety_z_konca_miesiaca_wchodzi_do_nastepnego(k: Kontekst) -> None:
    # Termin 31.01.2027 wypada w niedzielę, więc przechodzi na 1.02.2027 i pozycja jest w lutym.
    kk = replace(k, zegar=Zegar(datetime(2027, 1, 17, 12, 0, tzinfo=WARSZAWA)))
    _zapis(kk, date(2027, 1, 17), "3000.50")
    assert usluga.zobowiazania(kk, Okres.miesiac(2027, 1)) == ()
    [zobowiazanie] = usluga.zobowiazania(kk, Okres.miesiac(2027, 2))
    assert zobowiazanie.termin.dzien == date(2027, 2, 1)


def test_przeniesiona_czynnosc_bez_obliczenia_nie_idzie_na_liste(k: Kontekst, conn: sqlite3.Connection) -> None:
    # Czynność przeniesiona ze starego programu ma wiersz bez obliczenia, więc nie ma ani podatku, ani terminu.
    conn.execute(
        "INSERT INTO czynnosc_cywilnoprawna (rodzaj, dzien, wartosc_gr, obliczenie_id, utworzono) VALUES (?, ?, ?, NULL, ?)",
        ("ZAKUP_OD_OSOBY_PRYWATNEJ", "2026-11-10", 300000, chwila_utc(datetime(2026, 11, 10, 12, 0, tzinfo=WARSZAWA))),
    )
    assert usluga.zobowiazania(k, Okres.miesiac(2026, 11)) == ()


def test_umowa_spolki_w_akcie_notarialnym_nie_ma_terminu_ani_zobowiazania(k: Kontekst) -> None:
    # Przy akcie płaci podatek notariusz, więc firma nie ma terminu i pozycji na liście.
    kk = _spolka_z_przepisami(k)
    wynik = usluga.zapisz_czynnosc(
        kk,
        ZapiszCzynnosc(
            Rodzaj.UMOWA_SPOLKI,
            date(2026, 11, 10),
            Decimal("5000.00"),
            forma_umowy=FormaUmowy.AKT_NOTARIALNY,
            oplaty=Decimal("100.00"),
        ),
    )
    assert wynik.czynnosc.termin is None
    assert usluga.zobowiazania(kk, Okres.miesiac(2026, 11)) == ()


def test_wycofanie_zdejmuje_z_listy_i_zobowiazan_a_drugie_daje_odmowe(k: Kontekst) -> None:
    wynik = _zapis(k, date(2026, 11, 10), "3000.50")
    usluga.wycofaj_czynnosc(k, WycofajCzynnosc(wynik.czynnosc.id, "pomyłka w kwocie"))
    assert usluga.lista_czynnosci(k).wiersze == ()
    assert usluga.zobowiazania(k, Okres.miesiac(2026, 11)) == ()
    with pytest.raises(Odmowa) as blad:
        usluga.wycofaj_czynnosc(k, WycofajCzynnosc(wynik.czynnosc.id, "drugi raz"))
    assert blad.value.kod == "pcc.juz_wycofana"


def test_wycofanie_bez_powodu_odmawia_w_warstwie_operacji(k: Kontekst) -> None:
    # Pusty powód to pole obowiązkowe, więc zatrzymuje je warstwa operacji, zanim dojdzie do usługi.
    wynik = _zapis(k, date(2026, 11, 10), "3000.50")
    wycofaj = Rejestr(moduly=(pcc_operacje,)).operacja("pcc.czynnosc_wycofaj")
    bledy = z_tekstow(wycofaj, {"czynnosc_id": str(wynik.czynnosc.id), "powod": "   "}, {})
    assert isinstance(bledy, tuple)
    assert [(odmowa.kod, odmowa.pole) for odmowa in bledy] == [("operacje.brak_pola", "powod")]


def test_wycofanie_nieznanego_numeru_jest_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.wycofaj_czynnosc(k, WycofajCzynnosc(999, "nie ma takiej"))
    assert blad.value.kod == "pcc.nieznana_czynnosc"


def test_dziennik_ma_jeden_wpis_na_zapis_i_jeden_na_wycofanie(k: Kontekst, conn: sqlite3.Connection) -> None:
    wynik = _zapis(k, date(2026, 11, 10), "3000.50")
    usluga.wycofaj_czynnosc(k, WycofajCzynnosc(wynik.czynnosc.id, "pomyłka w kwocie"))
    wpisy = wpisy_polecenia(conn, ID_POLECENIA_TESTOWY)
    assert [wpis.operacja for wpis in wpisy] == ["pcc.czynnosc_zapisz", "pcc.czynnosc_wycofaj"]
    assert wpisy[1].powod == "pomyłka w kwocie"


def test_baza_nie_pozwala_usunac_zapisanej_czynnosci(k: Kontekst, conn: sqlite3.Connection) -> None:
    _zapis(k, date(2026, 11, 10), "3000.50")
    with pytest.raises(sqlite3.IntegrityError, match="baza.zapis_nieusuwalny"):
        conn.execute("DELETE FROM czynnosc_cywilnoprawna")


SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)


SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)


def _spolka_z_przepisami(k: Kontekst, cechy: Cechy = SPOLKA_CYWILNA) -> Kontekst:
    # Firma spółki i prawdziwe przepisy, bo reguły zmiany i pożyczki ujawnionej czytają klucze spoza `PrzepisyPcc`.
    firma = replace(firma_testowa(), okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),))
    return replace(k, firma=firma, przepisy=wczytaj_przepisy())


def test_rodzaje_pokazuja_zakup_liczony_a_zmiana_dla_jdg_nie_dotyczy(k: Kontekst) -> None:
    stany = {r.rodzaj: r.dostepnosc.stan for r in usluga.rodzaje(k, date(2026, 11, 10))}
    assert stany[Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ] is Stan.LICZY
    assert stany[Rodzaj.POZYCZKA_UJAWNIONA] is Stan.LICZY
    assert stany[Rodzaj.ZMIANA_UMOWY_SPOLKI] is Stan.NIE_DOTYCZY


def test_kazdy_rodzaj_ma_nazwe_i_regule() -> None:
    for rodzaj in Rodzaj:
        assert usluga.nazwa_rodzaju(rodzaj)
        assert wybor_dla(rodzaj).klucz.startswith("pcc.")


def test_zmiana_umowy_spolki_zapisuje_i_odczytuje_pola_uzywania(k: Kontekst) -> None:
    kk = _spolka_z_przepisami(k)
    wynik = usluga.zapisz_czynnosc(
        kk,
        ZapiszCzynnosc(
            Rodzaj.ZMIANA_UMOWY_SPOLKI,
            date(2026, 11, 10),
            Decimal("50000.00"),
            forma_umowy=FormaUmowy.PISEMNA,
            oplaty=Decimal("0.00"),
            rodzaj_zmiany=RodzajZmiany.UZYWANIE_NIEODPLATNE,
            czas_uzywania=CzasUzywania.OKRESLONY,
        ),
    )
    # Przy nieodpłatnym używaniu nic się nie odlicza: 50 000 x 0,04 = 2000, x 0,005 = 10 zł.
    assert wynik.czynnosc.podatek == Decimal("10")
    assert wynik.czynnosc.termin is not None
    assert wynik.czynnosc.termin.dzien == date(2026, 11, 24)
    # Wynik zapisu niesie termin tak jak kolumna listy, bo strona i wiersz poleceń biorą to samo zdanie
    assert wynik.zdanie == "Zapisano czynność z 10.11.2026. Podatek: 10,00 zł. Termin zapłaty: 24.11.2026."
    wiersz = baza.wczytaj(kk.conn, wynik.id)
    assert wiersz is not None
    assert wiersz.dane.rodzaj is Rodzaj.ZMIANA_UMOWY_SPOLKI
    assert wiersz.dane.forma_umowy is FormaUmowy.PISEMNA
    assert wiersz.dane.oplaty == Decimal("0.00")
    assert wiersz.dane.rodzaj_zmiany is RodzajZmiany.UZYWANIE_NIEODPLATNE
    assert wiersz.dane.czas_uzywania is CzasUzywania.OKRESLONY
    assert [czynnosc.id for czynnosc in usluga.lista_czynnosci(kk).wiersze] == [wynik.id]


def test_uzywanie_bez_pola_oplat_zapisuje_sie_na_10_zl(k: Kontekst) -> None:
    # Formularz nie pyta o opłaty przy nieodpłatnym używaniu, więc zapis bez nich musi przejść
    kk = _spolka_z_przepisami(k)
    wynik = usluga.zapisz_czynnosc(
        kk,
        ZapiszCzynnosc(
            Rodzaj.ZMIANA_UMOWY_SPOLKI,
            date(2026, 11, 10),
            Decimal("50000.00"),
            forma_umowy=FormaUmowy.PISEMNA,
            rodzaj_zmiany=RodzajZmiany.UZYWANIE_NIEODPLATNE,
            czas_uzywania=CzasUzywania.OKRESLONY,
        ),
    )
    assert wynik.czynnosc.podatek == Decimal("10")
    assert wynik.czynnosc.termin is not None
    assert wynik.czynnosc.termin.dzien == date(2026, 11, 24)


def test_uzywanie_z_oplatami_wiekszymi_od_zera_jest_odmowa(k: Kontekst) -> None:
    kk = _spolka_z_przepisami(k)
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_czynnosc(
            kk,
            ZapiszCzynnosc(
                Rodzaj.ZMIANA_UMOWY_SPOLKI,
                date(2026, 11, 10),
                Decimal("50000.00"),
                forma_umowy=FormaUmowy.AKT_NOTARIALNY,
                oplaty=Decimal("500.00"),
                rodzaj_zmiany=RodzajZmiany.UZYWANIE_NIEODPLATNE,
                czas_uzywania=CzasUzywania.OKRESLONY,
            ),
        )
    assert (blad.value.kod, blad.value.pole) == ("pcc.oplaty_bez_odliczenia", "oplaty")


def test_uzywanie_w_akcie_nie_ma_terminu_ani_zobowiazania(k: Kontekst) -> None:
    # Podatek pobiera notariusz, więc lista zobowiązań nie może każdego wspólnika wzywać do zapłaty drugi raz.
    kk = _spolka_z_przepisami(k)
    wynik = usluga.zapisz_czynnosc(
        kk,
        ZapiszCzynnosc(
            Rodzaj.ZMIANA_UMOWY_SPOLKI,
            date(2026, 11, 10),
            Decimal("50000.00"),
            forma_umowy=FormaUmowy.AKT_NOTARIALNY,
            rodzaj_zmiany=RodzajZmiany.UZYWANIE_NIEODPLATNE,
            czas_uzywania=CzasUzywania.OKRESLONY,
        ),
    )
    assert wynik.czynnosc.podatek == Decimal("10")
    assert wynik.czynnosc.termin is None
    assert wynik.zdanie == "Zapisano czynność z 10.11.2026. Podatek: 10,00 zł. Podatek pobiera notariusz."
    assert usluga.zobowiazania(kk, Okres.miesiac(2026, 11)) == ()


def test_uzywanie_bez_formy_niczego_nie_zapisuje(k: Kontekst) -> None:
    kk = _spolka_z_przepisami(k)
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_czynnosc(
            kk,
            ZapiszCzynnosc(
                Rodzaj.ZMIANA_UMOWY_SPOLKI,
                date(2026, 11, 10),
                Decimal("50000.00"),
                rodzaj_zmiany=RodzajZmiany.UZYWANIE_NIEODPLATNE,
                czas_uzywania=CzasUzywania.OKRESLONY,
            ),
        )
    assert (blad.value.kod, blad.value.pole) == ("pcc.brak_formy_umowy", "forma_umowy")
    assert usluga.lista_czynnosci(kk).wiersze == ()


def test_pozyczka_ujawniona_zapisuje_i_odczytuje_dzien_umowy(k: Kontekst) -> None:
    kk = replace(k, przepisy=wczytaj_przepisy())
    wynik = usluga.zapisz_czynnosc(
        kk,
        ZapiszCzynnosc(
            Rodzaj.POZYCZKA_UJAWNIONA,
            date(2026, 11, 10),
            Decimal("10000.00"),
            pozyczkodawca=Pozyczkodawca.INNY,
            dzien_umowy=date(2026, 10, 1),
            podatek_zaplacony=False,
        ),
    )
    # Ręcznie: 10 000 x 0,20 = 2000 zł, termin 14 dni od umowy 1.10.2026 to 15.10.2026.
    assert wynik.czynnosc.podatek == Decimal("2000")
    assert wynik.czynnosc.termin is not None
    assert wynik.czynnosc.termin.dzien == date(2026, 10, 15)
    wiersz = baza.wczytaj(kk.conn, wynik.id)
    assert wiersz is not None
    assert wiersz.dane.rodzaj is Rodzaj.POZYCZKA_UJAWNIONA
    assert wiersz.dane.dzien_umowy == date(2026, 10, 1)
    assert wiersz.dane.pozyczkodawca is Pozyczkodawca.INNY


def test_pozyczka_ujawniona_po_koncu_pieciu_lat_liczy_termin_od_powolania(k: Kontekst) -> None:
    kk = replace(k, przepisy=wczytaj_przepisy(), zegar=Zegar(datetime(2032, 1, 15, 12, 0, tzinfo=WARSZAWA)))
    wynik = usluga.zapisz_czynnosc(
        kk,
        ZapiszCzynnosc(
            Rodzaj.POZYCZKA_UJAWNIONA,
            date(2032, 1, 15),
            Decimal("10000.00"),
            pozyczkodawca=Pozyczkodawca.INNY,
            dzien_umowy=date(2026, 3, 10),
            podatek_zaplacony=False,
        ),
    )
    # Powołanie 15.01.2032 jest po 31.12.2031, więc termin to 14 dni od powołania: 29.01.2032.
    assert wynik.czynnosc.termin is not None
    assert wynik.czynnosc.termin.dzien == date(2032, 1, 29)


def test_pole_innego_rodzaju_jest_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_czynnosc(
            k,
            ZapiszCzynnosc(
                Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ,
                date(2026, 11, 10),
                Decimal("3000.50"),
                rodzaj_zmiany=RodzajZmiany.WKLAD,
            ),
        )
    assert blad.value.kod == "pcc.pole_nie_dotyczy"
    assert blad.value.pole == "rodzaj_zmiany"


def test_podatek_zaplacony_zapisuje_sie_i_przechodzi_przez_cofniecie(k: Kontekst, conn: sqlite3.Connection) -> None:
    kk = replace(k, przepisy=wczytaj_przepisy())
    wynik = usluga.zapisz_czynnosc(
        kk,
        ZapiszCzynnosc(
            Rodzaj.POZYCZKA_UJAWNIONA,
            date(2026, 11, 10),
            Decimal("10000.00"),
            pozyczkodawca=Pozyczkodawca.INNY,
            dzien_umowy=date(2026, 10, 1),
            podatek_zaplacony=True,
        ),
    )
    wiersz = baza.wczytaj(conn, wynik.id)
    assert wiersz is not None
    assert wiersz.dane.podatek_zaplacony is True
    usluga.wycofaj_czynnosc(kk, WycofajCzynnosc(wynik.id, "pomyłka w pytaniu"))
    # Wiersz cofający powtarza dane cofanego, w tym zapłacony podatek.
    cofajacy = conn.execute("SELECT podatek_zaplacony FROM czynnosc_cywilnoprawna WHERE cofa_id = ?", (wynik.id,))
    assert cofajacy.fetchone() == (1,)


def test_podatek_zaplacony_przy_zakupie_jest_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_czynnosc(
            k,
            ZapiszCzynnosc(
                Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ,
                date(2026, 11, 10),
                Decimal("3000.50"),
                podatek_zaplacony=True,
            ),
        )
    assert (blad.value.kod, blad.value.pole) == ("pcc.pole_nie_dotyczy", "podatek_zaplacony")


def _podwyzszenie_zoo(
    forma: FormaUmowy = FormaUmowy.PISEMNA,
    rodzaj_zmiany: RodzajZmiany = RodzajZmiany.PODWYZSZENIE_KAPITALU,
    przewidziane_w_umowie: bool | None = None,
) -> ZapiszCzynnosc:
    return ZapiszCzynnosc(
        Rodzaj.ZMIANA_UMOWY_SPOLKI,
        date(2026, 11, 10),
        Decimal("10000.00"),
        forma_umowy=forma,
        oplaty=Decimal("0.00"),
        rodzaj_zmiany=rodzaj_zmiany,
        czesc_zwolniona=Decimal("0.00"),
        przewidziane_w_umowie=przewidziane_w_umowie,
    )


def test_przewidziane_w_umowie_zapisuje_sie_i_przechodzi_przez_cofniecie(k: Kontekst, conn: sqlite3.Connection) -> None:
    kk = _spolka_z_przepisami(k, SPOLKA_ZOO)
    wynik = usluga.zapisz_czynnosc(kk, _podwyzszenie_zoo(przewidziane_w_umowie=True))
    # Podwyższenie liczy się jak S24: 10 000 zł bez części zwolnionej i opłat to 50 zł.
    assert wynik.czynnosc.podatek == Decimal("50")
    wiersz = baza.wczytaj(conn, wynik.id)
    assert wiersz is not None
    assert wiersz.dane.przewidziane_w_umowie is True
    [czynnosc] = usluga.lista_czynnosci(kk).wiersze
    assert czynnosc.dane.przewidziane_w_umowie is True
    usluga.wycofaj_czynnosc(kk, WycofajCzynnosc(wynik.id, "pomyłka w pytaniu"))
    # Wiersz cofający powtarza dane cofanego, w tym odpowiedź o przewidziane podwyższenie.
    cofajacy = conn.execute("SELECT przewidziane_w_umowie FROM czynnosc_cywilnoprawna WHERE cofa_id = ?", (wynik.id,))
    assert cofajacy.fetchone() == (1,)


def test_przewidziane_w_umowie_nie_przechodzi_bo_forma_pisemna_za_malo(k: Kontekst) -> None:
    kk = _spolka_z_przepisami(k, SPOLKA_ZOO)
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_czynnosc(kk, _podwyzszenie_zoo(przewidziane_w_umowie=False))
    assert (blad.value.kod, blad.value.pole) == ("pcc.forma_pisemna_za_malo", "forma_umowy")


def test_przewidziane_w_umowie_bez_odpowiedzi_jest_odmowa(k: Kontekst) -> None:
    kk = _spolka_z_przepisami(k, SPOLKA_ZOO)
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_czynnosc(kk, _podwyzszenie_zoo())
    assert (blad.value.kod, blad.value.pole) == ("pcc.brak_przewidzenia_w_umowie", "przewidziane_w_umowie")


@pytest.mark.parametrize(
    ("forma", "rodzaj_zmiany"),
    [
        (FormaUmowy.S24, RodzajZmiany.PODWYZSZENIE_KAPITALU),
        (FormaUmowy.AKT_NOTARIALNY, RodzajZmiany.PODWYZSZENIE_KAPITALU),
        (FormaUmowy.PISEMNA, RodzajZmiany.WKLAD),
        (FormaUmowy.PISEMNA, RodzajZmiany.DOPLATA),
    ],
    ids=["s24", "akt", "pisemna_wklad", "pisemna_doplata"],
)
def test_przewidziane_w_umowie_poza_podwyzszeniem_pisemnym_jest_odmowa_pola(
    k: Kontekst, forma: FormaUmowy, rodzaj_zmiany: RodzajZmiany
) -> None:
    kk = _spolka_z_przepisami(k, SPOLKA_ZOO)
    # Przy wkładzie i dopłacie część zwolniona też nie dotyczy, więc bez niej odmowa wskazuje badane pole.
    dane = _podwyzszenie_zoo(forma, rodzaj_zmiany, przewidziane_w_umowie=True)
    if rodzaj_zmiany is not RodzajZmiany.PODWYZSZENIE_KAPITALU:
        dane = replace(dane, czesc_zwolniona=None)
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_czynnosc(kk, dane)
    assert (blad.value.kod, blad.value.pole) == ("pcc.pole_nie_dotyczy", "przewidziane_w_umowie")


def test_przewidziane_w_umowie_przy_zakupie_jest_odmowa_pola(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_czynnosc(
            k,
            ZapiszCzynnosc(
                Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ,
                date(2026, 11, 10),
                Decimal("3000.50"),
                przewidziane_w_umowie=True,
            ),
        )
    assert (blad.value.kod, blad.value.pole) == ("pcc.pole_nie_dotyczy", "przewidziane_w_umowie")


def test_oprocentowana_zapisuje_sie_przy_pozyczce_ujawnionej_od_podatnika_vat(k: Kontekst, conn: sqlite3.Connection) -> None:
    kk = replace(k, przepisy=wczytaj_przepisy())
    wynik = usluga.zapisz_czynnosc(
        kk,
        ZapiszCzynnosc(
            Rodzaj.POZYCZKA_UJAWNIONA,
            date(2026, 11, 10),
            Decimal("10000.00"),
            pozyczkodawca=Pozyczkodawca.PODATNIK_VAT,
            oprocentowana=True,
            dzien_umowy=date(2026, 10, 1),
        ),
    )
    wiersz = baza.wczytaj(conn, wynik.id)
    assert wiersz is not None
    assert wiersz.dane.oprocentowana is True


def test_zero_zl_z_terminem_daje_obowiazek_pcc3_bez_kwoty(k: Kontekst) -> None:
    # Pożyczka wspólnika 50 zł w spółce cywilnej daje 0,25 zł, czyli 0 zł po zaokrągleniu, ale deklarację trzeba złożyć w terminie.
    kk = _spolka_z_przepisami(k)
    wynik = usluga.zapisz_czynnosc(
        kk,
        ZapiszCzynnosc(
            Rodzaj.POZYCZKA_ZACIAGNIETA,
            date(2026, 11, 10),
            Decimal("50.00"),
            pozyczkodawca=Pozyczkodawca.WSPOLNIK,
            akt_notarialny=False,
        ),
    )
    assert wynik.czynnosc.podatek == Decimal("0")
    assert wynik.czynnosc.termin is not None
    zobowiazania = usluga.zobowiazania(kk, Okres.miesiac(2026, 11))
    assert len(zobowiazania) == 1
    assert zobowiazania[0].kwota is None
    assert zobowiazania[0].termin.dzien == date(2026, 11, 24)
    assert zobowiazania[0].nazwa == "PCC-3 bez zapłaty: pożyczka zaciągnięta z 10.11.2026 (płacą wspólnicy solidarnie)"


def test_pozyczka_wspolnika_w_akcie_nie_ma_terminu_ani_zobowiazania(k: Kontekst) -> None:
    # Od aktu podatek pobiera notariusz (art. 10 ust. 2), więc wspólnicy nie mają terminu ani pozycji na liście.
    kk = _spolka_z_przepisami(k)
    wynik = usluga.zapisz_czynnosc(
        kk,
        ZapiszCzynnosc(
            Rodzaj.POZYCZKA_ZACIAGNIETA,
            date(2026, 11, 10),
            Decimal("10000.00"),
            pozyczkodawca=Pozyczkodawca.WSPOLNIK,
            akt_notarialny=True,
        ),
    )
    assert wynik.czynnosc.podatek == Decimal("50")
    assert wynik.czynnosc.termin is None
    assert usluga.zobowiazania(kk, Okres.miesiac(2026, 11)) == ()


def test_pozyczka_wspolnika_bez_aktu_odmawia_i_niczego_nie_zapisuje(k: Kontekst) -> None:
    kk = _spolka_z_przepisami(k)
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_czynnosc(
            kk,
            ZapiszCzynnosc(
                Rodzaj.POZYCZKA_ZACIAGNIETA,
                date(2026, 11, 10),
                Decimal("10000.00"),
                pozyczkodawca=Pozyczkodawca.WSPOLNIK,
            ),
        )
    assert (blad.value.kod, blad.value.pole) == ("pcc.brak_aktu", "akt_notarialny")
    assert usluga.lista_czynnosci(kk).wiersze == ()


def test_operacje_pcc_sa_w_rejestrze() -> None:
    rejestr = Rejestr(moduly=(pcc_operacje,))
    assert rejestr.operacja("pcc.czynnosc_zapisz").klucz == "pcc.czynnosc_zapisz"
    assert rejestr.operacja("pcc.czynnosc_wycofaj").klucz == "pcc.czynnosc_wycofaj"
    assert rejestr.operacja("pcc.czynnosci").klucz == "pcc.czynnosci"


def test_lista_czynnosci_ma_kolumne_rodzaj_z_bazy(k: Kontekst) -> None:
    _zapis(k, date(2026, 11, 10), "3000.50")
    [czynnosc] = usluga.lista_czynnosci(k).wiersze
    assert czynnosc.rodzaj is Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ
    # Strona i CLI czytają wynik listy przez `wiersze` i `uwagi`, tak jak każdy WynikLista
    assert usluga.lista_czynnosci(k).uwagi == ()
    rejestr = Rejestr(moduly=(pcc_operacje,))
    kolumny = {kolumna.nazwa: kolumna for kolumna in rejestr.operacja("pcc.czynnosci").wynik.kolumny}
    assert kolumny["rodzaj"].naglowek == "Rodzaj"
    assert dict(kolumny["rodzaj"].nazwy)[czynnosc.rodzaj] == usluga.nazwa_rodzaju(czynnosc.rodzaj)


def test_zobowiazanie_umowy_spolki_cywilnej_ma_dopisek_wspolnicy_solidarnie(k: Kontekst) -> None:
    kk = _spolka_z_przepisami(k)
    usluga.zapisz_czynnosc(
        kk,
        ZapiszCzynnosc(
            Rodzaj.UMOWA_SPOLKI,
            date(2026, 11, 10),
            Decimal("20000.00"),
            forma_umowy=FormaUmowy.PISEMNA,
            oplaty=Decimal("0.00"),
        ),
    )
    zobowiazania = usluga.zobowiazania(kk, Okres.miesiac(2026, 11))
    assert [zobowiazanie.nazwa for zobowiazanie in zobowiazania] == [
        "PCC-3 i zapłata: umowa spółki z 10.11.2026 (płacą wspólnicy solidarnie)"
    ]


# Zdanie zapisu niesie kwotę podatku zawsze, także 0 zł; termin, jeśli jest, idzie tak samo jak kolumna listy.
def test_zdanie_zapisu_zakupu_podaje_kwote_i_termin(k: Kontekst) -> None:
    wynik = _zapis(k, date(2026, 11, 10), "4000.00")
    assert wynik.zdanie == "Zapisano czynność z 10.11.2026. Podatek: 80,00 zł. Termin zapłaty: 24.11.2026."


def test_zdanie_zapisu_z_zerem_podaje_kwote_bez_terminu(k: Kontekst) -> None:
    # Zakup w kwocie wolnej daje 0 zł i nie ma terminu, a zdanie i tak pokazuje kwotę.
    wynik = _zapis(k, date(2026, 11, 10), "2999.00")
    assert wynik.zdanie == "Zapisano czynność z 10.11.2026. Podatek: 0,00 zł."


def test_zdanie_zapisu_umowy_przy_notariuszu_podaje_kwote_i_platnika(k: Kontekst) -> None:
    kk = _spolka_z_przepisami(k)
    wynik = usluga.zapisz_czynnosc(
        kk,
        ZapiszCzynnosc(
            Rodzaj.UMOWA_SPOLKI,
            date(2026, 11, 10),
            Decimal("5000.00"),
            forma_umowy=FormaUmowy.AKT_NOTARIALNY,
            oplaty=Decimal("100.00"),
        ),
    )
    assert wynik.zdanie == "Zapisano czynność z 10.11.2026. Podatek: 25,00 zł. Podatek pobiera notariusz."


def test_zapisana_czynnosc_oddaje_ten_sam_slad_co_podglad(k: Kontekst) -> None:
    zapis = ZapiszCzynnosc(Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ, date(2026, 11, 10), Decimal("3000.50"))
    podglad = usluga.podglad_zapisz_czynnosc(k, zapis)
    usluga.zapisz_czynnosc(k, zapis)
    [czynnosc] = usluga.lista_czynnosci(k).wiersze
    assert czynnosc.obliczenie == podglad.obliczenie


def test_podglad_i_wynik_czynnosci_wracaja_z_kodeka_rowne(k: Kontekst) -> None:
    zapis = ZapiszCzynnosc(Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ, date(2026, 11, 10), Decimal("3000.50"))
    podglad = usluga.podglad_zapisz_czynnosc(k, zapis)
    wynik = usluga.zapisz_czynnosc(k, zapis)
    assert kodek.z_json(PodgladCzynnosci, kodek.do_json(podglad)) == podglad
    assert kodek.z_json(WynikCzynnosci, kodek.do_json(wynik)) == wynik


# Termin, który minął względem zegara programu, jest oznaczony, ale bez twierdzenia o zaległości.
def test_zdanie_i_lista_oznaczaja_termin_ktory_minal(k: Kontekst) -> None:
    po_terminie = replace(k, zegar=Zegar(datetime(2026, 12, 1, 12, 0, tzinfo=WARSZAWA)))
    wynik = _zapis(po_terminie, date(2026, 11, 10), "4000.00")
    assert wynik.zdanie == (
        "Zapisano czynność z 10.11.2026. Podatek: 80,00 zł. "
        "Termin zapłaty minął 24.11.2026; program nie wie, czy podatek zapłacono."
    )
    [czynnosc] = usluga.lista_czynnosci(po_terminie).wiersze
    assert czynnosc.termin_tekst == "24.11.2026, termin minął"


# Ostatni dzień na zapłatę jeszcze nie minął, więc nie ma oznaczenia.
def test_termin_w_dniu_zapłaty_nie_jest_oznaczony_jako_minely(k: Kontekst) -> None:
    w_dniu_terminu = replace(k, zegar=Zegar(datetime(2026, 11, 24, 12, 0, tzinfo=WARSZAWA)))
    wynik = _zapis(w_dniu_terminu, date(2026, 11, 10), "4000.00")
    assert wynik.zdanie == "Zapisano czynność z 10.11.2026. Podatek: 80,00 zł. Termin zapłaty: 24.11.2026."
    [czynnosc] = usluga.lista_czynnosci(w_dniu_terminu).wiersze
    assert czynnosc.termin_tekst == "24.11.2026"


# Bez odsetek kwota zależy od drugiego odczytania, więc zdanie podaje jego opis z obliczenia.
def test_zdanie_pozyczki_zaciagnietej_od_podatnika_vat_bez_odsetek_mowi_o_drugim_odczytaniu(k: Kontekst) -> None:
    kk = replace(k, przepisy=wczytaj_przepisy())
    wynik = usluga.zapisz_czynnosc(
        kk,
        ZapiszCzynnosc(
            Rodzaj.POZYCZKA_ZACIAGNIETA,
            date(2026, 11, 10),
            Decimal("10000.00"),
            pozyczkodawca=Pozyczkodawca.PODATNIK_VAT,
            oprocentowana=False,
            akt_notarialny=False,
        ),
    )
    assert wynik.zdanie == (
        "Zapisano czynność z 10.11.2026. Podatek: 50,00 zł. Termin zapłaty: 24.11.2026. "
        "Pożyczka bez odsetek od podatnika VAT liczy się z podatkiem, bo nie wiadomo, czy leży w VAT."
    )


def test_zdanie_pozyczki_ujawnionej_od_podatnika_vat_bez_odsetek_mowi_o_drugim_odczytaniu(k: Kontekst) -> None:
    kk = replace(k, przepisy=wczytaj_przepisy())
    wynik = usluga.zapisz_czynnosc(
        kk,
        ZapiszCzynnosc(
            Rodzaj.POZYCZKA_UJAWNIONA,
            date(2026, 11, 10),
            Decimal("10000.00"),
            pozyczkodawca=Pozyczkodawca.PODATNIK_VAT,
            oprocentowana=False,
            dzien_umowy=date(2026, 10, 1),
            podatek_zaplacony=False,
        ),
    )
    assert wynik.zdanie == (
        "Zapisano czynność z 10.11.2026. Podatek: 2 000,00 zł. "
        "Termin zapłaty minął 15.10.2026; program nie wie, czy podatek zapłacono. "
        "Pożyczka bez odsetek od podatnika VAT liczy się z podatkiem, bo nie wiadomo, czy leży w VAT."
    )


def test_zdanie_pozyczki_zaciagnietej_od_innej_osoby_nie_mowi_o_drugim_odczytaniu(k: Kontekst) -> None:
    kk = replace(k, przepisy=wczytaj_przepisy())
    wynik = usluga.zapisz_czynnosc(
        kk,
        ZapiszCzynnosc(
            Rodzaj.POZYCZKA_ZACIAGNIETA,
            date(2026, 11, 10),
            Decimal("10000.00"),
            pozyczkodawca=Pozyczkodawca.INNY,
            oprocentowana=False,
            akt_notarialny=False,
        ),
    )
    assert wynik.zdanie == "Zapisano czynność z 10.11.2026. Podatek: 50,00 zł. Termin zapłaty: 24.11.2026."


# Kwota wolna daje 0 zł, więc drugie odczytanie, które też jest w obliczeniu, nie wchodzi do zdania.
def test_zdanie_pozyczki_zaciagnietej_od_podatnika_vat_w_kwocie_wolnej_nie_mowi_o_drugim_odczytaniu(k: Kontekst) -> None:
    kk = replace(k, przepisy=wczytaj_przepisy())
    wynik = usluga.zapisz_czynnosc(
        kk,
        ZapiszCzynnosc(
            Rodzaj.POZYCZKA_ZACIAGNIETA,
            date(2026, 11, 10),
            Decimal("1000.00"),
            pozyczkodawca=Pozyczkodawca.PODATNIK_VAT,
            oprocentowana=False,
            akt_notarialny=False,
        ),
    )
    assert wynik.zdanie == "Zapisano czynność z 10.11.2026. Podatek: 0,00 zł."


# Zapłacony podatek daje 0 zł, a drugie odczytanie nie może tego przeczyć.
def test_zdanie_pozyczki_ujawnionej_od_podatnika_vat_z_zaplaconym_podatkiem_nie_mowi_o_drugim_odczytaniu(k: Kontekst) -> None:
    kk = replace(k, przepisy=wczytaj_przepisy())
    wynik = usluga.zapisz_czynnosc(
        kk,
        ZapiszCzynnosc(
            Rodzaj.POZYCZKA_UJAWNIONA,
            date(2026, 11, 10),
            Decimal("10000.00"),
            pozyczkodawca=Pozyczkodawca.PODATNIK_VAT,
            oprocentowana=False,
            dzien_umowy=date(2026, 10, 1),
            podatek_zaplacony=True,
        ),
    )
    assert wynik.zdanie == "Zapisano czynność z 10.11.2026. Podatek: 0,00 zł."


# Spółka z o.o. nie płaci podatku od pożyczki, a biorący płaci kwotę z obliczenia, więc zdanie ją podaje.
def test_zdanie_pozyczki_udzielonej_przez_spolke_zoo_podaje_podatek_bioracego(k: Kontekst) -> None:
    kk = _spolka_z_przepisami(k, SPOLKA_ZOO)
    wynik = usluga.zapisz_czynnosc(
        kk,
        ZapiszCzynnosc(Rodzaj.POZYCZKA_UDZIELONA, date(2026, 11, 10), Decimal("10000.00"), oprocentowana=False),
    )
    assert wynik.zdanie == (
        "Zapisano czynność z 10.11.2026. Podatek: 0,00 zł. Podatek w kwocie 50,00 zł płaci biorący pożyczkę."
    )


# W kwocie wolnej podatek biorącego wynosi 0 zł, więc zdanie zostaje bez zmian.
def test_zdanie_pozyczki_udzielonej_przez_spolke_zoo_w_kwocie_wolnej_nie_podaje_podatku_bioracego(k: Kontekst) -> None:
    kk = _spolka_z_przepisami(k, SPOLKA_ZOO)
    wynik = usluga.zapisz_czynnosc(
        kk,
        ZapiszCzynnosc(Rodzaj.POZYCZKA_UDZIELONA, date(2026, 11, 10), Decimal("1000.00"), oprocentowana=False),
    )
    assert wynik.zdanie == "Zapisano czynność z 10.11.2026. Podatek: 0,00 zł."
