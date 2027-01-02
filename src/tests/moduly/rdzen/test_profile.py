"""Zmiana profilu VAT, podatku i księgi: odmowy, zapis okien, skutek wsteczny i podgląd."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import baza, usluga_profile
from eliczydlo.moduly.rdzen.dane_firma import Czestotliwosc, StatusRejestracji, TrybZaliczekPit
from eliczydlo.moduly.rdzen.dane_profile import SkutekWstecz, ZlozonyMiesiac, ZmienPodatek, ZmienVat
from eliczydlo.silnik.baza.firma import wczytaj_firme
from eliczydlo.silnik.baza.okno import na_dzien, zmien_od
from eliczydlo.silnik.firma import Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

NIP = "1234567890"
POCZATEK = date(2026, 1, 1)
# 10.06.2026 w Warszawie: zegar stały dla wszystkich testów.
TERAZ = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)
DZIS = date(2026, 6, 10)


def _kontekst(
    tmp_path: Path,
    *,
    forma: Forma = Forma.JDG,
    ksiega: Ksiega = Ksiega.KPIR,
    opodatkowanie: Opodatkowanie = Opodatkowanie.SKALA,
) -> Kontekst:
    """Firma od 1.01.2026 z czynnym VAT miesięcznym, bez metody kasowej."""
    conn = baza_testowa(tmp_path / "profil.sqlite")
    k = replace(kontekst_testowy(conn), zegar=Zegar(TERAZ))
    teraz = k.zegar.teraz()
    with transakcja(conn):
        baza.wstaw_podmiot(conn, NIP, POCZATEK, teraz)
        zmien_od(conn, "ustawienie", POCZATEK, {"wartosc": "Firma testowa"}, {"klucz": "firma.nazwa"}, teraz=teraz)
        zmien_od(
            conn,
            "forma_prawna",
            POCZATEK,
            {"forma": forma.name, "ksiega": ksiega.name},
            teraz=teraz,
        )
        if forma is Forma.JDG:
            zmien_od(
                conn,
                "profil_pit",
                POCZATEK,
                {"forma": opodatkowanie.name, "zaliczki": "miesieczne"},
                teraz=teraz,
            )
        zmien_od(
            conn,
            "profil_vat",
            POCZATEK,
            {"status": "czynny", "czestotliwosc_jpk": "miesieczna", "metoda_kasowa": 0, "podstawa": "start"},
            teraz=teraz,
        )
    return k


def _wysylka(
    k: Kontekst,
    *,
    rodzaj: str,
    od: date,
    do: date,
    kanal: str,
    wynik: str,
    numer: int,
) -> None:
    """Deklaracja z wysyłką o numerze referencyjnym i wyniku `przyjete` albo `odrzucone`."""
    conn = k.conn
    with transakcja(conn):
        kursor = conn.execute(
            'INSERT INTO deklaracja (rodzaj, od, "do", numer_korekty, utworzono) VALUES (?, ?, ?, 0, ?)',
            (rodzaj, od.isoformat(), do.isoformat(), TERAZ.isoformat()),
        )
        deklaracja_id = kursor.lastrowid
        conn.execute(
            "INSERT INTO wysylka (id_polecenia, kanal, srodowisko, deklaracja_id, rozpoczeto, wyslano, "
            "numer_referencyjny, zakonczono, wynik, utworzono) VALUES (?, ?, 'probne', ?, ?, ?, ?, ?, ?, ?)",
            (
                f"{numer:032x}",
                kanal,
                deklaracja_id,
                TERAZ.isoformat(),
                TERAZ.isoformat(),
                f"REF{numer}",
                TERAZ.isoformat(),
                wynik,
                TERAZ.isoformat(),
            ),
        )


KWIECIEN = Okres(date(2026, 4, 1), date(2026, 4, 30))


def test_pf01_zmiana_vat_od_1_07_2026_daje_dwa_okresy_cech(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    usluga_profile.zmien_profil_vat(
        k,
        ZmienVat(od=date(2026, 7, 1), status=StatusRejestracji.ZWOLNIONY, czestotliwosc=None, metoda_kasowa=None, podstawa="zwolnienie"),
    )
    firma = wczytaj_firme(k.conn)
    assert len(firma.okresy) == 2
    assert firma.okresy[1].okno.od == date(2026, 7, 1)


def test_pf02_jdg_na_ryczalcie_z_ksiega_kpir_to_uklad_nieobslugiwany(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    with pytest.raises(Odmowa) as blad:
        usluga_profile.zmien_podatek(
            k,
            ZmienPodatek(od=date(2026, 7, 1), forma=Opodatkowanie.RYCZALT, ksiega=Ksiega.KPIR, zaliczki=None),
        )
    assert blad.value.kod == "rdzen.uklad_nieobslugiwany"


def test_pf03_czynny_vat_bez_okresu_odmawia_czestotliwosci(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    with pytest.raises(Odmowa) as blad:
        usluga_profile.zmien_profil_vat(
            k,
            ZmienVat(od=date(2026, 7, 1), status=StatusRejestracji.CZYNNY, czestotliwosc=None, metoda_kasowa=False, podstawa="test"),
        )
    assert blad.value.kod == "rdzen.vat_brak_czestotliwosci"


def test_pf03_czynny_vat_bez_odpowiedzi_o_metodzie_odmawia_metody(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    with pytest.raises(Odmowa) as blad:
        usluga_profile.zmien_profil_vat(
            k,
            ZmienVat(
                od=date(2026, 7, 1),
                status=StatusRejestracji.CZYNNY,
                czestotliwosc=Czestotliwosc.MIESIECZNA,
                metoda_kasowa=None,
                podstawa="test",
            ),
        )
    assert blad.value.kod == "rdzen.vat_brak_metody"


def test_pf04_status_niezarejestrowany_zapisuje_sie_i_liczy_jako_zwolniony(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    usluga_profile.zmien_profil_vat(
        k,
        ZmienVat(
            od=date(2026, 7, 1),
            status=StatusRejestracji.NIEZAREJESTROWANY,
            czestotliwosc=None,
            metoda_kasowa=None,
            podstawa="niezarejestrowany",
        ),
    )
    wiersz = na_dzien(k.conn, "profil_vat", date(2026, 7, 1))
    assert wiersz is not None
    assert wiersz["status"] == "niezarejestrowany"
    assert wczytaj_firme(k.conn).na_dzien(date(2026, 7, 1)).vat is StatusVat.ZWOLNIONY


def test_pf05_jdg_z_kpir_na_ryczalt_i_ewidencje_zmienia_oba_okna(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    usluga_profile.zmien_podatek(
        k,
        ZmienPodatek(od=date(2026, 7, 1), forma=Opodatkowanie.RYCZALT, ksiega=Ksiega.EWIDENCJA_RYCZALTU, zaliczki=None),
    )
    pit = na_dzien(k.conn, "profil_pit", date(2026, 7, 1))
    formy = na_dzien(k.conn, "forma_prawna", date(2026, 7, 1))
    assert pit is not None and pit["forma"] == "RYCZALT"
    assert formy is not None and formy["ksiega"] == "EWIDENCJA_RYCZALTU"


def test_pf06_przyjety_jpk_za_kwiecien_pokazuje_skutek_od_1_04_2026(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    _wysylka(k, rodzaj="JPK_V7M", od=KWIECIEN.od, do=KWIECIEN.do, kanal="JPK", wynik="przyjete", numer=1)
    wynik = usluga_profile.zmien_profil_vat(
        k,
        ZmienVat(od=date(2026, 4, 1), status=StatusRejestracji.CZYNNY, czestotliwosc=Czestotliwosc.MIESIECZNA, metoda_kasowa=True, podstawa="kasowa"),
    )
    assert wynik.skutek == SkutekWstecz(
        zdanie="Miesiące bez złożonego pliku przeliczą się od 1.04.2026.",
        zlozone=(ZlozonyMiesiac(okres=KWIECIEN, rodzaj="JPK_V7M"),),
    )


def test_pf07_wysylka_odrzucona_daje_pusta_liste(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    _wysylka(k, rodzaj="JPK_V7M", od=KWIECIEN.od, do=KWIECIEN.do, kanal="JPK", wynik="odrzucone", numer=1)
    wynik = usluga_profile.zmien_profil_vat(
        k,
        ZmienVat(od=date(2026, 4, 1), status=StatusRejestracji.CZYNNY, czestotliwosc=Czestotliwosc.MIESIECZNA, metoda_kasowa=True, podstawa="kasowa"),
    )
    assert wynik.skutek is not None
    assert wynik.skutek.zlozone == ()


def test_pf08_zmiana_podatku_pokazuje_tylko_rozliczenia_poza_vat(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    _wysylka(k, rodzaj="JPK_V7M", od=KWIECIEN.od, do=KWIECIEN.do, kanal="JPK", wynik="przyjete", numer=1)
    _wysylka(k, rodzaj="DRA", od=KWIECIEN.od, do=KWIECIEN.do, kanal="ZUS", wynik="przyjete", numer=2)
    wynik = usluga_profile.zmien_podatek(
        k,
        ZmienPodatek(od=date(2026, 4, 1), forma=Opodatkowanie.LINIOWY, ksiega=Ksiega.KPIR, zaliczki=TrybZaliczekPit.MIESIECZNE),
    )
    assert wynik.skutek is not None
    assert wynik.skutek.zlozone == (ZlozonyMiesiac(okres=KWIECIEN, rodzaj="DRA"),)


def test_pf09_zmiana_od_dzisiaj_i_od_jutra_nie_ma_skutku(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    dzisiaj = usluga_profile.podglad_zmien_profil_vat(
        k,
        ZmienVat(od=DZIS, status=StatusRejestracji.CZYNNY, czestotliwosc=Czestotliwosc.MIESIECZNA, metoda_kasowa=True, podstawa="dzis"),
    )
    jutro = usluga_profile.podglad_zmien_profil_vat(
        k,
        ZmienVat(od=date(2026, 6, 11), status=StatusRejestracji.CZYNNY, czestotliwosc=Czestotliwosc.MIESIECZNA, metoda_kasowa=True, podstawa="jutro"),
    )
    assert dzisiaj.skutek is None
    assert jutro.skutek is None


def test_pf10_te_same_wartosci_odmawiaja_bez_zmian(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    with pytest.raises(Odmowa) as blad:
        usluga_profile.zmien_profil_vat(
            k,
            ZmienVat(
                od=POCZATEK,
                status=StatusRejestracji.CZYNNY,
                czestotliwosc=Czestotliwosc.MIESIECZNA,
                metoda_kasowa=False,
                podstawa="start",
            ),
        )
    assert blad.value.kod == "rdzen.profil_bez_zmian"


def test_pf11_zmiana_vat_w_zamknietym_miesiacu(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    with transakcja(k.conn):
        k.conn.execute(
            "INSERT INTO zamkniecie (ksiega, od, \"do\", utworzono) VALUES ('vat', '2026-03-01', '2026-05-31', ?)",
            (TERAZ.isoformat(),),
        )
    with pytest.raises(Odmowa) as blad:
        usluga_profile.zmien_profil_vat(
            k,
            ZmienVat(
                od=date(2026, 4, 1),
                status=StatusRejestracji.CZYNNY,
                czestotliwosc=Czestotliwosc.MIESIECZNA,
                metoda_kasowa=True,
                podstawa="zamkniety",
            ),
        )
    assert blad.value.kod == "baza.okno_w_zamknietym_okresie"


def test_pf13_zmiana_ksiegi_bez_pola_zaliczek_nie_kasuje_trybu_z_okna(tmp_path: Path) -> None:
    # Pole „Zaliczki” puste przy tej samej formie nie może zapisać pustego trybu: w oknie zostaje miesięczny.
    k = _kontekst(tmp_path)
    usluga_profile.zmien_podatek(
        k,
        ZmienPodatek(od=date(2026, 7, 1), forma=Opodatkowanie.SKALA, ksiega=Ksiega.KSIEGI_RACHUNKOWE, zaliczki=None),
    )
    pit = na_dzien(k.conn, "profil_pit", date(2026, 7, 1))
    formy = na_dzien(k.conn, "forma_prawna", date(2026, 7, 1))
    assert pit["zaliczki"] == "miesieczne"
    assert formy["ksiega"] == "KSIEGI_RACHUNKOWE"


def test_pf14_ta_sama_forma_i_ksiega_bez_zaliczek_to_brak_zmian(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    with pytest.raises(Odmowa) as blad:
        usluga_profile.zmien_podatek(
            k,
            ZmienPodatek(od=date(2026, 7, 1), forma=Opodatkowanie.SKALA, ksiega=Ksiega.KPIR, zaliczki=None),
        )
    assert blad.value.kod == "rdzen.profil_bez_zmian"


def test_pf15_zmiana_formy_bez_zaliczek_pokazuje_tryb_w_podgladzie(tmp_path: Path) -> None:
    # Przy nowej formie pusty tryb zostaje pusty, a podgląd pokazuje, co było i co będzie.
    k = _kontekst(tmp_path)
    podglad = usluga_profile.podglad_zmien_podatek(
        k,
        ZmienPodatek(od=date(2026, 7, 1), forma=Opodatkowanie.LINIOWY, ksiega=Ksiega.KPIR, zaliczki=None),
    )
    assert podglad.bylo == "skala podatkowa, księga: KPiR, zaliczki miesięczne"
    assert podglad.bedzie == "podatek liniowy, księga: KPiR, bez zaliczek"


def test_pf12_spolka_cywilna_z_kpir_na_ksiegi_daje_nowe_okno_forma_prawna(tmp_path: Path) -> None:
    k = _kontekst(tmp_path, forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR)
    wynik = usluga_profile.zmien_podatek(
        k,
        ZmienPodatek(od=date(2026, 4, 1), forma=None, ksiega=Ksiega.KSIEGI_RACHUNKOWE, zaliczki=None),
    )
    nowe = na_dzien(k.conn, "forma_prawna", date(2026, 4, 1))
    stare = na_dzien(k.conn, "forma_prawna", date(2026, 3, 31))
    assert nowe is not None and nowe["ksiega"] == "KSIEGI_RACHUNKOWE"
    assert stare is not None and stare["ksiega"] == "KPIR"
    assert wynik.id == nowe["id"]
    assert wynik.skutek is not None
    assert wynik.skutek.zlozone == ()
