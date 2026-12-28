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
import re
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.ksiegi import osoba
from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.web import operacje
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import kolejka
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
    okres_id = _okres_bez_kartoteki(ustawienia, baza_ksiegowa)
    zaloguj(klient, zegar)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen")
    odp = klient.get("/cit")
    assert odp.status_code == 200
    assert polecenia.pobierz_profil_cit(ustawienia.cfg, baza_ksiegowa, kontekst=_kontekst(ustawienia)) is None
    assert "nie ma jeszcze zapisanej kartoteki podatkowej" in odp.text
    # Okres istnieje, więc bez bramki kartoteki usługa odmówiłaby własnym tekstem (`podatki.cit.profil`).
    for zapytanie in ("/cit?miesiac=2026-09", f"/cit?okres_id={okres_id}"):
        odp = klient.get(zapytanie)
        assert odp.status_code == 409
        assert "Spółka nie ma jeszcze zapisanej kartoteki podatkowej" in odp.text
        assert "nie wybiera stawki za spółkę" not in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen") == przed


@SPOLKA
def test_kartoteka_historia_i_roznice_to_wynik_adaptera(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    zaloguj(klient, zegar)
    kontekst = _kontekst(ustawienia)
    profil = polecenia.pobierz_profil_cit(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst)
    assert profil is not None
    odp = klient.get("/cit")
    assert odp.status_code == 200
    # Karta kartoteki to część przed formularzem „Ustal kartotekę”, bo jego opcje zawierają te same wartości.
    karta = odp.text.split('aria-labelledby="naglowek-kartoteka"', 1)[1].split("<h3>Ustal kartotekę", 1)[0]
    historia = odp.text.split('id="historia-kartotek"', 1)[1].split("</table>", 1)[0]
    for napis in (profil.status_podatnika, profil.czestotliwosc_zaliczek, profil.podstawa, profil.obowiazuje_od):
        assert html.escape(napis) in karta
    for napis in (profil.status_podatnika, profil.czestotliwosc_zaliczek, profil.podstawa):
        assert html.escape(napis) in historia
    # Bez wybranego okresu strona nie czyta ewidencji sama: prosi o wybór, a nie pokazuje okresu ostatniego.
    assert "Wybierz okres obrotowy, żeby zobaczyć jego ewidencję różnic" in odp.text
    odp = klient.get(f"/cit?okres_id={okres_id}")
    assert odp.status_code == 200
    historia = polecenia.pobierz_historie_cit(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst)
    assert len(historia) == 1
    assert "Ewidencja różnic tego okresu jest pusta" in odp.text


def _okres_bez_kartoteki(ustawienia, conn) -> int:
    kontekst = _kontekst(ustawienia)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=date(ROK, 1, 1))
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(ROK, 1, 1))
    return uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa=str(ROK), data_od=date(ROK, 1, 1), data_do=date(ROK, 12, 31)
    )


def _zasiej_dochod_i_zaliczke(ustawienia, conn, okres_id: int) -> None:
    """Przychód 100 000,00 zł w marcu (konto 700 Ma, 200 Wn) i zaliczka 2 000,00 zł za sierpień.

    Ręcznie: dochód 100 000,00 zł; limit roku 2 000 000 euro × 4,2763 = 8 553 000 zł, więc 9 %;
    podatek narastająco 9 % × 100 000 = 9 000,00 zł; zaliczki zapłacone 2 000,00 zł; dopłata
    9 000 − 2 000 = 7 000,00 zł (różnica ponad próg art. 25 ust. 18, czyli 1000 zł, idzie w całości).
    Te cztery liczby są różne, więc pomylenie pola z innym widać na stronie.
    """
    kontekst = _kontekst(ustawienia)
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(ROK, 3, 10),
        data_zaksiegowania=date(ROK, 3, 10),
        opis="Sprzedaż testowa",
        pozycje=[
            uslugi_ksiegi.PozycjaDekretu(konto_numer="200", strona="Wn", kwota=Decimal("100000")),
            uslugi_ksiegi.PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("100000")),
        ],
    )
    polecenia.zapisz_wplate(
        ustawienia.cfg,
        conn,
        "zaliczka_cit",
        f"{ROK}-09-20",
        f"{ROK}-08",
        "2000,00",
        "sierpień",
        kontekst=kontekst,
        okres_obrotowy_id=okres_id,
    )


def _wartosc_pary(tekst: str, etykieta: str) -> str:
    """Wartość z pary `<dt>etykieta</dt><dd>wartość</dd>`. Pary nie ma albo jest więcej niż jedna: wyjątek."""
    pary = re.findall(rf"<dt>{re.escape(etykieta)}</dt><dd>([^<]*)</dd>", tekst)
    assert len(pary) == 1, (etykieta, pary)
    return pary[0]


