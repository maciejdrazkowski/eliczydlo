"""Ekran „Podatek CIT” na stronie.

Ekran tylko do odczytu: dowodem jest zgodność z adapterem (`polecenia.pobierz_*_cit`,
`policz_zaliczke_cit`, `pobierz_ewidencje_roczna_cit`) i brak jakiegokolwiek
zapisu przy GET (liczba wpisów w dzienniku bez zmian). JDG nie ma tego ekranu
(404). Brak kartoteki podatkowej to komunikat i odmowa liczenia (reguła 5),
nie stawka domyślna.

MUTACJA-DOWOD: w `web/trasy/cit.py::_widok` zamiana `z.do_zaplaty`
na `z.podatek_narastajaco` → czerwony `test_zaliczka_i_zestawienie_roczne_to_wynik_adaptera`;
usunięty warunek `profil is None and ` → czerwony
`test_bez_kartoteki_nie_liczy_tylko_komunikat`. Po cofnięciu zielono.
"""

from __future__ import annotations

import html
import json
from datetime import date

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import potwierdz_stawke_cit_testowo
from tests.web.dane_ekranow import ROK, liczba
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import zaloguj
from tests.web.pomocnicze_ekranow import TOKEN

SPOLKA = pytest.mark.parametrize("forma_prawna", ["sp_zoo"])


def _kontekst(ustawienia):
    return sesja_bazy.nowy_kontekst(ustawienia.cfg.firma_nip, zrodlo="test", powod="test")


def _okres_i_kartoteka(ustawienia, conn) -> int:
    kontekst = _kontekst(ustawienia)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=date(ROK, 1, 1))
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa=str(ROK), data_od=date(ROK, 1, 1), data_do=date(ROK, 12, 31)
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(ROK, 1, 1))
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst,
        obowiazuje_od=date(ROK, 1, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="uchwała wspólników 2026-01-02",
    )
    potwierdz_stawke_cit_testowo(conn, okres_id)
    return okres_id


