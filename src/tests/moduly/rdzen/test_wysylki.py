"""Wysyłki i odczyty deklaracji: próba przed wysłaniem, wynik, złożenie i odczyty.

Wartości są z opisu kroku N10-1-39. Każdy punkt „Przyjęcie” ma swój test.
Odmowy bazy sprawdzają się na schemacie z migracjami programu.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import baza_zlozenia, usluga_deklaracje_odczyt, usluga_wysylki, usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_wysylki import PokazWysylki
from eliczydlo.moduly.rdzen.dane_zlozenia import (
    KanalZlozenia,
    PokazZlozenia,
    StatusZlozenia,
    WydanieDeklaracji,
    ZrodloZlozenia,
)
from eliczydlo.silnik.baza.obliczenie import KwotaZapisana
from eliczydlo.silnik.baza.plik import zapisz_plik
from eliczydlo.silnik.dziennik import wpisy_polecenia
from eliczydlo.silnik.dziennik import zapisz as zapisz_wpis_dziennika
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.silnik.zobowiazanie import Sprawa
from tests.atrapy.kontekst import ID_POLECENIA_TESTOWY, baza_testowa, kontekst_testowy

ROK_2026 = Okres(date(2026, 1, 1), date(2026, 12, 31))
MARZEC_2026 = Okres(date(2026, 3, 1), date(2026, 3, 31))
KWARTAL_1_2026 = Okres(date(2026, 1, 1), date(2026, 3, 31))
# Zegar testowy to 31.12.2026 23:30 w Warszawie, więc dzień rozpoczęcia wysyłki to 31.12.2026.
CHWILA = "2026-12-31T22:30:00.000Z"


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "wysylki.sqlite")
    katalog = tmp_path / "pliki"
    katalog.mkdir()
    yield replace(kontekst_testowy(conn), katalog_plikow=katalog)
    conn.close()


def _polecenie(k: Kontekst) -> tuple[Kontekst, str]:
    """Każda próba ma własny numer polecenia, bo baza nie przyjmuje dwóch wysyłek o tym samym numerze."""
    id_polecenia = uuid.uuid4().hex
    return replace(k, id_polecenia=id_polecenia), id_polecenia


def _plik(k: Kontekst) -> int:
    with transakcja(k.conn):
        zapisany = zapisz_plik(
            k.conn,
            Plik(nazwa="jpk.xml", typ_mime="application/xml", tresc=b"<jpk/>"),
            k.katalog_plikow,
            id_polecenia=ID_POLECENIA_TESTOWY,
            teraz=k.zegar.teraz(),
        )
        # Plik bez wpisu dziennika tego polecenia wycofuje blok, więc wpis idzie w tym samym bloku.
        zapisz_wpis_dziennika(
            replace(k, id_polecenia=ID_POLECENIA_TESTOWY), "rdzen.plik_testowy", "plik", zapisany.id, None, None
        )
    return zapisany.id


def _obliczenie(k: Kontekst, rodzaj: str, okres: Okres) -> int:
    kursor = k.conn.execute(
        'INSERT INTO obliczenie_zapisane (rodzaj, od, "do", osoba_id, wspolnik_id, pochodzenie, slad_json, utworzono) '
        "VALUES (?, ?, ?, NULL, NULL, 'przeniesione', NULL, ?)",
        (rodzaj, okres.od.isoformat(), okres.do.isoformat(), CHWILA),
    )
    k.conn.commit()
    assert kursor.lastrowid is not None
    return kursor.lastrowid


def _deklaracja(k: Kontekst, rodzaj: str = "CIT-8", okres: Okres = ROK_2026) -> int:
    return usluga_zlozenia.wydaj_deklaracje(
        k,
        WydanieDeklaracji(
            rodzaj=rodzaj,
            okres=okres,
            osoba_id=None,
            schemat=f"{rodzaj} testowy",
            nazwa_pliku=f"{rodzaj}.xml",
            tresc=b"<deklaracja/>",
            obliczenie=None,
            koryguje_id=None,
            powod_korekty=None,
            obliczenie_id=_obliczenie(k, rodzaj, okres),
        ),
    )


def _zacznij(
    k: Kontekst,
    *,
    kanal: str = "JPK",
    rodzaj: str = "JPK_V7M",
    odbiorcy: tuple[str, ...] = (),
    deklaracja_id: int | None = None,
) -> int:
    kp, _ = _polecenie(k)
    return usluga_wysylki.zacznij_wysylke(
        kp,
        kanal=kanal,
        srodowisko="prod",
        rodzaj=rodzaj,
        odbiorcy=odbiorcy,
        plik_id=_plik(k),
        deklaracja_id=deklaracja_id,
    )


@pytest.mark.parametrize(
    ("kanal", "rodzaj", "kanal_zlozenia"),
    [
        ("JPK", "JPK_V7M", KanalZlozenia.URZAD),
        ("EDEKLARACJE", "PIT-36", KanalZlozenia.URZAD),
        ("ZUS", "DRA", KanalZlozenia.ZUS),
    ],
)
def test_przyjeta_wysylka_z_deklaracja_daje_jedno_zlozenie_z_programu(
    k: Kontekst, kanal: str, rodzaj: str, kanal_zlozenia: KanalZlozenia
) -> None:
    deklaracja = _deklaracja(k, rodzaj, MARZEC_2026)
    kp, _ = _polecenie(k)
    wysylka = usluga_wysylki.zacznij_wysylke(
        kp, kanal=kanal, srodowisko="prod", rodzaj=rodzaj, odbiorcy=(), plik_id=_plik(k), deklaracja_id=deklaracja
    )
    usluga_wysylki.potwierdz_wyslanie(k, wysylka, "REF-0001")
    usluga_wysylki.zakoncz_wysylke(k, wysylka, "przyjete", "Przyjęto.")

    zlozenia = usluga_zlozenia.zlozenia(k, kanal_zlozenia, rodzaj, "2026-03")
    assert len(zlozenia) == 1
    assert zlozenia[0].zrodlo is ZrodloZlozenia.PROGRAM
    assert zlozenia[0].status is StatusZlozenia.PRZYJETE
    assert zlozenia[0].identyfikator == "REF-0001"
    assert zlozenia[0].deklaracja_id == deklaracja


@pytest.mark.parametrize(
    ("kanal", "rodzaj", "kanal_zlozenia"),
    [
        ("JPK", "JPK_V7M", KanalZlozenia.URZAD),
        ("EDEKLARACJE", "PIT-36", KanalZlozenia.URZAD),
        ("ZUS", "DRA", KanalZlozenia.ZUS),
    ],
)
def test_przyjecie_na_srodowisku_test_nie_daje_zlozenia(
    k: Kontekst, kanal: str, rodzaj: str, kanal_zlozenia: KanalZlozenia
) -> None:
    deklaracja = _deklaracja(k, rodzaj, MARZEC_2026)
    kp, _ = _polecenie(k)
    wysylka = usluga_wysylki.zacznij_wysylke(
        kp, kanal=kanal, srodowisko="test", rodzaj=rodzaj, odbiorcy=(), plik_id=_plik(k), deklaracja_id=deklaracja
    )
    usluga_wysylki.potwierdz_wyslanie(k, wysylka, "REF-TEST")
    usluga_wysylki.zakoncz_wysylke(k, wysylka, "przyjete", "Przyjęto.")

    assert usluga_zlozenia.zlozenia(k, kanal_zlozenia, rodzaj, None) == ()
    zapisana = baza_zlozenia.deklaracja(k.conn, deklaracja)
    assert zapisana is not None
    assert zapisana.zlozono is None


def test_zlozenie_ma_dzien_wyslania_a_nie_wyniku(k: Kontekst) -> None:
    # Wysłano 25.03 o 23:58, wynik dopięto 26.03: złożenie i dzień deklaracji mają dzień wysłania.
    deklaracja = _deklaracja(k, "JPK_V7M", MARZEC_2026)
    wyslanie = replace(k, zegar=Zegar(datetime(2026, 3, 25, 23, 58, tzinfo=WARSZAWA)))
    kp, _ = _polecenie(wyslanie)
    wysylka = usluga_wysylki.zacznij_wysylke(
        kp, kanal="JPK", srodowisko="prod", rodzaj="JPK_V7M", odbiorcy=(), plik_id=_plik(k), deklaracja_id=deklaracja
    )
    usluga_wysylki.potwierdz_wyslanie(wyslanie, wysylka, "REF-0002")
    wynik = replace(k, zegar=Zegar(datetime(2026, 3, 26, 10, 0, tzinfo=WARSZAWA)))
    usluga_wysylki.zakoncz_wysylke(wynik, wysylka, "przyjete", "Przyjęto.")

    zlozenia = usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, "JPK_V7M", "2026-03")
    assert [zlozenie.zlozono.astimezone(WARSZAWA).date() for zlozenie in zlozenia] == [date(2026, 3, 25)]
    zapisana = baza_zlozenia.deklaracja(k.conn, deklaracja)
    assert zapisana is not None
    assert zapisana.zlozono == date(2026, 3, 25)


@pytest.mark.parametrize("wynik", ["odrzucone", "niedoszla"])
def test_odrzucona_i_niedoszla_wysylka_nie_daje_zlozenia(k: Kontekst, wynik: str) -> None:
    deklaracja = _deklaracja(k, "JPK_V7M", MARZEC_2026)
    kp, id_polecenia = _polecenie(k)
    wysylka = usluga_wysylki.zacznij_wysylke(
        kp, kanal="JPK", srodowisko="test", rodzaj="JPK_V7M", odbiorcy=(), plik_id=_plik(k), deklaracja_id=deklaracja
    )
    usluga_wysylki.zakoncz_wysylke(k, wysylka, wynik, "Błąd z urzędu.")

    assert usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, "JPK_V7M", None) == ()
    zapisana = usluga_wysylki.wysylka_polecenia(k, id_polecenia)
    assert zapisana is not None
    assert zapisana.wynik == wynik


@pytest.mark.parametrize(("kanal", "odbiorcy"), [("KSEF", ()), ("EMAIL", ("a@firma.example",))])
def test_ksef_i_email_przyjete_nie_daja_zlozenia(k: Kontekst, kanal: str, odbiorcy: tuple[str, ...]) -> None:
    wysylka = _zacznij(k, kanal=kanal, rodzaj="DOKUMENT", odbiorcy=odbiorcy)
    usluga_wysylki.zakoncz_wysylke(k, wysylka, "przyjete", "Przyjęto.")
    assert usluga_zlozenia.lista_zlozen(k, PokazZlozenia(rok=2026)).wiersze == ()


def test_druga_otwarta_proba_tej_samej_deklaracji_odmawia_do_wyniku(k: Kontekst) -> None:
    deklaracja = _deklaracja(k, "JPK_V7M", MARZEC_2026)
    pierwsza = _zacznij(k, deklaracja_id=deklaracja)
    with pytest.raises(Odmowa) as blad:
        _zacznij(k, deklaracja_id=deklaracja)
    assert blad.value.kod == "rdzen.wysylka_otwarta"

    usluga_wysylki.zakoncz_wysylke(k, pierwsza, "odrzucone", "Błąd z urzędu.")
    druga = _zacznij(k, deklaracja_id=deklaracja)
    assert druga != pierwsza


def test_wycofana_transakcja_nie_zostawia_wiersza(k: Kontekst) -> None:
    deklaracja = _deklaracja(k, "JPK_V7M", MARZEC_2026)
    plik = _plik(k)
    kp, _ = _polecenie(k)
    with pytest.raises(RuntimeError, match="przerwane"):
        with transakcja(k.conn):
            usluga_wysylki.zacznij_wysylke(
                kp, kanal="JPK", srodowisko="test", rodzaj="JPK_V7M", odbiorcy=(), plik_id=plik, deklaracja_id=deklaracja
            )
            raise RuntimeError("przerwane")
    assert k.conn.execute("SELECT COUNT(*) FROM wysylka").fetchone() == (0,)


@pytest.mark.parametrize(
    ("rodzaj", "okres", "oczekiwany"),
    [
        ("CIT-8", ROK_2026, "2026"),
        ("CIT-8E", ROK_2026, "2026-12-31"),
        ("JPK_V7M", MARZEC_2026, "2026-03"),
        ("JPK_V7M", ROK_2026, "2026"),
        ("JPK_V7K", KWARTAL_1_2026, "2026-03"),
    ],
)
def test_okres_zlozenia_z_deklaracji(k: Kontekst, rodzaj: str, okres: Okres, oczekiwany: str) -> None:
    deklaracja = _deklaracja(k, rodzaj, okres)
    wysylka = _zacznij(k, rodzaj=rodzaj, deklaracja_id=deklaracja)
    usluga_wysylki.zakoncz_wysylke(k, wysylka, "przyjete", "Przyjęto.")

    zlozenia = usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, rodzaj, oczekiwany)
    assert len(zlozenia) == 1


def test_deklaracja_spoza_firmy_odmawia_bez_wiersza(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _zacznij(k, deklaracja_id=999)
    assert (blad.value.kod, blad.value.pole) == ("rdzen.deklaracji_nie_ma", "deklaracja_id")
    assert k.conn.execute("SELECT COUNT(*) FROM wysylka").fetchone() == (0,)


def test_adresy_tylko_przy_emailu(k: Kontekst) -> None:
    kp, _ = _polecenie(k)
    with pytest.raises(ValueError):
        usluga_wysylki.zacznij_wysylke(
            kp, kanal="JPK", srodowisko="test", rodzaj="JPK_V7M", odbiorcy=("a@firma.example",), plik_id=_plik(k)
        )

    kp_email, _ = _polecenie(k)
    wysylka = usluga_wysylki.zacznij_wysylke(
        kp_email,
        kanal="EMAIL",
        srodowisko="test",
        rodzaj="DOKUMENT",
        odbiorcy=("a@firma.example", "b@firma.example"),
        plik_id=_plik(k),
    )
    adresy = k.conn.execute("SELECT odbiorcy FROM wysylka WHERE id = ?", (wysylka,)).fetchone()
    assert adresy == ("a@firma.example,b@firma.example",)


def test_email_bez_adresow_zapisuje_null(k: Kontekst) -> None:
    wysylka = _zacznij(k, kanal="EMAIL", rodzaj="DOKUMENT", odbiorcy=())
    assert k.conn.execute("SELECT odbiorcy FROM wysylka WHERE id = ?", (wysylka,)).fetchone() == (None,)


def test_ostatni_odbiorcy_z_najnowszej_przyjetej_wysylki(k: Kontekst) -> None:
    pierwsza = _zacznij(k, kanal="EMAIL", rodzaj="DOKUMENT", odbiorcy=("stary@firma.example",))
    usluga_wysylki.zakoncz_wysylke(k, pierwsza, "przyjete", "Przyjęto.")
    druga = _zacznij(k, kanal="EMAIL", rodzaj="DOKUMENT", odbiorcy=("nowy@firma.example", "b@firma.example"))
    usluga_wysylki.zakoncz_wysylke(k, druga, "odrzucone", "Błąd z poczty.")
    assert usluga_wysylki.ostatni_odbiorcy(k, "DOKUMENT") == ("stary@firma.example",)

    trzecia = _zacznij(k, kanal="EMAIL", rodzaj="DOKUMENT", odbiorcy=("nowy@firma.example", "b@firma.example"))
    usluga_wysylki.zakoncz_wysylke(k, trzecia, "przyjete", "Przyjęto.")
    assert usluga_wysylki.ostatni_odbiorcy(k, "DOKUMENT") == ("nowy@firma.example", "b@firma.example")
    assert usluga_wysylki.ostatni_odbiorcy(k, "INNY_RODZAJ") == ()


def test_sprawy_pokazuja_wysylke_bez_wyniku_do_zakonczenia(k: Kontekst) -> None:
    wysylka = _zacznij(k, kanal="KSEF", rodzaj="doradca.podsumowanie")
    assert usluga_wysylki.sprawy_wysylek(k) == (
        Sprawa(
            klucz="rdzen.wysylka_bez_wyniku",
            nazwa="Wysyłka bez wyniku: doradca.podsumowanie",
            opis="Rozpoczęta 31.12.2026. Sprawdź, czy dotarła.",
            operacja="rdzen.wysylki",
            encja_id=str(wysylka),
            pilne=True,
        ),
    )

    usluga_wysylki.zakoncz_wysylke(k, wysylka, "przyjete", "Przyjęto.")
    assert usluga_wysylki.sprawy_wysylek(k) == ()


def test_lista_wysylek_filtruje_tylko_bez_wyniku(k: Kontekst) -> None:
    otwarta = _zacznij(k, kanal="KSEF", rodzaj="faktura")
    zamknieta = _zacznij(k, kanal="KSEF", rodzaj="faktura")
    usluga_wysylki.zakoncz_wysylke(k, zamknieta, "przyjete", "Przyjęto.")

    bez_wyniku = usluga_wysylki.lista_wysylek(k, PokazWysylki(tylko_otwarte=True))
    assert [w.id for w in bez_wyniku.wiersze] == [otwarta]
    assert bez_wyniku.uwagi == ()

    wszystkie = usluga_wysylki.lista_wysylek(k, PokazWysylki(tylko_otwarte=False))
    assert [w.id for w in wszystkie.wiersze] == [otwarta, zamknieta]

    usluga_wysylki.zakoncz_wysylke(k, otwarta, "odrzucone", "Błąd.")
    pusta = usluga_wysylki.lista_wysylek(k, PokazWysylki(tylko_otwarte=True))
    assert pusta.wiersze == ()
    assert pusta.uwagi == ("Nie ma wysyłek bez wyniku.",)


def test_wysylka_po_numerze_polecenia(k: Kontekst) -> None:
    kp, id_polecenia = _polecenie(k)
    wysylka = usluga_wysylki.zacznij_wysylke(
        kp, kanal="KSEF", srodowisko="test", rodzaj="faktura", odbiorcy=(), plik_id=_plik(k)
    )
    zapisana = usluga_wysylki.wysylka_polecenia(k, id_polecenia)
    assert zapisana is not None
    assert (zapisana.id, zapisana.kanal, zapisana.wynik) == (wysylka, "KSEF", None)
    assert usluga_wysylki.wysylka_polecenia(k, uuid.uuid4().hex) is None


def test_zacznij_wysylke_zapisuje_dziennik_pod_numerem_polecenia(k: Kontekst) -> None:
    kp, id_polecenia = _polecenie(k)
    usluga_wysylki.zacznij_wysylke(kp, kanal="KSEF", srodowisko="test", rodzaj="faktura", odbiorcy=(), plik_id=_plik(k))
    assert [wpis.operacja for wpis in wpisy_polecenia(k.conn, id_polecenia)] == ["rdzen.zacznij_wysylke"]


def test_nieznany_wynik_wysylki_to_blad_programu(k: Kontekst) -> None:
    wysylka = _zacznij(k, kanal="KSEF", rodzaj="faktura")
    with pytest.raises(ValueError):
        usluga_wysylki.zakoncz_wysylke(k, wysylka, "wisi", "Nie wiadomo.")


def test_uzasadnienie_puste_odmawia(k: Kontekst) -> None:
    deklaracja = _deklaracja(k, "JPK_V7M", MARZEC_2026)
    with pytest.raises(Odmowa) as blad:
        usluga_wysylki.zapisz_uzasadnienie(k, deklaracja, None, "   ")
    assert (blad.value.kod, blad.value.pole) == ("rdzen.uzasadnienie_puste", "uzasadnienie")
    assert k.conn.execute("SELECT COUNT(*) FROM deklaracja_uzasadnienie").fetchone() == (0,)


def test_uzasadnienie_zapisuje_okres_i_nadplate_w_groszach(k: Kontekst) -> None:
    deklaracja = _deklaracja(k, "JPK_V7M", MARZEC_2026)
    uzasadnienie = usluga_wysylki.zapisz_uzasadnienie(k, deklaracja, Decimal("12.34"), "Zmiana podstawy.")
    wiersz = k.conn.execute(
        "SELECT rodzaj, okres, deklaracja_id, nadplata_gr, uzasadnienie FROM deklaracja_uzasadnienie WHERE id = ?",
        (uzasadnienie,),
    ).fetchone()
    assert wiersz == ("JPK_V7M", "2026-03", deklaracja, 1234, "Zmiana podstawy.")


def test_kwoty_deklaracji_z_obliczenia(k: Kontekst) -> None:
    deklaracja = _deklaracja(k)
    obliczenie = k.conn.execute("SELECT obliczenie_id FROM deklaracja WHERE id = ?", (deklaracja,)).fetchone()[0]
    assert usluga_deklaracje_odczyt.kwoty_deklaracji(k, deklaracja) == ()

    k.conn.execute(
        "INSERT INTO obliczenie_kwota (obliczenie_id, klucz, nazwa, kwota_gr, utworzono) "
        "VALUES (?, 'podatek', 'Podatek należny', 12345, ?)",
        (obliczenie, CHWILA),
    )
    k.conn.commit()
    assert usluga_deklaracje_odczyt.kwoty_deklaracji(k, deklaracja) == (
        KwotaZapisana(klucz="podatek", nazwa="Podatek należny", kwota=Decimal("123.45")),
    )


def test_kwoty_brak_deklaracji_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_deklaracje_odczyt.kwoty_deklaracji(k, 999)
    assert blad.value.kod == "rdzen.deklaracji_nie_ma"


def test_tresc_pliku_zwraca_bajty_i_none_dla_braku(k: Kontekst) -> None:
    plik = _plik(k)
    assert usluga_deklaracje_odczyt.tresc_pliku(k, plik) == b"<jpk/>"
    assert usluga_deklaracje_odczyt.tresc_pliku(k, 999) is None


def test_zmieniony_plik_na_dysku_odmawia(k: Kontekst) -> None:
    plik = _plik(k)
    klucz = k.conn.execute("SELECT klucz FROM plik WHERE id = ?", (plik,)).fetchone()[0]
    (k.katalog_plikow / klucz).write_bytes(b"<zmieniony/>")
    with pytest.raises(Odmowa) as blad:
        usluga_deklaracje_odczyt.tresc_pliku(k, plik)
    assert blad.value.kod == "rdzen.plik_uszkodzony"


def test_brak_pliku_na_dysku_daje_none(k: Kontekst) -> None:
    plik = _plik(k)
    klucz = k.conn.execute("SELECT klucz FROM plik WHERE id = ?", (plik,)).fetchone()[0]
    (k.katalog_plikow / klucz).unlink()
    assert usluga_deklaracje_odczyt.tresc_pliku(k, plik) is None