@SPOLKA
def test_zaliczka_i_zestawienie_roczne_to_wynik_adaptera(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    _zasiej_dochod_i_zaliczke(ustawienia, baza_ksiegowa, okres_id)
    zaloguj(klient, zegar)
    kontekst = _kontekst(ustawienia)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen")
    z = polecenia.policz_zaliczke_cit(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst, miesiac="2026-09")
    assert (z.dochod, z.podatek_narastajaco, z.zaplacono, z.do_zaplaty) == (
        "100000,00",
        "9000,00",
        "2000,00",
        "7000,00",
    )
    odp = klient.get("/cit?miesiac=2026-09")
    assert odp.status_code == 200
    tekst = html.unescape(odp.text)
    assert _wartosc_pary(tekst, "Dochód podatkowy") == z.dochod
    assert _wartosc_pary(tekst, "Podatek narastająco") == z.podatek_narastajaco
    assert _wartosc_pary(tekst, "Zaliczki zapłacone") == z.zaplacono
    assert _wartosc_pary(tekst, "DO ZAPŁATY") == z.do_zaplaty
    assert _wartosc_pary(tekst, "Stawka") == z.stawka
    assert _wartosc_pary(tekst, "Wersja reguł CIT") == z.wersja_regul
    e = polecenia.pobierz_ewidencje_roczna_cit(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst, okres_id=okres_id)
    assert (e.dochod, e.podatek_nalezny, e.zaliczki_zaplacone, e.do_zaplaty, e.nadplata) == (
        "100000,00",
        "9000,00",
        "2000,00",
        "7000,00",
        "0,00",
    )
    odp = klient.get(f"/cit?okres_id={okres_id}")
    assert odp.status_code == 200
    tekst = html.unescape(odp.text)
    assert html.escape(e.okres_nazwa) in odp.text
    assert _wartosc_pary(tekst, "Dochód podatkowy") == e.dochod
    assert _wartosc_pary(tekst, "Podatek należny") == e.podatek_nalezny
    assert _wartosc_pary(tekst, "Zaliczki zapłacone") == e.zaliczki_zaplacone
    assert _wartosc_pary(tekst, "Dopłata") == e.do_zaplaty
    assert _wartosc_pary(tekst, "Nadpłata") == e.nadplata
    assert _wartosc_pary(tekst, "Stawka") == e.stawka
    assert _wartosc_pary(tekst, "Wersja reguł CIT") == e.wersja_regul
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


def _dane_roznicy(okres_id: int, **zmiany) -> dict[str, str]:
    dane = {
        "csrf": "",
        "token_operacji": TOKEN,
        "okres_id": str(okres_id),
        "rodzaj": "nkup",
        "data_ujecia": "2026-11-30",
        "kwota": "1769,70",
        "opis": "nkup ręczny",
        "podstawa_prawna": "art. 15 ust. 4h ustawy o CIT",
        "dra": "",
    }
    dane.update(zmiany)
    return dane


def _odpis_samochodu_ponizej_limitu(ustawienia, conn) -> int:
    """Odpis kwietnia samochodu osobowego za 60 000 zł z napędem spalinowym 120 g/km: rata 1 000 zł mieści się w limicie,
    więc nkup nie powstaje. Zwraca numer dekretu odpisu."""
    kontekst = _kontekst(ustawienia)
    cur = conn.execute(
        """
        INSERT INTO srodek_trwaly (
            nazwa, kst, data_przyjecia, wartosc_poczatkowa, stawka_amortyzacji_roczna, rodzaj_skladnika
        ) VALUES (?, ?, ?, ?, ?, 'srodek_trwaly')
        """,
        ("Samochód testowy", "741", f"{ROK}-03-01", "60000", "0.20"),
    )
    conn.commit()
    srodek_id = int(cur.lastrowid or 0)
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn, kontekst=kontekst, srodek_trwaly_id=srodek_id, stawka=Decimal("0.20")
    )
    uslugi_ksiegi.ustaw_dane_samochodu(
        conn, kontekst=kontekst, srodek_trwaly_id=srodek_id, emisja_co2=120, naped="spalinowy"
    )
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn, kontekst=kontekst, srodek_trwaly_id=srodek_id, miesiac=f"{ROK}-04"
    )
    wiersz = conn.execute(
        "SELECT dekret_id FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ?", (srodek_id,)
    ).fetchone()
    return int(wiersz[0])