def test_jdg_nie_ma_ekranu_cit(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zaloguj(klient, zegar)
    assert klient.get("/cit").status_code == 404


@SPOLKA
def test_bez_kartoteki_nie_liczy_tylko_komunikat(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    zaloguj(klient, zegar)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen")
    odp = klient.get("/cit")
    assert odp.status_code == 200
    assert polecenia.pobierz_profil_cit(ustawienia.cfg, baza_ksiegowa, kontekst=_kontekst(ustawienia)) is None
    assert "nie ma jeszcze zapisanej kartoteki podatkowej" in odp.text
    assert klient.get("/cit?miesiac=2026-09").status_code == 409
    assert klient.get("/cit?okres_id=1").status_code == 409
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen") == przed


@SPOLKA
def test_kartoteka_historia_i_roznice_to_wynik_adaptera(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    zaloguj(klient, zegar)
    kontekst = _kontekst(ustawienia)
    profil = polecenia.pobierz_profil_cit(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst)
    assert profil is not None
    odp = klient.get("/cit")
    assert odp.status_code == 200
    for napis in (profil.status_podatnika, profil.czestotliwosc_zaliczek, profil.podstawa, profil.obowiazuje_od):
        assert html.escape(napis) in odp.text
    historia = polecenia.pobierz_historie_cit(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst)
    assert len(historia) == 1
    assert "Ewidencja różnic tego okresu jest pusta" in odp.text


@SPOLKA
def test_zaliczka_i_zestawienie_roczne_to_wynik_adaptera(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    zaloguj(klient, zegar)
    kontekst = _kontekst(ustawienia)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen")
    z = polecenia.policz_zaliczke_cit(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst, miesiac="2026-09")
    odp = klient.get("/cit?miesiac=2026-09")
    assert odp.status_code == 200
    for napis in (z.stawka, z.dochod, z.podatek_narastajaco, z.do_zaplaty, z.wersja_regul):
        assert html.escape(napis) in odp.text
    e = polecenia.pobierz_ewidencje_roczna_cit(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst, okres_id=okres_id)
    odp = klient.get(f"/cit?okres_id={okres_id}")
    assert odp.status_code == 200
    for napis in (e.okres_nazwa, e.stawka, e.podatek_nalezny, e.do_zaplaty, e.nadplata):
        assert html.escape(napis) in odp.text
    for w in e.wiersze:
        assert html.escape(w.tytul) in odp.text
    # Ekran tylko do odczytu: dziennik rośnie wyłącznie o odczyty wykonane przez sam test (adapter nie dopisuje).
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen") == przed


@SPOLKA
@pytest.mark.parametrize("zle", ["2026-13", "wrzesien", "2026", "1999-05"])
def test_zly_miesiac_to_400(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, zle):
    zaloguj(klient, zegar)
    assert klient.get(f"/cit?miesiac={zle}").status_code == 400


@SPOLKA
def test_zly_okres_id_to_400_a_nieistniejacy_to_409(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    zaloguj(klient, zegar)
    assert klient.get("/cit?okres_id=abc").status_code == 400
    assert klient.get("/cit?okres_id=999").status_code == 409
    assert klient.get("/cit?miesiac=2031-01").status_code == 409  # miesiąc spoza okresów: odmowa usługi, nie wartość domyślna


@SPOLKA
def test_odmowa_uslugi_to_zdanie_bez_nazwy_wyjatku(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    zaloguj(klient, zegar)

    class MiesiacPozaOkresemError(RuntimeError):
        pass

    def odmow(*args, **kwargs):
        raise MiesiacPozaOkresemError("Miesiąc 2031-01 leży poza okresami obrotowymi")

    monkeypatch.setattr(polecenia, "policz_zaliczke_cit", odmow)
    odp = klient.get("/cit?miesiac=2026-09")

    assert odp.status_code == 409
    tekst = html.unescape(odp.text)
    assert "Miesiąc 2031-01 leży poza okresami obrotowymi." in tekst
    assert "MiesiacPozaOkresemError" not in tekst and "Error:" not in tekst


@SPOLKA
@pokrywa_mutacje("dodaj_nkup_reczny")
@pytest.mark.parametrize(
    ("dra", "komunikat"),
    [
        ("", "Nkup wymaga okresu DRA"),
        ("2026-12", "Brak zatwierdzonej listy z wypłatą w 2026-12"),
    ],
)
def test_nkup_reczny_na_stronie_odmawia_bez_wiersza(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, dra, komunikat
):
    """POST formularza nkup odmawia bez DRA i przy DRA bez zatwierdzonej listy płatnika.
    Skutek: komunikat na stronie, zero wierszy nkup w ewidencji i zero wierszy wiązania."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/cit/roznica/nkup",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "okres_id": str(okres_id),
            "data_ujecia": "2026-11-30",
            "kwota": "1769,70",
            "opis": "nkup ręczny",
            "podstawa_prawna": "art. 15 ust. 4h ustawy o CIT",
            "dra": dra,
        },
    )
    assert odp.status_code == 200
    assert komunikat in html.unescape(odp.text)
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM roznica_podatkowa WHERE rodzaj = 'nkup'") == 0
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM nkup_dra") == 0


@SPOLKA
@pokrywa_mutacje("potwierdz_stawke_cit")
def test_potwierdzenie_stawki_na_stronie_zleca_zadanie_do_kolejki(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """POST formularza warunków stawki 9% zleca zadanie `cit_stawka_potwierdz` do kolejki
    workera: strona nie ma sieci, a kurs NBP bierze worker. Skutek: jeden wiersz kolejki
    z trzema odpowiedziami i okresem; kurs i dziennik dopiero po wykonaniu przez workera."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/cit/stawka/potwierdz",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "okres_id": str(okres_id),
            "wylaczenie_1a": "nie",
            "wylaczenie_1c": "tak",
            "zyski_kapitalowe": "nie",
        },
    )
    assert odp.status_code == 200
    zadania = baza_ksiegowa.execute("SELECT rodzaj, stan, parametry FROM kolejka_zadan").fetchall()
    assert [(r, s) for r, s, _ in zadania] == [("cit_stawka_potwierdz", "oczekuje")]
    assert json.loads(zadania[0][2]) == {
        "okres_id": okres_id,
        "ust_1a": False,
        "ust_1c": True,
        "zyski_kapitalowe": False,
    }


@SPOLKA
def test_potwierdzenie_stawki_bez_jednej_odpowiedzi_to_400_i_nic_nie_zapisuje(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Brak odpowiedzi na któreś z trzech pytań to błąd żądania: program nie zgaduje wyłączeń."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    przed = liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'potwierdzenie_stawki_cit'",
    )
    odp = klient.post(
        "/cit/stawka/potwierdz",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "okres_id": str(okres_id),
            "wylaczenie_1a": "nie",
            "wylaczenie_1c": "",
            "zyski_kapitalowe": "nie",
        },
    )
    assert odp.status_code == 400
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'potwierdzenie_stawki_cit'",
    ) == przed


@SPOLKA
@pokrywa_mutacje("ustaw_dzialalnosc_art38ae_cit")
def test_odpowiedz_art38ae_na_stronie_zapisuje_w_kartotece_i_dzienniku(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """POST odpowiedzi o działalności z art. 38ae zapisuje ją w kartotece CIT i w dzienniku."""
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    profil_id = baza_ksiegowa.execute("SELECT id FROM profil_cit").fetchone()[0]
    odp = klient.post(
        "/cit/art38ae/odpowiedz",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "profil_id": str(profil_id),
            "odpowiedz": "tak",
        },
    )
    assert odp.status_code == 200
    assert baza_ksiegowa.execute(
        "SELECT dzialalnosc_38ae FROM profil_cit WHERE id = ?", (profil_id,)
    ).fetchone()[0] == "tak"
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'odpowiedz_art38ae'",
    ) == 1


@SPOLKA
def test_odpowiedz_art38ae_spoza_zbioru_to_400_i_nic_nie_zapisuje(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    profil_id = baza_ksiegowa.execute("SELECT id FROM profil_cit").fetchone()[0]
    odp = klient.post(
        "/cit/art38ae/odpowiedz",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "profil_id": str(profil_id),
            "odpowiedz": "może",
        },
    )
    assert odp.status_code == 400
    assert baza_ksiegowa.execute(
        "SELECT dzialalnosc_38ae FROM profil_cit WHERE id = ?", (profil_id,)
    ).fetchone()[0] is None


@SPOLKA
@pokrywa_mutacje("zapisz_kurs_roku_art38ae_cit")
def test_kurs_art38ae_na_stronie_zleca_zadanie_do_kolejki(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """POST kursu roku z art. 38ae zleca `cit_kurs_art38ae` do kolejki workera: strona nie ma
    sieci. Kurs i dziennik pojawiają się dopiero po wykonaniu przez workera."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/cit/art38ae/kurs",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "okres_id": str(okres_id)},
    )
    assert odp.status_code == 200
    zadania = baza_ksiegowa.execute("SELECT rodzaj, stan, parametry FROM kolejka_zadan").fetchall()
    assert [(r, s) for r, s, _ in zadania] == [("cit_kurs_art38ae", "oczekuje")]
    assert json.loads(zadania[0][2]) == {"okres_id": okres_id}
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kurs_roku_art38ae'",
    ) == 0


@SPOLKA
@pokrywa_mutacje("zapisz_wydruk_ewidencji_rocznej_cit")
def test_wydruk_zestawienia_rocznego_zapisuje_plik_i_oddaje_go_do_pobrania(
    klient, csrf_sesji, konto, ustawienia, baza_ksiegowa, forma_prawna
):
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/cit/roczne/wydruk",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "okres_id": str(okres_id)},
    )
    assert odp.status_code == 200, odp.text
    katalog = ustawienia.cfg.sciezka("biezace") / str(ROK) / "cit"
    (plik,) = katalog.iterdir()
    assert plik.name in odp.headers["content-disposition"]
    assert odp.content == plik.read_bytes()