@SPOLKA
@pokrywa_mutacje("dodaj_roznice_cit")
@pytest.mark.parametrize(
    ("dra", "komunikat"),
    [
        ("2026-12", "Brak zatwierdzonej listy z wypłatą w 2026-12"),
    ],
)
def test_nkup_reczny_na_stronie_odmawia_409_bez_wiersza(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, dra, komunikat
):
    """POST korekty z rodzajem nkup i DRA bez zatwierdzonej listy płatnika odmawia 409 z komunikatem pod
    formularzem, a skutek to zero wierszy nkup i zero wiązań DRA. Nkup bez DRA nie odmawia: patrz
    `test_nkup_bez_dra_na_stronie_zapisuje_zwykla_korekte`."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/cit/roznica/dodaj",
        data=_dane_roznicy(okres_id, csrf=csrf_sesji, dra=dra),
    )
    assert odp.status_code == 409
    assert komunikat in html.unescape(odp.text)
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM roznica_podatkowa WHERE rodzaj = 'nkup'") == 0
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM nkup_dra") == 0


@SPOLKA
@pokrywa_mutacje("dodaj_roznice_cit")
def test_nkup_bez_dra_na_stronie_zapisuje_zwykla_korekte(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Nkup bez DRA (np. mandat w kosztach) to zwykła korekta: strona zapisuje wiersz z datą w okresie,
    bez wiązania z DRA."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/cit/roznica/dodaj",
        data=_dane_roznicy(okres_id, csrf=csrf_sesji, dra=""),
    )
    assert odp.status_code == 200
    assert "Ujęto nkup" in html.unescape(odp.text)
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM roznica_podatkowa WHERE rodzaj = 'nkup' AND kwota_grosze = 176970",
    ) == 1
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM nkup_dra") == 0


@SPOLKA
@pokrywa_mutacje("dodaj_roznice_cit")
def test_nkup_z_numerem_dekretu_na_stronie_wiaze_wiersz_z_dekretem(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Pole „Numer dekretu odpisu” idzie do `dekret_id` wiersza nkup, ten sam numer, który wypisuje zdanie po zapisie
    napędu. Dekret jest prawdziwym odpisem samochodu osobowego, bo zwykły dekret numeru odpisu odmawia."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    dekret_id = _odpis_samochodu_ponizej_limitu(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/cit/roznica/dodaj",
        data=_dane_roznicy(okres_id, csrf=csrf_sesji, dekret=str(dekret_id)),
    )
    assert odp.status_code == 200
    assert liczba(
        baza_ksiegowa,
        f"SELECT count(*) FROM roznica_podatkowa WHERE rodzaj = 'nkup' AND dekret_id = {dekret_id}",
    ) == 1


@SPOLKA
@pokrywa_mutacje("dodaj_roznice_cit")
@pytest.mark.parametrize("dekret", ["0", "-3", "abc"])
def test_numer_dekretu_nie_dodatni_na_stronie_odmawia_400_bez_wiersza(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, dekret
):
    """Numer dekretu musi być dodatnią liczbą całkowitą albo pusty. Inne wartości odrzuca strona, zanim dotknie tokenu
    i bazy, więc nie zostaje ani wiersz, ani zużyty token."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/cit/roznica/dodaj",
        data=_dane_roznicy(okres_id, csrf=csrf_sesji, dekret=dekret),
    )
    assert odp.status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM roznica_podatkowa WHERE rodzaj = 'nkup'") == 0


@SPOLKA
@pokrywa_mutacje("dodaj_roznice_cit")
def test_nkup_z_nieistniejacym_dekretem_na_stronie_odmawia_zdaniem_bez_wiersza(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Literówka w numerze dekretu odpisu to odmowa z czytelnym zdaniem pod formularzem, a nie „Błąd programu”. Nic się
    nie zapisuje: ani wiersz nkup, ani zużyty token."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/cit/roznica/dodaj",
        data=_dane_roznicy(okres_id, csrf=csrf_sesji, dekret="999999"),
    )
    assert odp.status_code == 409
    assert "Nie ma dekretu o numerze 999999" in html.unescape(odp.text)
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM roznica_podatkowa WHERE rodzaj = 'nkup'") == 0


@SPOLKA
@pokrywa_mutacje("dodaj_roznice_cit")
def test_korekta_na_stronie_zapisuje_wiersz_i_dziennik(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """POST korekty innego rodzaju zapisuje wiersz ewidencji i wpis w dzienniku, bez DRA."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/cit/roznica/dodaj",
        data=_dane_roznicy(
            okres_id,
            csrf=csrf_sesji,
            rodzaj="przychod_niepodatkowy",
            charakter="przejsciowy",
            kwota="500,00",
            opis="Dywidenda",
            podstawa_prawna="art. 12 ust. 1 ustawy o CIT",
        ),
    )
    assert odp.status_code == 200
    assert "Ujęto korektę" in html.unescape(odp.text)
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM roznica_podatkowa WHERE rodzaj = 'przychod_niepodatkowy' AND kwota_grosze = 50000",
    ) == 1
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'zapis_roznicy_podatkowej'",
    ) == 1


@SPOLKA
@pokrywa_mutacje("dodaj_roznice_cit")
def test_ewidencja_roznic_idzie_za_wybranym_okresem_a_nie_ostatnim(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Korekta z okresu ROK wraca na stronie po wskazaniu tego okresu, mimo że poźniej otwarto ROK+1.
    Dawny `pobierz_roznice_cit` pokazywał tylko ostatni okres, więc korekta znikała z ekranu (C145#2)."""
    okres_2026 = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/cit/roznica/dodaj",
        data=_dane_roznicy(
            okres_2026,
            csrf=csrf_sesji,
            rodzaj="przychod_niepodatkowy",
            charakter="przejsciowy",
            kwota="500,00",
            opis="Dywidenda",
            podstawa_prawna="art. 12 ust. 1 ustawy o CIT",
        ),
    )
    assert odp.status_code == 200
    okres_2027 = uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa,
        kontekst=_kontekst(ustawienia),
        nazwa=str(ROK + 1),
        data_od=date(ROK + 1, 1, 1),
        data_do=date(ROK + 1, 12, 31),
    )
    # Sesja z fixture `csrf_sesji` już jest zalogowana. Drugie logowanie w tym samym kroku TOTP
    # odrzuca program jako już użyty kod, więc tu go nie powtarzamy.
    odp_2026 = klient.get(f"/cit?okres_id={okres_2026}")
    assert "Dywidenda" in html.unescape(odp_2026.text)
    kontekst = _kontekst(ustawienia)
    wiersze_2027 = polecenia.pobierz_roznice_cit(
        ustawienia.cfg, baza_ksiegowa, kontekst=kontekst, okres_obrotowy_id=okres_2027
    ).wiersze
    assert wiersze_2027 == ()


@SPOLKA
@pokrywa_mutacje("usun_roznice_cit")
def test_usuniecie_roznicy_na_stronie_zapisuje_dziennik(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """POST usunięcia korekty kasuje wiersz i zostawia wpis w dzienniku; numer bez wiersza to odmowa 409."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    klient.post(
        "/cit/roznica/dodaj",
        data=_dane_roznicy(
            okres_id,
            csrf=csrf_sesji,
            rodzaj="przychod_niepodatkowy",
            charakter="przejsciowy",
            kwota="500,00",
            opis="Dywidenda",
            podstawa_prawna="art. 12 ust. 1 ustawy o CIT",
        ),
    )
    roznica_id = liczba(baza_ksiegowa, "SELECT id FROM roznica_podatkowa")

    odp = klient.post(
        "/cit/roznica/usun",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "roznica": str(roznica_id)},
    )
    assert odp.status_code == 200
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM roznica_podatkowa") == 0
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'usuniecie_roznicy_podatkowej'",
    ) == 1

    # Ponowne wysłanie tym samym tokenem to powtórka sukcesu, nie drugie usunięcie: po odmowę idzie
    # świeży token, jak przy ponowieniu formularza po odmowie.
    odp_brak = klient.post(
        "/cit/roznica/usun",
        data={"csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "roznica": str(roznica_id)},
    )
    assert odp_brak.status_code == 409
    assert "Nie ma korekty" in html.unescape(odp_brak.text)


@SPOLKA
@pokrywa_mutacje("uzupelnij_roznice_cit")
def test_odpowiedz_na_wpis_sprzed_0336_zapisuje_dziennik_a_druga_nie_podmienia(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """POST odpowiedzi na wpis bez charakteru zapisuje charakter i wpis w dzienniku, a drugie wysłanie z nowym
    tokenem nie zmienia odpowiedzi: strona pokazuje odmowę pod formularzem."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    klient.post(
        "/cit/roznica/dodaj",
        data=_dane_roznicy(
            okres_id,
            csrf=csrf_sesji,
            rodzaj="przychod_niepodatkowy",
            charakter="przejsciowy",
            kwota="500,00",
            opis="Dywidenda",
            podstawa_prawna="art. 12 ust. 1 ustawy o CIT",
        ),
    )
    roznica_id = liczba(baza_ksiegowa, "SELECT id FROM roznica_podatkowa")
    # Stan wiersza sprzed migracji 0336: bez charakteru, ze znacznikiem z migracji 0484.
    baza_ksiegowa.execute("UPDATE roznica_podatkowa SET charakter = NULL, wymaga_odpowiedzi = 1")
    baza_ksiegowa.commit()

    odp = klient.post(
        "/cit/roznica/uzupelnij",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "roznica": str(roznica_id), "charakter": "trwaly"},
    )
    assert odp.status_code == 200
    assert odp.headers.get("HX-Refresh") == "true"
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM roznica_podatkowa WHERE charakter = 'trwaly'") == 1
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'uzupelnienie_roznicy_podatkowej'",
    ) == 1

    odp_drugi = klient.post(
        "/cit/roznica/uzupelnij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": operacje.nowy_token(),
            "roznica": str(roznica_id),
            "charakter": "przejsciowy",
        },
    )
    assert "ma już odpowiedź" in html.unescape(odp_drugi.text)
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM roznica_podatkowa WHERE charakter = 'trwaly'") == 1


@SPOLKA
@pokrywa_mutacje("uzupelnij_roznice_cit")
def test_odpowiedz_nieujety_w_ksiegach_zapisuje_skutek_a_druga_odmawia(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """POST odpowiedzi „nieujęty w księgach” zdejmuje znacznik i zostawia rok NULL (K_8) oraz zapisuje wpis
    w dzienniku. Drugie wysłanie z nowym tokenem odmawia i niczego nie zmienia."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    klient.post(
        "/cit/roznica/dodaj",
        data=_dane_roznicy(
            okres_id,
            csrf=csrf_sesji,
            rodzaj="koszt_podatkowy_spoza_ksiag",
            kwota="123,00",
            opis="Koszt spoza ksiąg",
            podstawa_prawna="art. 16 ust. 1 ustawy o CIT",
        ),
    )
    roznica_id = liczba(baza_ksiegowa, "SELECT id FROM roznica_podatkowa")
    # Stan wiersza sprzed migracji 0336 z pytaniem o rok, ze znacznikiem z migracji 0484.
    baza_ksiegowa.execute("UPDATE roznica_podatkowa SET wymaga_odpowiedzi = 1")
    baza_ksiegowa.commit()

    odp = klient.post(
        "/cit/roznica/uzupelnij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "roznica": str(roznica_id),
            "nieujety_w_ksiegach": "tak",
        },
    )
    assert odp.status_code == 200
    assert odp.headers.get("HX-Refresh") == "true"
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM roznica_podatkowa WHERE wymaga_odpowiedzi = 0 AND rok_ujecia_w_ksiegach IS NULL",
    ) == 1
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'uzupelnienie_roznicy_podatkowej'",
    ) == 1

    odp_drugi = klient.post(
        "/cit/roznica/uzupelnij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": operacje.nowy_token(),
            "roznica": str(roznica_id),
            "rok_ujecia": "2025",
        },
    )
    assert "nie czeka na odpowiedź" in html.unescape(odp_drugi.text)
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM roznica_podatkowa WHERE rok_ujecia_w_ksiegach IS NOT NULL") == 0


@SPOLKA
@pokrywa_mutacje("ustal_profil_cit")
def test_ustalenie_kartoteki_bez_daty_odmawia_409_i_nie_zapisuje(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """POST kartoteki bez daty (brak wyboru bez domyślnej) odmawia 409, bez wiersza profilu i wpisu dziennika."""
    odp = klient.post(
        "/cit/profil/ustal",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "obowiazuje_od": "",
            "status_podatnika": "maly",
            "czestotliwosc_zaliczek": "miesieczna",
            "podstawa": "uchwała wspólników",
        },
    )
    assert odp.status_code == 409
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM profil_cit") == 0
    assert liczba(
        baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ustalenie_profilu_cit'"
    ) == 0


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
def test_odpowiedz_art38ae_powtorka_nie_zapisuje_a_inna_odpowiedz_tym_samym_tokenem_to_nowy_zapis(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Sukces odsyła HX-Refresh, a formularz zostaje przy tym samym tokenie. Skrót danych wiąże wynik z danymi
    formularza: to samo wysłanie to powtórka bez nowego zapisu, a inna odpowiedź z tym tokenem to nowy zapis."""
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    profil_id = baza_ksiegowa.execute("SELECT id FROM profil_cit").fetchone()[0]
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "profil_id": str(profil_id)}
    odp = klient.post("/cit/art38ae/odpowiedz", data={**dane, "odpowiedz": "tak"})
    assert odp.status_code == 200
    assert odp.headers.get("HX-Refresh") == "true"
    powtorka = klient.post("/cit/art38ae/odpowiedz", data={**dane, "odpowiedz": "tak"})
    assert powtorka.status_code == 200
    assert "wcześniejszego zapisu tych samych danych" in powtorka.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'odpowiedz_art38ae'") == 1
    zmiana = klient.post("/cit/art38ae/odpowiedz", data={**dane, "odpowiedz": "nie"})
    assert zmiana.status_code == 200
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'odpowiedz_art38ae'") == 2


@SPOLKA
def test_nkup_po_odmowie_wykonuje_poprawione_wysylanie_i_wraca_na_okres(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    """Odmowa nkupu nic nie zapisuje, więc zwalnia token: poprawione wysłanie z tym samym tokenem się wykonuje.
    Sukces przenosi na ewidencję okresu wybranego w formularzu (HX-Redirect), a nie na odświeżenie adresu."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    wolania: list[str] = []

    def szpieg(cfg, conn, *, kontekst, kwota_tekst, **kwargs):
        wolania.append(kwota_tekst)
        if not kwota_tekst.strip():
            raise NieprawidloweDaneError("Podaj kwotę kosztu.", kod="cit.samochod_kwota_brak")
        return 7

    monkeypatch.setattr(polecenia, "ujmij_koszt_samochodu", szpieg)
    dane = {
        "csrf": csrf_sesji, "token_operacji": TOKEN, "okres_id": str(okres_id), "data_ujecia": "2027-03-31",
        "rodzaj": "leasing", "opis": "Leasing", "naped": "elektryczny", "emisja_co2": "", "wartosc": "",
        "czesc": "",
    }
    odmowa = klient.post("/cit/samochod/nkup", data={**dane, "kwota": ""})
    assert odmowa.status_code == 409

    sukces = klient.post("/cit/samochod/nkup", data={**dane, "kwota": "4000,00"})
    assert wolania == ["", "4000,00"]
    assert sukces.status_code == 200
    assert sukces.headers.get("HX-Redirect") == f"/cit?okres_id={okres_id}"


@SPOLKA
def test_pobierz_xml_cit8_zly_skrot_to_400(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Plik CIT-8 oddaje się tylko z SHA-256 z wydruku; zły skrót to 400, zanim program cokolwiek zapisze."""
    odp = klient.post(
        "/cit/cit8/pobierz",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "rok": str(ROK), "sha256": "nie-skrot"},
    )
    assert odp.status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'cit8_eksport'") == 0


@SPOLKA
def test_pobierz_xml_cit8_bez_odpowiedzi_odmawia_i_nie_zapisuje_pliku(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Pobranie odtwarza plik tą samą funkcją co zapis: bez odpowiedzi człowieka odmawia (409), zanim cokolwiek zapisze."""
    odp = klient.post(
        "/cit/cit8/pobierz",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "rok": str(ROK), "sha256": "0" * 64},
    )
    assert odp.status_code == 409
    assert not list(ustawienia.cfg.sciezka("eksport").glob("*-cit8.xml"))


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


_ODNOWIONY_TOKEN_STAWKI = re.compile(r'id="tok-stawka" name="token_operacji" value="([^"]+)"')
_ODNOWIONY_TOKEN_KURSU = re.compile(r'id="tok-kurs-progu" name="token_operacji" value="([^"]+)"')


@SPOLKA
def test_stawka_w_toku_nie_odnawia_tokenu_a_drugi_klik_to_to_samo_zadanie(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Zadanie w toku: odpowiedź nie niesie nowego tokenu, więc drugi klik z tym samym tokenem i danymi trafia
    w to samo zadanie kolejki (`UNIQUE(token_operacji)`), a nie zleca drugie. Po `zakonczone` stan zadania odnawia
    token pod id `tok-stawka`, które jest na stronie."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    dane = {
        "csrf": csrf_sesji, "token_operacji": TOKEN, "okres_id": str(okres_id),
        "wylaczenie_1a": "nie", "wylaczenie_1c": "nie", "zyski_kapitalowe": "nie",
    }
    pierwsze = klient.post("/cit/stawka/potwierdz", data=dane)
    drugie = klient.post("/cit/stawka/potwierdz", data=dane)

    assert pierwsze.status_code == 200 and drugie.status_code == 200
    assert _ODNOWIONY_TOKEN_STAWKI.search(pierwsze.text) is None
    assert _ODNOWIONY_TOKEN_STAWKI.search(drugie.text) is None
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM kolejka_zadan WHERE rodzaj = 'cit_stawka_potwierdz'") == 1
    assert 'id="tok-stawka"' in klient.get(f"/cit?okres_id={okres_id}").text

    (token_zadania,) = baza_ksiegowa.execute(
        "SELECT token_operacji FROM kolejka_zadan WHERE rodzaj = 'cit_stawka_potwierdz'"
    ).fetchone()
    zadanie = kolejka.pobierz_nastepne(baza_ksiegowa, kontekst=_kontekst(ustawienia))
    kolejka.zakoncz(baza_ksiegowa, zadanie.id, wynik={"tekst": "warunki zapisane"}, kontekst=_kontekst(ustawienia))
    nowy = _ODNOWIONY_TOKEN_STAWKI.search(klient.get(f"/zadania/{token_zadania}?odnow=tok-stawka").text)
    assert nowy is not None and nowy.group(1) != TOKEN

    trzecie = klient.post("/cit/stawka/potwierdz", data={**dane, "token_operacji": nowy.group(1), "wylaczenie_1a": "tak"})
    assert trzecie.status_code == 200
    zadania = baza_ksiegowa.execute("SELECT parametry FROM kolejka_zadan ORDER BY id").fetchall()
    assert [json.loads(p)["ust_1a"] for (p,) in zadania] == [False, True]


@SPOLKA
def test_kurs_38ae_w_toku_nie_odnawia_tokenu_a_drugi_klik_to_to_samo_zadanie(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Zadanie w toku: drugi klik z tym samym tokenem i okresem trafia w to samo zadanie kolejki. Po `zakonczone`
    stan zadania odnawia token pod id `tok-kurs-progu`. Nowy token z innym okresem zleca drugie zadanie."""
    okres_2026 = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    okres_2027 = uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa, kontekst=_kontekst(ustawienia), nazwa="2027",
        data_od=date(2027, 1, 1), data_do=date(2027, 12, 31),
    )
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "okres_id": str(okres_2026)}
    pierwsze = klient.post("/cit/art38ae/kurs", data=dane)
    drugie = klient.post("/cit/art38ae/kurs", data=dane)

    assert pierwsze.status_code == 200 and drugie.status_code == 200
    assert _ODNOWIONY_TOKEN_KURSU.search(pierwsze.text) is None
    assert _ODNOWIONY_TOKEN_KURSU.search(drugie.text) is None
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM kolejka_zadan WHERE rodzaj = 'cit_kurs_art38ae'") == 1
    assert 'id="tok-kurs-progu"' in klient.get(f"/cit?okres_id={okres_2026}").text

    (token_zadania,) = baza_ksiegowa.execute(
        "SELECT token_operacji FROM kolejka_zadan WHERE rodzaj = 'cit_kurs_art38ae'"
    ).fetchone()
    zadanie = kolejka.pobierz_nastepne(baza_ksiegowa, kontekst=_kontekst(ustawienia))
    kolejka.zakoncz(baza_ksiegowa, zadanie.id, wynik={"tekst": "kurs zapisany"}, kontekst=_kontekst(ustawienia))
    nowy = _ODNOWIONY_TOKEN_KURSU.search(klient.get(f"/zadania/{token_zadania}?odnow=tok-kurs-progu").text)
    assert nowy is not None and nowy.group(1) != TOKEN

    trzecie = klient.post(
        "/cit/art38ae/kurs", data={**dane, "token_operacji": nowy.group(1), "okres_id": str(okres_2027)}
    )
    assert trzecie.status_code == 200
    zadania = baza_ksiegowa.execute("SELECT parametry FROM kolejka_zadan ORDER BY id").fetchall()
    assert [json.loads(p)["okres_id"] for (p,) in zadania] == [okres_2026, okres_2027]


@SPOLKA
def test_korekta_do_innego_okresu_wraca_na_ewidencje_tego_okresu(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    """Wiersz dopisany do okresu wybranego w formularzu ma być widoczny po powrocie. Strona przenosi na
    `/cit?okres_id=` tego okresu, a nie odświeża adres z poprzedniego okresu."""
    okres_2026 = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    okres_2027 = uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa, kontekst=_kontekst(ustawienia), nazwa="2027",
        data_od=date(2027, 1, 1), data_do=date(2027, 12, 31),
    )
    odp = klient.post(
        "/cit/roznica/dodaj",
        data=_dane_roznicy(
            okres_2026,
            csrf=csrf_sesji,
            rodzaj="przychod_niepodatkowy",
            charakter="przejsciowy",
            kwota="500,00",
            opis="Dywidenda",
            podstawa_prawna="art. 12 ust. 1 ustawy o CIT",
        ),
    )
    assert odp.status_code == 200
    assert odp.headers.get("HX-Redirect") == f"/cit?okres_id={okres_2026}"
    assert "HX-Refresh" not in odp.headers
    assert "Dywidenda" in html.unescape(klient.get(f"/cit?okres_id={okres_2026}").text)
    assert "Dywidenda" not in klient.get(f"/cit?okres_id={okres_2027}").text

    def szpieg(cfg, conn, *, kontekst, okres_obrotowy_id, **kwargs):
        return 7

    monkeypatch.setattr(polecenia, "ujmij_koszt_samochodu", szpieg)
    odp = klient.post(
        "/cit/samochod/nkup",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN, "okres_id": str(okres_2027), "data_ujecia": "2027-03-31",
            "rodzaj": "leasing", "kwota": "4000,00", "opis": "Leasing", "naped": "elektryczny",
            "emisja_co2": "", "wartosc": "", "czesc": "",
        },
    )
    assert odp.status_code == 200
    assert odp.headers.get("HX-Redirect") == f"/cit?okres_id={okres_2027}"


@SPOLKA
@pytest.mark.parametrize(
    ("kwota", "opis", "wpisow"),
    [("700,00", "Dywidenda druga", 2), ("500,00", "Dywidenda", 1)],
)
def test_roznica_ten_sam_token_nowe_dane_to_kolejny_wpis_a_te_same_powtorka(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, kwota, opis, wpisow
):
    """Ten sam token z inną kwotą i opisem dopisuje drugą korektę, a te same dane to powtórka bez nowego wiersza."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    dane = _dane_roznicy(
        okres_id,
        csrf=csrf_sesji,
        rodzaj="przychod_niepodatkowy",
        charakter="przejsciowy",
        kwota="500,00",
        opis="Dywidenda",
        podstawa_prawna="art. 12 ust. 1 ustawy o CIT",
    )
    assert klient.post("/cit/roznica/dodaj", data=dane).status_code == 200
    drugi = klient.post("/cit/roznica/dodaj", data={**dane, "kwota": kwota, "opis": opis})
    assert drugi.status_code == 200, drugi.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM roznica_podatkowa") == wpisow


@SPOLKA
def test_zaliczka_bez_okresu_nie_ma_domyslnego_okresu_na_stronie(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    """Pole okresu przy zaliczce zapisanej przed podziałem okresów jest wymagane, więc bez pustej opcji przeglądarka
    sama zaznacza pierwszy okres i wysyła go jako wybór użytkownika. Strona ma pusty „wybierz” jak okno.
    Dane atrapowe: jedna wpłata 10 000,00 zł za wrzesień i dwa okresy do wyboru."""
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    zaliczka = SimpleNamespace(
        id=7,
        data_wplaty="2027-09-20",
        okres="2027-09",
        kwota="10000,00",
        okresy=((1, "2026/2027"), (2, "2027/2028")),
    )
    monkeypatch.setattr(polecenia, "zaliczki_cit_bez_okresu", lambda cfg, conn, *, kontekst: [zaliczka])
    tekst = klient.get("/cit").text
    assert 'name="okres_obrotowy" required>' in tekst
    assert '<option value="" selected>— wybierz okres —</option><option value="1">nr 1: 2026/2027</option>' in tekst


def _granica_okresow_2027(ustawienia, conn) -> tuple[int, int]:
    """Okres 2026/2027 do 14.02.2027 i likwidacja od 15.02.2027: luty 2027 dzieli granicę okresów.
    Zwraca (id okresu 2026/2027, id likwidacji)."""
    kontekst = _kontekst(ustawienia)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=date(2026, 7, 1))
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 7, 1))
    # Koniec w połowie miesiąca wymaga przyczyny zamknięcia z listy `PODSTAWY_ZAMKNIECIA`: zmiana działalności w
    # likwidację od 15.02.2027 to zakończenie działalności (art. 12 ust. 2 pkt 2 UoR).
    przed = uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst,
        nazwa="2026/2027",
        data_od=date(2026, 7, 1),
        data_do=date(2027, 2, 14),
        podstawa_zamkniecia="zakonczenie_dzialalnosci",
    )
    likwidacja = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="likwidacja", data_od=date(2027, 2, 15), data_do=date(2027, 6, 30)
    )
    # Strona pokazuje formularz wpłaty tylko z profilem CIT, a stawka musi być potwierdzona dla okresów.
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst,
        obowiazuje_od=date(2026, 1, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="uchwała wspólników 2026-01-02",
    )
    potwierdz_stawke_cit_testowo(conn)
    return przed, likwidacja


@SPOLKA
def test_zaliczka_cit_na_granicy_okresow_zapisuje_okres_na_stronie(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Spółka wpisuje zaliczkę CIT za luty 2027, który dzieli granicę okresów. Bez wskazanego okresu zapis
    odmawia i wiersza `wplata` nie ma. Z okresem 2026/2027 wiersz zapisuje się z tym okresem, a strona pokazuje
    listę wyboru z dwoma okresami tego miesiąca. Ręcznie: wpłata 300,00 zł za 2027-02.
    Na starym kodzie strony nie ma trasy `/cit/wplata` (404), więc asercja na zapis pada."""
    przed, likwidacja = _granica_okresow_2027(ustawienia, baza_ksiegowa)
    tekst = klient.get("/cit?miesiac=2027-02").text
    assert f'<option value="{przed}">' in tekst and f'<option value="{likwidacja}">' in tekst
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "data_wplaty": "2027-02-20",
        "okres": "2027-02",
        "kwota_wplaty": "300,00",
        "uwagi": "przelew testowy",
        "okres_obrotowy": "",
    }
    bez = klient.post("/cit/wplata", data=dane)
    assert bez.status_code == 409
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM wplata WHERE rodzaj = 'zaliczka_cit'").fetchone()[0] == 0

    z = klient.post("/cit/wplata", data={**dane, "token_operacji": TOKEN + "z", "okres_obrotowy": str(przed)})
    assert z.status_code == 200
    wiersz = baza_ksiegowa.execute(
        "SELECT okres, okres_obrotowy_id, kwota FROM wplata WHERE rodzaj = 'zaliczka_cit'"
    ).fetchone()
    assert (wiersz[0], wiersz[1], Decimal(str(wiersz[2]).replace(",", "."))) == ("2027-02", przed, Decimal("300"))


@SPOLKA
def test_zaliczka_cit_bez_granicy_nie_pokazuje_wyboru_okresu(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Miesiąc w jednym okresie nie dzieli granicy, więc wyboru okresu na stronie nie ma. Numer okresu, którego nie ma
    w bazie, to odmowa usługi ze statusem 409, a wiersz się nie zapisuje. Na starym kodzie trasy `/cit/wplata` nie ma
    (404), więc asercja na status 409 pada."""
    okres = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    tekst = klient.get(f"/cit?miesiac={ROK}-03").text
    assert 'action="/cit/wplata"' in tekst  # formularz jest, więc brak selecta znaczy brak wyboru okresu
    assert 'name="okres_obrotowy"' not in tekst
    odp = klient.post(
        "/cit/wplata",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "data_wplaty": f"{ROK}-03-20",
            "okres": f"{ROK}-03",
            "kwota_wplaty": "100,00",
            "uwagi": "",
            "okres_obrotowy": str(okres + 99),
        },
    )
    assert odp.status_code == 409
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM wplata WHERE rodzaj = 'zaliczka_cit'").fetchone()[0] == 0


@SPOLKA
def test_zapis_wplaty_cit_na_stronie_niesie_potwierdzenie_zlozonego(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    """Strona CIT ma pole „wpłata jest przed złożeniem zeznania” jak ekran Podatki. Odmowa usługi po złożonym
    zeznaniu odsyła do tego pola, więc trasa musi przekazać je do usługi: z polem `True`, bez pola `False`.
    Spy na `polecenia.zapisz_wplate` sprawdza przekazanie argumentu. Na starym kodzie trasa nie zna pola, więc
    nie przekazuje argumentu wcale (`KeyError` w asercji na słownik wywołania)."""
    from types import SimpleNamespace

    przed, _ = _granica_okresow_2027(ustawienia, baza_ksiegowa)
    wywolania: list[dict[str, object]] = []

    def spy(cfg, conn, rodzaj, data_wplaty, okres, kwota_wplaty, uwagi, **kwargs):
        wywolania.append(kwargs)
        return SimpleNamespace(zdanie="")

    monkeypatch.setattr(polecenia, "zapisz_wplate", spy)
    assert 'name="zlozone_bez_tej_wplaty"' in klient.get("/cit?miesiac=2027-02").text
    dane = {
        "csrf": csrf_sesji,
        "data_wplaty": "2027-02-20",
        "okres": "2027-02",
        "kwota_wplaty": "300,00",
        "uwagi": "",
        "okres_obrotowy": str(przed),
    }

    with_potw = klient.post("/cit/wplata", data={**dane, "token_operacji": TOKEN + "p", "zlozone_bez_tej_wplaty": "1"})
    bez_potw = klient.post("/cit/wplata", data={**dane, "token_operacji": TOKEN + "b"})

    assert with_potw.status_code == 200 and bez_potw.status_code == 200
    assert [w["zlozone_bez_tej_wplaty"] for w in wywolania] == [True, False]
    assert [w["okres_obrotowy_id"] for w in wywolania] == [przed, przed]

