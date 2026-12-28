"""Profile ubezpieczeniowe na stronie: trzy osobne czynności (osoba → okres
→ ulga), skutek w bazie i dzienniku, PESEL nigdy na stronie ani w wyniku
operacji, świadoma data końca, tor KPiR.

MUTACJA-DOWOD: w `trasy/profile_ubezpieczeniowe.py::_koniec`
usunięcie odmowy dla pustej daty końca (zwrot `None` zamiast ValueError)
→ czerwony `test_pusta_data_konca_bez_zaznaczenia_to_odmowa`; usunięcie
`replace(surowy, "[PESEL]")` z `dodaj_osobe` → czerwony
`test_zly_pesel_nie_wraca_w_komunikacie_odmowy`. Po cofnięciu zielono."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.konta import magazyn
from eliczydlo.podatki import wplaty
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN, liczba_dziennika, wiersze

PESEL = "44051401359"
URL = "/profile-ubezpieczeniowe"


def _osoba(klient, csrf, token=TOKEN, **zmiany):
    dane = {"csrf": csrf, "token_operacji": token, "imie": "Jan", "nazwisko": "Testowy", "pesel": PESEL, "rola": "wlasciciel"}
    return klient.post(f"{URL}/osoba", data={**dane, **zmiany})


def _okres(klient, csrf, osoba_id, token=TOKEN + "o", **zmiany):
    dane = {
        "csrf": csrf,
        "token_operacji": token,
        "ubezpieczony_id": str(osoba_id),
        "kod_tytulu": "05 11 00",
        "zakres_skladek": ["emerytalne", "zdrowotne"],
        "podstawa_zdrowotnej": "dochod",
        "obowiazuje_od": "2026-01-01",
        "obowiazuje_do": "",
        "bez_konca": "1",
    }
    return klient.post(f"{URL}/okres", data={**dane, **zmiany})


def _id_osoby(ustawienia) -> int:
    return int(wiersze(ustawienia, "SELECT id FROM ubezpieczony")[0][0])


def _id_okresu(ustawienia) -> int:
    return int(wiersze(ustawienia, "SELECT id FROM okres_ubezpieczenia")[0][0])


def _wplata_skladki(ustawienia, okres: str) -> None:
    """Wpłata składki właściciela za `okres` (RRRR-MM), tak jak zapisuje ją `podatki wplata dodaj`."""
    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
            data_wplaty=date(2026, 2, 10),
            okres=okres,
            kwota=Decimal("1000.00"),
        )
    finally:
        conn.close()


@pokrywa_mutacje("zapisz_profil_ubezpieczonego")
def test_dodaj_osobe_wiersz_dziennik_i_pesel_poza_wynikiem(klient, konto, csrf_sesji, ustawienia):
    odp = _osoba(klient, csrf_sesji)
    assert odp.status_code == 200 and "Zapisano profil ubezpieczonego" in odp.text
    assert wiersze(ustawienia, "SELECT imie, nazwisko, rola, pesel FROM ubezpieczony") == [("Jan", "Testowy", "wlasciciel", PESEL)]
    assert liczba_dziennika(ustawienia, "ubezpieczony_zapisany") == 1
    assert PESEL not in odp.text
    # PESEL nie wchodzi do dziennika zdarzeń ani do wyniku zapisanego w web.db.
    assert wiersze(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE dane_po LIKE ?", (f"%{PESEL}%",)) == [(0,)]
    strona = klient.get(URL)
    assert PESEL not in strona.text
    #
    powtorka = _osoba(klient, csrf_sesji)
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert len(wiersze(ustawienia, "SELECT id FROM ubezpieczony")) == 1


def test_zly_pesel_nie_wraca_w_komunikacie_odmowy(klient, konto, csrf_sesji, ustawienia, web_db):
    odp = _osoba(klient, csrf_sesji, pesel="12345ABC")
    assert "komunikat-blad" in odp.text and "12345ABC" not in odp.text and "[PESEL]" in odp.text
    assert wiersze(ustawienia, "SELECT id FROM ubezpieczony") == []
    assert "12345ABC" not in str(web_db.execute("SELECT wynik FROM token_operacji").fetchall())


def test_zdublowany_pesel_to_odmowa_bez_drugiego_wiersza(klient, konto, csrf_sesji, ustawienia):
    _osoba(klient, csrf_sesji)
    odp = _osoba(klient, csrf_sesji, token=TOKEN + "2")
    assert "komunikat-blad" in odp.text
    assert len(wiersze(ustawienia, "SELECT id FROM ubezpieczony")) == 1


@pokrywa_mutacje("zapisz_okres_ubezpieczenia")
def test_dodaj_okres_zapisuje_okres_i_zakres(klient, konto, csrf_sesji, ustawienia):
    _osoba(klient, csrf_sesji)
    osoba = _id_osoby(ustawienia)
    odp = _okres(klient, csrf_sesji, osoba)
    assert "Zapisano okres ubezpieczenia" in odp.text
    assert wiersze(ustawienia, "SELECT ubezpieczony_id, obowiazuje_od, obowiazuje_do FROM okres_ubezpieczenia") == [
        (osoba, "2026-01-01", None)
    ]
    assert sorted(w[0] for w in wiersze(ustawienia, "SELECT skladka FROM zakres_skladek_okresu")) == ["emerytalne", "zdrowotne"]
    assert liczba_dziennika(ustawienia, "okres_ubezpieczenia_zapisany") == 1
    _okres(klient, csrf_sesji, osoba)  # ten sam token
    assert len(wiersze(ustawienia, "SELECT id FROM okres_ubezpieczenia")) == 1


def _wiersz_podstawy(html: str, miesiac_od: str) -> str:
    """Tekst wiersza tabeli podstaw, którego komórka „Miesiąc od” to `miesiac_od`, bez znaczników. Podpowiedź
    pola formularza ani nagłówek tabeli nie są wierszem, więc nie spełniają tej asercji."""
    for wiersz in re.findall(r"<tr>.*?</tr>", html, re.S):
        if f">{miesiac_od}</td>" in wiersz:
            return " ".join(re.sub(r"<[^>]+>", " ", wiersz).split())
    raise AssertionError(f"brak wiersza podstawy od {miesiac_od}")


def _podstawa(klient, csrf, osoba_id, token=TOKEN + "p", **zmiany):
    dane = {
        "csrf": csrf,
        "token_operacji": token,
        "ubezpieczony_id": str(osoba_id),
        "miesiac_od": "2026-07",
        "miesiac_do": "",
        "bez_konca": "1",
        "kwota": "4806,00",
    }
    return klient.post(f"{URL}/podstawa-etatu", data={**dane, **zmiany})


@pokrywa_mutacje("zapisz_podstawe_etatu")
def test_podstawa_z_etatu_zapisuje_okno_i_zamyka_poprzednie(klient, konto, csrf_sesji, ustawienia):
    _osoba(klient, csrf_sesji)
    osoba = _id_osoby(ustawienia)
    odp = _podstawa(klient, csrf_sesji, osoba)
    assert "Zapisano podstawę z etatu" in odp.text, odp.text
    odp = _podstawa(klient, csrf_sesji, osoba, token=TOKEN + "p2", miesiac_od="2027-01", kwota="4950,00")
    assert "Zapisano podstawę z etatu" in odp.text, odp.text
    assert wiersze(
        ustawienia, "SELECT miesiac_od, miesiac_do, kwota FROM podstawa_etatu ORDER BY miesiac_od"
    ) == [("2026-07", "2026-12", "4806.00"), ("2027-01", None, "4950.00")]
    assert liczba_dziennika(ustawienia, "podstawa_etatu_zapisana") == 2
    strona = klient.get(URL).text
    # Podpowiedź pola „Kwota za miesiąc” ma 4950,00 na stałe, więc sprawdza się cały wiersz tabeli, a nie tekst strony.
    wiersz_2027 = _wiersz_podstawy(strona, "2027-01")
    assert "nadal" in wiersz_2027 and "4950,00" in wiersz_2027
    wiersz_2026 = _wiersz_podstawy(strona, "2026-07")
    assert "2026-12" in wiersz_2026 and "4806,00" in wiersz_2026


def test_podstawa_z_etatu_z_miesiacem_konca_i_bez_konca_to_odmowa(klient, konto, csrf_sesji, ustawienia):
    """Miesiąc końca 2027-06 przy zaznaczonym „okno trwa” to odmowa bez wiersza. Wcześniej okno było
    zapisane bez końca, a wpisany miesiąc znikał po cichu."""
    _osoba(klient, csrf_sesji)
    odp = _podstawa(
        klient, csrf_sesji, _id_osoby(ustawienia), miesiac_od="2027-01", miesiac_do="2027-06", bez_konca="1"
    )
    assert "Odznacz jedno z dwóch" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT id FROM podstawa_etatu") == []


def test_podstawa_z_etatu_z_samym_miesiacem_konca_zapisuje_koniec(klient, konto, csrf_sesji, ustawienia):
    """C252#1: etat 2027-01 do 2027-06, pole „bez końca” nieruszone (odznaczone), kwota 5000,00.
    Zapisuje się okno z końcem 2027-06, a nie okno otwarte."""
    _osoba(klient, csrf_sesji)
    odp = _podstawa(
        klient, csrf_sesji, _id_osoby(ustawienia), miesiac_od="2027-01", miesiac_do="2027-06", bez_konca="", kwota="5000,00"
    )
    assert "Zapisano podstawę z etatu od 2027-01" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT miesiac_od, miesiac_do, kwota FROM podstawa_etatu") == [
        ("2027-01", "2027-06", "5000.00")
    ]


def test_okno_podstawy_z_etatu_nie_zaznacza_trwa_z_gory(klient, konto, csrf_sesji, ustawienia):
    """C252#1: „Okno trwa (bez końca)” nie jest zaznaczone z góry. Zaznaczone z góry psuje wpis miesiąca końca,
    który użytkownik wpisuje, nie ruszając pola. Przed poprawką strona miała `checked` i ten test był czerwony."""
    _osoba(klient, csrf_sesji)
    strona = klient.get(URL).text
    assert "/profile-ubezpieczeniowe/podstawa-etatu" in strona, "formularz podstawy z etatu nie jest na stronie"
    assert 'name="bez_konca" value="1" checked' not in strona


def test_podstawa_z_etatu_bez_konca_bez_zaznaczenia_to_odmowa(klient, konto, csrf_sesji, ustawienia):
    _osoba(klient, csrf_sesji)
    odp = _podstawa(klient, csrf_sesji, _id_osoby(ustawienia), bez_konca="", miesiac_do="")
    assert "Podaj miesiąc końca" in odp.text
    assert wiersze(ustawienia, "SELECT id FROM podstawa_etatu") == []


def test_data_konca_przy_bez_daty_konca_to_odmowa(klient, konto, csrf_sesji, ustawienia):
    """Data końca 2026-06-30 przy zaznaczonym „bez daty końca” to odmowa bez wiersza okresu."""
    _osoba(klient, csrf_sesji)
    odp = _okres(klient, csrf_sesji, _id_osoby(ustawienia), bez_konca="1", obowiazuje_do="2026-06-30")
    assert "Odznacz jedno z dwóch" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT id FROM okres_ubezpieczenia") == []


def test_pusta_data_konca_bez_zaznaczenia_to_odmowa(klient, konto, csrf_sesji, ustawienia):
    _osoba(klient, csrf_sesji)
    odp = _okres(klient, csrf_sesji, _id_osoby(ustawienia), bez_konca="", obowiazuje_do="")
    assert "Podaj datę końca" in odp.text
    assert wiersze(ustawienia, "SELECT id FROM okres_ubezpieczenia") == []


def test_okres_bez_zakresu_skladek_to_odmowa(klient, konto, csrf_sesji, ustawienia):
    _osoba(klient, csrf_sesji)
    odp = _okres(klient, csrf_sesji, _id_osoby(ustawienia), zakres_skladek=[])
    assert "przynajmniej jeden rodzaj składki" in odp.text
    assert wiersze(ustawienia, "SELECT id FROM okres_ubezpieczenia") == []


@pokrywa_mutacje("zapisz_ulge_skladkowa")
def test_dodaj_ulge_zapisuje_wiersz(klient, konto, csrf_sesji, ustawienia):
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia))
    okres = _id_okresu(ustawienia)
    odp = klient.post(
        f"{URL}/ulga",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "u",
            "okres_id": str(okres),
            "rodzaj": "ulga_na_start",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "2026-06-30",
            "podstawa_prawna": "art. 18 ust. 1 ustawy — Prawo przedsiębiorców",
            "byly_pracodawca": "nie",
        },
    )
    assert "Zapisano ulgę składkową" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT okres_ubezpieczenia_id, rodzaj, obowiazuje_do, byly_pracodawca FROM ulga_skladkowa") == [
        (okres, "ulga_na_start", "2026-06-30", 0)
    ]
    assert liczba_dziennika(ustawienia, "ulga_skladkowa_zapisana") == 1


@pokrywa_mutacje("usun_ulge_skladkowa")
def test_usun_ulge_usuwa_wiersz_i_zapisuje_dziennik(klient, konto, csrf_sesji, ustawienia):
    """C064#9 / C065#9: strona usuwa błędny wpis ulgi. Ulga od 1.01.2026 do 30.06.2026 nie pokrywa miesiąca rozliczonego,
    więc bez potwierdzenia korekty DRA zmiana nie jest potrzebna. Wiersz znika, dziennik ma jedno usunięcie."""
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia))
    okres = _id_okresu(ustawienia)
    klient.post(
        f"{URL}/ulga",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "u",
            "okres_id": str(okres),
            "rodzaj": "ulga_na_start",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "2026-06-30",
            "podstawa_prawna": "art. 18 ust. 1 ustawy — Prawo przedsiębiorców",
            "byly_pracodawca": "nie",
        },
    )
    ulga = wiersze(ustawienia, "SELECT id FROM ulga_skladkowa")[0][0]
    odp = klient.post(
        f"{URL}/ulga-usun",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "ud", "ulga_id": str(ulga)},
    )
    assert "Usunięto ulgę składkową" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT id FROM ulga_skladkowa") == []
    assert liczba_dziennika(ustawienia, "ulga_skladkowa_usunieta") == 1


def test_dodaj_ulge_bez_odpowiedzi_o_pracodawce_odmawia(klient, konto, csrf_sesji, ustawienia):
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia))
    okres = _id_okresu(ustawienia)
    odp = klient.post(
        f"{URL}/ulga",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "u",
            "okres_id": str(okres),
            "rodzaj": "ulga_na_start",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "2026-06-30",
            "podstawa_prawna": "art. 18 ust. 1 ustawy",
            "byly_pracodawca": "",
        },
    )
    assert "wymaga odpowiedzi" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT id FROM ulga_skladkowa") == []


def test_dodaj_ulge_dla_bylego_pracodawcy_odmawia(klient, konto, csrf_sesji, ustawienia):
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia))
    okres = _id_okresu(ustawienia)
    odp = klient.post(
        f"{URL}/ulga",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "u",
            "okres_id": str(okres),
            "rodzaj": "ulga_na_start",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "2026-06-30",
            "podstawa_prawna": "art. 18 ust. 1 ustawy",
            "byly_pracodawca": "tak",
        },
    )
    assert "nie przysługuje" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT id FROM ulga_skladkowa") == []


@pokrywa_mutacje("zapisz_ulge_skladkowa")
def test_wakacje_skladkowe_tylko_caly_miesiac(klient, konto, csrf_sesji, ustawienia):
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia))
    okres = _id_okresu(ustawienia)

    def zapis(token: str, od: str, do: str):
        return klient.post(
            f"{URL}/ulga",
            data={
                "csrf": csrf_sesji,
                "token_operacji": token,
                "okres_id": str(okres),
                "rodzaj": "wakacje_skladkowe",
                "obowiazuje_od": od,
                "obowiazuje_do": do,
                "podstawa_prawna": "art. 17a ustawy o systemie ubezpieczeń społecznych",
            },
        )

    odp = zapis(TOKEN + "w1", "2026-12-02", "2026-12-31")
    assert "jednego pełnego miesiąca" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT id FROM ulga_skladkowa") == []
    odp = zapis(TOKEN + "w2", "2026-12-01", "2026-12-31")
    assert "Zapisano ulgę składkową" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT rodzaj, obowiazuje_do FROM ulga_skladkowa") == [
        ("wakacje_skladkowe", "2026-12-31")
    ]


def test_widok_zgodny_z_adapterem_i_historia(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia))
    strona = klient.get(URL)
    profile = polecenia.pobierz_dane_profili_ubezpieczeniowych(
        ustawienia.cfg, baza_ksiegowa, kontekst=sesja_bazy.nowy_kontekst(ustawienia.cfg.firma_nip, zrodlo="test", powod="t")
    )
    osoba = profile[0]
    assert osoba.pesel_zamaskowany in strona.text
    assert osoba.okresy[0].kod_tytulu in strona.text
    historia = klient.get(f"{URL}/historia", params={"ubezpieczony_id": osoba.id})
    assert historia.status_code == 200 and "ubezpieczony_zapisany" in historia.text


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_ekran_tylko_na_torze_kpir(klient, konto, csrf_sesji, forma_prawna):
    assert klient.get(URL).status_code == (200 if forma_prawna == "jdg" else 404)
    if forma_prawna == "sp_zoo":
        assert _osoba(klient, csrf_sesji).status_code == 404


@pokrywa_mutacje("zapisz_skladke_reczna")
def test_skladka_reczna_za_pierwszy_miesiac_zapisuje_wiersz(
    klient, konto, csrf_sesji, ustawienia
):
    _osoba(klient, csrf_sesji)
    osoba = _id_osoby(ustawienia)
    okres = _okres(
        klient, csrf_sesji, osoba, kod_tytulu="05 90 00",
        obowiazuje_od="2026-07-14",
    )
    assert "Zapisano okres ubezpieczenia" in okres.text, okres.text
    # Podstawę Małego ZUS Plus wpisuje się na rok, nie w okresie (migracja 0251).
    mzp = klient.post(
        f"{URL}/mzp",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "z",
            "ubezpieczony_id": str(_id_osoby(ustawienia)),
            "rok": "2026",
            "kwota": "2465.76",
        },
    )
    assert "Zapisano podstawę Małego ZUS Plus na 2026 rok" in mzp.text, mzp.text
    # Mały ZUS Plus od połowy miesiąca to jedyna odmowa, za którą wpisuje się kwotę ręcznie.
    ulga = klient.post(
        f"{URL}/ulga",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "u",
            "okres_id": str(_id_okresu(ustawienia)),
            "rodzaj": "maly_zus_plus",
            "obowiazuje_od": "2026-07-14",
            "obowiazuje_do": "2026-12-31",
            "podstawa_prawna": "art. 18c ustawy o systemie ubezpieczeń społecznych",
        },
    )
    assert "Zapisano ulgę składkową" in ulga.text, ulga.text
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN + "r",
        "miesiac": "2026-07",
        "kwota": "1234,56",
    }
    # Pusta kwota to odmowa przed zapisem: ten sam token z poprawną kwotą ma się wykonać, a nie wrócić ze starą odmową.
    pusta = klient.post(f"{URL}/skladka-reczna", data={**dane, "kwota": ""})
    assert "Uzupełnij: suma składek" in pusta.text, pusta.text
    odp = klient.post(f"{URL}/skladka-reczna", data=dane)
    assert "Zapisano składki za 2026-07" in odp.text, odp.text
    assert wiersze(
        ustawienia, "SELECT ubezpieczony_id, miesiac, kwota FROM skladka_reczna_miesiaca"
    ) == [(osoba, "2026-07", "1234.56")]
    assert liczba_dziennika(ustawienia, "skladka_reczna_zapisana") == 1

    powtorka = klient.post(f"{URL}/skladka-reczna", data=dane)
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert len(wiersze(ustawienia, "SELECT id FROM skladka_reczna_miesiaca")) == 1


def _maly_zus_plus_od_polowy_lipca(klient, csrf_sesji, ustawienia) -> None:
    """Osoba z okresem Małego ZUS Plus od 14.07.2026, jak w teście składki ręcznej."""
    _osoba(klient, csrf_sesji)
    okres = _okres(klient, csrf_sesji, _id_osoby(ustawienia), kod_tytulu="05 90 00", obowiazuje_od="2026-07-14")
    assert "Zapisano okres ubezpieczenia" in okres.text, okres.text


def test_podstawa_mzp_ponowny_zapis_po_innej_kwocie_zostawia_pierwsza_kwote(klient, konto, csrf_sesji, ustawienia):
    """A, B, A z jednym tokenem. Trzeci zapis to nowy zapis, a nie powtórka wyniku B, więc w bazie zostaje A."""
    _maly_zus_plus_od_polowy_lipca(klient, csrf_sesji, ustawienia)
    osoba = _id_osoby(ustawienia)
    for kwota in ("2465.76", "2100.00", "2465.76"):
        odp = klient.post(
            f"{URL}/mzp",
            data={
                "csrf": csrf_sesji,
                "token_operacji": TOKEN + "m",
                "ubezpieczony_id": str(osoba),
                "rok": "2026",
                "kwota": kwota,
            },
        )
        assert "Zapisano podstawę Małego ZUS Plus na 2026 rok" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT ubezpieczony_id, rok, kwota FROM podstawa_mzp_roku") == [(osoba, 2026, "2465.76")]


def test_skladka_reczna_ponowny_zapis_po_innej_kwocie_zostawia_pierwsza_kwote(klient, konto, csrf_sesji, ustawienia):
    """A, B, A z jednym tokenem. Składki za miesiąc w bazie zostają z kwotą A, a wiersz jest jeden."""
    _maly_zus_plus_od_polowy_lipca(klient, csrf_sesji, ustawienia)
    osoba = _id_osoby(ustawienia)
    mzp = klient.post(
        f"{URL}/mzp",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "z", "ubezpieczony_id": str(osoba), "rok": "2026", "kwota": "2465.76"},
    )
    assert "Zapisano podstawę Małego ZUS Plus na 2026 rok" in mzp.text, mzp.text
    ulga = klient.post(
        f"{URL}/ulga",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "u",
            "okres_id": str(_id_okresu(ustawienia)),
            "rodzaj": "maly_zus_plus",
            "obowiazuje_od": "2026-07-14",
            "obowiazuje_do": "2026-12-31",
            "podstawa_prawna": "art. 18c ustawy o systemie ubezpieczeń społecznych",
        },
    )
    assert "Zapisano ulgę składkową" in ulga.text, ulga.text
    for kwota in ("1234,56", "1500,00", "1234,56"):
        odp = klient.post(
            f"{URL}/skladka-reczna",
            data={"csrf": csrf_sesji, "token_operacji": TOKEN + "r", "miesiac": "2026-07", "kwota": kwota},
        )
        assert "Zapisano składki za 2026-07" in odp.text, odp.text
    assert wiersze(
        ustawienia, "SELECT ubezpieczony_id, miesiac, kwota FROM skladka_reczna_miesiaca"
    ) == [(osoba, "2026-07", "1234.56")]


def test_podstawa_okresu_ponowny_zapis_po_innej_kwocie_zostawia_pierwsza_kwote(klient, konto, csrf_sesji, ustawienia):
    """A, B, A z jednym tokenem. Podstawa okresu w bazie zostaje z kwotą A."""
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia), podstawa_deklarowana="5652.00")
    for podstawa in ("6019.80", "6100.00", "6019.80"):
        odp = klient.post(
            f"{URL}/okres-podstawa",
            data={
                "csrf": csrf_sesji,
                "token_operacji": TOKEN + "p",
                "okres_id": str(_id_okresu(ustawienia)),
                "podstawa_deklarowana": podstawa,
            },
        )
        assert "Poprawiono podstawę okresu" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT podstawa_deklarowana FROM okres_ubezpieczenia") == [("6019.80",)]


def test_pracownik_ma_etykiete_osoby_zglaszanej_przez_platnika(klient, konto, csrf_sesji):
    """Rola „pracownik" kryje każdą osobę zgłaszaną przez płatnika
    (pracownika, zleceniobiorcę, członka zarządu z powołaniem): rodzaj
    stosunku niesie `umowa_placowa.rodzaj`, nie rola. Etykieta w nagłówku
    osoby i w formularzu musi mówić o zgłaszanej osobie, nie „Pracownik"."""
    _osoba(klient, csrf_sesji, rola="pracownik")

    odp = klient.get(URL)
    assert odp.status_code == 200
    assert "440514••••• · Osoba zgłaszana przez płatnika · aktywny" in odp.text
    assert "<span>Osoba zgłaszana przez płatnika</span>" in odp.text
    assert "<span>Pracownik</span>" not in odp.text


def test_rola_osoby_bez_wyboru_nie_jest_zaznaczona_z_gory(klient, konto, csrf_sesji):
    """C252#2: przełącznik roli nie zaznacza pierwszej opcji sam. Zaznaczona „Właściciel” przy dodawaniu
    zleceniobiorcy zakłada drugiego właściciela i psuje DRA, więc wybór musi być świadomy."""
    radia = re.findall(r'<input type="radio" name="rola"[^>]*>', klient.get(URL).text)
    assert len(radia) >= 2
    assert not any(" checked" in radio for radio in radia)


@pokrywa_mutacje("dezaktywuj_osobe_ubezpieczenia")
def test_dezaktywuj_osobe_bez_okresu_zapisuje_aktywny_zero(klient, konto, csrf_sesji, ustawienia):
    """C252#2: osoba bez okresu przestaje być aktywna; formularz jest na stronie, a drugie wysłanie odmawia."""
    _osoba(klient, csrf_sesji)
    osoba = _id_osoby(ustawienia)
    assert "/profile-ubezpieczeniowe/osoba-dezaktywuj" in klient.get(URL).text
    odp = klient.post(
        f"{URL}/osoba-dezaktywuj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "d1", "ubezpieczony_id": str(osoba)},
    )
    assert "Dezaktywowano osobę" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT aktywny FROM ubezpieczony") == [(0,)]
    assert liczba_dziennika(ustawienia, "ubezpieczony_dezaktywowany") == 1


@pokrywa_mutacje("dezaktywuj_osobe_ubezpieczenia")
def test_dezaktywuj_osobe_z_trwajacym_okresem_to_odmowa(klient, konto, csrf_sesji, ustawienia):
    """C252#2: okres bez daty końca trwa, więc dezaktywacja odmawia z komunikatem i osoba zostaje aktywna."""
    _osoba(klient, csrf_sesji)
    osoba = _id_osoby(ustawienia)
    _okres(klient, csrf_sesji, osoba)
    odp = klient.post(
        f"{URL}/osoba-dezaktywuj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "d2", "ubezpieczony_id": str(osoba)},
    )
    assert "Najpierw" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT aktywny FROM ubezpieczony") == [(1,)]


@pokrywa_mutacje("zamknij_okres_ubezpieczenia")
def test_zamknij_okres_zapisuje_date_konca_i_dziennik(klient, konto, csrf_sesji, ustawienia):
    """C067#1: okres, który trwa, da się zamknąć (ustanie obowiązku), a drugie zamknięcie to odmowa."""
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia))
    okres_id = _id_okresu(ustawienia)
    dane = {"csrf": csrf_sesji, "okres_id": str(okres_id), "obowiazuje_do": "2026-06-30"}
    odp = klient.post(f"{URL}/okres-zamknij", data={**dane, "token_operacji": TOKEN + "z"})
    assert "Ustawiono koniec okresu ubezpieczenia" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT obowiazuje_do FROM okres_ubezpieczenia") == [("2026-06-30",)]
    assert liczba_dziennika(ustawienia, "okres_ubezpieczenia_zamkniety") == 1
    drugi = klient.post(f"{URL}/okres-zamknij", data={**dane, "token_operacji": TOKEN + "z2"})
    assert "komunikat-blad" in drugi.text
    assert wiersze(ustawienia, "SELECT obowiazuje_do FROM okres_ubezpieczenia") == [("2026-06-30",)]


@pokrywa_mutacje("popraw_podstawe_okresu")
def test_popraw_podstawy_odmawia_na_stronie_gdy_okres_ma_oplacony_miesiac(klient, konto, csrf_sesji, ustawienia):
    """F04-1 / F04-2: okres z wpłatą za styczeń nie przyjmuje poprawy wstecz. Strona pokazuje tę samą odmowę
    co CLI i okno: bez potwierdzenia korekty DRA za styczeń. Podstawa zostaje 5652.00."""
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia), podstawa_deklarowana="5652.00")
    okres_id = _id_okresu(ustawienia)
    _wplata_skladki(ustawienia, "2026-01")
    odp = klient.post(
        f"{URL}/okres-podstawa",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "pr", "okres_id": str(okres_id), "podstawa_deklarowana": "6019.80"},
    )
    assert "komunikat-blad" in odp.text and "rozliczone miesiące 2026-01" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT podstawa_deklarowana FROM okres_ubezpieczenia") == [("5652.00",)]
    assert liczba_dziennika(ustawienia, "okres_ubezpieczenia_podstawa") == 0


@pokrywa_mutacje("popraw_podstawe_okresu")
def test_popraw_podstawy_z_potwierdzeniem_korekty_przechodzi_i_wymienia_miesiace(klient, konto, csrf_sesji, ustawienia):
    """F04-1: z zaznaczonym potwierdzeniem korekty DRA poprawa przechodzi, a komunikat na stronie wymienia
    miesiąc do korekty. Podstawa zapisana, dziennik ma jedną zmianę."""
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia), podstawa_deklarowana="5652.00")
    okres_id = _id_okresu(ustawienia)
    _wplata_skladki(ustawienia, "2026-01")
    odp = klient.post(
        f"{URL}/okres-podstawa",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "pk",
            "okres_id": str(okres_id),
            "podstawa_deklarowana": "6019.80",
            "potwierdzam_korekte_dra": "1",
        },
    )
    assert "Poprawiono podstawę okresu" in odp.text and "Za miesiące 2026-01 trzeba złożyć korektę DRA" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT podstawa_deklarowana FROM okres_ubezpieczenia") == [("6019.80",)]
    assert liczba_dziennika(ustawienia, "okres_ubezpieczenia_podstawa") == 1


@pokrywa_mutacje("popraw_podstawe_okresu")
def test_pusta_podstawa_bez_zaznaczenia_odmawia_i_nie_kasuje_deklaracji(klient, konto, csrf_sesji, ustawienia):
    """Puste pole podstawy bez zaznaczenia „Usuń zadeklarowaną podstawę” to odmowa, a zadeklarowana podstawa 5652.00
    zostaje. Zaznaczenie z wpisaną kwotą też odmawia, bo program nie wybiera, którą wartość zapisać."""
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia), podstawa_deklarowana="5652.00")
    okres_id = _id_okresu(ustawienia)
    dane = {"csrf": csrf_sesji, "okres_id": str(okres_id)}
    pusta = klient.post(f"{URL}/okres-podstawa", data={**dane, "token_operacji": TOKEN + "pu", "podstawa_deklarowana": ""})
    assert "komunikat-blad" in pusta.text and "Usuń zadeklarowaną podstawę" in pusta.text, pusta.text
    dwie = klient.post(
        f"{URL}/okres-podstawa",
        data={**dane, "token_operacji": TOKEN + "pd", "podstawa_deklarowana": "6019.80", "usun_podstawe": "1"},
    )
    assert "komunikat-blad" in dwie.text, dwie.text
    assert "Zaznaczono usunięcie podstawy, a pole podstawy nie jest puste" in dwie.text, dwie.text
    assert wiersze(ustawienia, "SELECT podstawa_deklarowana FROM okres_ubezpieczenia") == [("5652.00",)]
    assert liczba_dziennika(ustawienia, "okres_ubezpieczenia_podstawa") == 0


@pokrywa_mutacje("popraw_podstawe_okresu")
def test_zaznaczone_usuniecie_podstawy_zapisuje_brak_deklaracji(klient, konto, csrf_sesji, ustawienia):
    """Z zaznaczeniem „Usuń zadeklarowaną podstawę” pusta podstawa kasuje deklarację: kolumna jest pusta (NULL),
    a dziennik ma jedną zmianę."""
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia), podstawa_deklarowana="5652.00")
    okres_id = _id_okresu(ustawienia)
    odp = klient.post(
        f"{URL}/okres-podstawa",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "ps", "okres_id": str(okres_id), "podstawa_deklarowana": "", "usun_podstawe": "1"},
    )
    assert "Poprawiono podstawę okresu" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT podstawa_deklarowana FROM okres_ubezpieczenia") == [(None,)]
    assert liczba_dziennika(ustawienia, "okres_ubezpieczenia_podstawa") == 1


@pokrywa_mutacje("popraw_podstawe_okresu")
def test_popraw_podstawe_okresu_zapisuje_kwote_i_odmawia_dla_mzp(klient, konto, csrf_sesji, ustawienia):
    """C067#1: podstawa okresu da się poprawić; dla Małego ZUS Plus odmowa, bo jest na rok."""
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia), podstawa_deklarowana="5652.00")
    okres_id = _id_okresu(ustawienia)
    odp = klient.post(
        f"{URL}/okres-podstawa",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "p", "okres_id": str(okres_id), "podstawa_deklarowana": "6019.80"},
    )
    assert "Poprawiono podstawę okresu" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT podstawa_deklarowana FROM okres_ubezpieczenia") == [("6019.80",)]
    assert liczba_dziennika(ustawienia, "okres_ubezpieczenia_podstawa") == 1

    # Pierwszy okres trwa bez końca, więc zamyka się go przed okresem Małego ZUS Plus od 2027 (inaczej nakładanie).
    zamkniecie = klient.post(
        f"{URL}/okres-zamknij",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "x", "okres_id": str(okres_id), "obowiazuje_do": "2026-12-31"},
    )
    assert "Ustawiono koniec okresu ubezpieczenia" in zamkniecie.text, zamkniecie.text
    _okres(klient, csrf_sesji, _id_osoby(ustawienia), token=TOKEN + "o2", kod_tytulu="05 90 00", obowiazuje_od="2027-01-01", bez_konca="1", obowiazuje_do="")
    okres_mzp = wiersze(ustawienia, "SELECT id FROM okres_ubezpieczenia WHERE kod_tytulu = '059000'")
    assert okres_mzp, "okres Małego ZUS Plus nie zapisany"
    odmowa = klient.post(
        f"{URL}/okres-podstawa",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "p2", "okres_id": str(okres_mzp[0][0]), "podstawa_deklarowana": "4000.00"},
    )
    assert "komunikat-blad" in odmowa.text and "mzp-zapisz" in odmowa.text


@pokrywa_mutacje("zapisz_podstawe_mzp")
def test_podstawa_mzp_na_rok_zapisuje_wiersz_i_dziennik(klient, konto, csrf_sesji, ustawienia):
    """C064#2 / C065#2: podstawa Małego ZUS Plus jest na rok i ma wpis w bazie, a ponowny zapis poprawia kwotę."""
    _osoba(klient, csrf_sesji)
    osoba = _id_osoby(ustawienia)
    dane = {"csrf": csrf_sesji, "ubezpieczony_id": str(osoba), "rok": "2027", "kwota": "4000.00"}
    # Pusta kwota to odmowa przed zapisem: poprawiona kwota tym samym tokenem zapisuje podstawę.
    pusta = klient.post(f"{URL}/mzp", data={**dane, "kwota": "", "token_operacji": TOKEN + "m"})
    assert "Uzupełnij: podstawa na rok" in pusta.text, pusta.text
    odp = klient.post(f"{URL}/mzp", data={**dane, "token_operacji": TOKEN + "m"})
    assert "Zapisano podstawę Małego ZUS Plus na 2027 rok" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT ubezpieczony_id, rok, kwota FROM podstawa_mzp_roku") == [(osoba, 2027, "4000.00")]
    assert liczba_dziennika(ustawienia, "podstawa_mzp_zapisana") == 1
    poprawka = klient.post(f"{URL}/mzp", data={**dane, "kwota": "4100.00", "token_operacji": TOKEN + "m2"})
    assert "Zapisano podstawę" in poprawka.text
    assert wiersze(ustawienia, "SELECT kwota FROM podstawa_mzp_roku") == [("4100.00",)]


def _token_oob(html: str, id_pola: str) -> str | None:
    """Token, który odpowiedź podmienia w formularzu przez `hx-swap-oob` (pole o `id_pola`)."""
    trafienie = re.search(rf'id="{re.escape(id_pola)}"[^>]*value="([^"]+)"', html)
    return trafienie.group(1) if trafienie else None


def test_podstawa_deklarowana_widac_w_tabeli_okresow(klient, konto, csrf_sesji, ustawienia):
    """C114#4: podstawa deklarowana okresu jest w kolumnie tabeli. Kwota zapisana w bazie kropką (7341.25)
    wraca z przecinkiem. Przed poprawką kolumny nie było, a po zapisie nie widać jej nigdzie na stronie."""
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia), podstawa_deklarowana="7341.25")
    strona = klient.get(URL).text
    assert '<th scope="col">Podstawa deklarowana</th>' in strona
    assert '<td data-label="Podstawa deklarowana">7341,25</td>' in strona


def test_okres_bez_podstawy_deklarowanej_pokazuje_bez_deklaracji(klient, konto, csrf_sesji, ustawienia):
    """C114#4: okres bez deklaracji mówi to wprost, a nie pustym polem, które wygląda na nie wczytane."""
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia))
    assert '<td data-label="Podstawa deklarowana">bez deklaracji</td>' in klient.get(URL).text


def test_odmowa_nie_odnawia_tokenu_i_poprawione_wysylanie_sie_wykonuje(klient, konto, csrf_sesji, ustawienia):
    """C245#9 i C252#4: brak daty końca to odmowa bez zapisu. Odmowa domeny zwalnia token (`odmowa_zwalnia_token`),
    więc poprawione wysłanie tym samym tokenem (bez końca) zapisuje okres. Odpowiedź nie oddaje nowego tokenu.
    Ręcznie: jeden okres od 2026-01-01 bez końca, `obowiazuje_do` IS NULL."""
    _osoba(klient, csrf_sesji)
    osoba = _id_osoby(ustawienia)
    odmowa = _okres(klient, csrf_sesji, osoba, bez_konca="", obowiazuje_do="")
    assert "Podaj datę końca" in odmowa.text, odmowa.text
    assert wiersze(ustawienia, "SELECT id FROM okres_ubezpieczenia") == []
    assert _token_oob(odmowa.text, "tok-wynik-okres") is None
    poprawka = _okres(klient, csrf_sesji, osoba, token=TOKEN + "o", bez_konca="1", obowiazuje_do="")
    assert "Zapisano okres ubezpieczenia" in poprawka.text, poprawka.text
    assert wiersze(ustawienia, "SELECT obowiazuje_do FROM okres_ubezpieczenia") == [(None,)]


def test_po_zapisie_formularz_zostaje_przy_tokenie_a_druga_osoba_sie_zapisuje(klient, konto, csrf_sesji, ustawienia):
    """C252#4: po udanym zapisie odpowiedź nie oddaje nowego tokenu. Ten sam formularz z innymi danymi (Ewa Druga,
    inny PESEL) to nowy zapis, a nie wynik pierwszego (skrót danych w kluczu operacji)."""
    odpowiedz = _osoba(klient, csrf_sesji)
    assert _token_oob(odpowiedz.text, "tok-wynik-osoba") is None
    # Druga osoba nie jest właścicielem: drugi aktywny właściciel odmawia już przy dodaniu.
    druga = _osoba(klient, csrf_sesji, imie="Ewa", nazwisko="Druga", pesel="87010112349", rola="pracownik")
    assert "Zapisano profil ubezpieczonego" in druga.text, druga.text
    assert len(wiersze(ustawienia, "SELECT id FROM ubezpieczony")) == 2


def test_pola_poczatku_okresu_i_ulgi_na_stronie_sa_puste(klient, konto, csrf_sesji, ustawienia):
    """Pole „Obowiązuje od” okresu i ulgi startuje bez wartości: strona nie podstawia dzisiejszej daty,
    którą da się zapisać bez patrzenia. Pole jest wymagane, więc pusta wartość nie wysyła zapisu."""
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia))

    strona = klient.get(URL).text

    dla_okresu = re.search(r'id="okres-obowiazuje_od"[^>]*value="([^"]*)"', strona)
    dla_ulgi = re.search(r'id="ulga-obowiazuje_od"[^>]*value="([^"]*)"', strona)
    assert dla_okresu is not None and dla_okresu.group(1) == ""
    assert dla_ulgi is not None and dla_ulgi.group(1) == ""


def test_w_toku_nie_odnawia_tokenu(klient, konto, csrf_sesji, ustawienia, web_db):
    """Trwająca operacja (`w_toku`) nie dostaje nowego tokenu: wysłanie z nowym tokenem wykonałoby ją drugi raz."""
    klucz = f"ubezpieczony_dodaj:{TOKEN}w"
    magazyn.zarezerwuj_token(web_db, klucz, klucz)
    odpowiedz = _osoba(klient, csrf_sesji, token=TOKEN + "w")
    assert odpowiedz.status_code == 409, odpowiedz.text
    assert _token_oob(odpowiedz.text, "tok-wynik-osoba") is None
    assert wiersze(ustawienia, "SELECT id FROM ubezpieczony") == []


def test_historia_osoby_pokazuje_okresy_ulgi_i_podstawy(klient, konto, csrf_sesji, ustawienia):
    """C114#5: „Pokaż pełną historię” pokazuje zapisy osoby, nie tylko jej założenie: okres, ulgę (także
    usuniętą), podstawę z etatu i podstawę Małego ZUS Plus. Drugiej osoby zapisy nie wchodzą do historii.
    Przed poprawką w historii było tylko `ubezpieczony_zapisany`."""
    _osoba(klient, csrf_sesji)
    osoba = _id_osoby(ustawienia)
    _okres(klient, csrf_sesji, osoba, obowiazuje_do="2026-12-31", bez_konca="")
    okres_id = _id_okresu(ustawienia)
    ulga = klient.post(
        f"{URL}/ulga",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "u",
            "okres_id": str(okres_id),
            "rodzaj": "maly_zus_plus",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "2026-12-31",
            "bez_konca": "",
            "podstawa_prawna": "art. 18c ustawy o systemie ubezpieczeń",
        },
    )
    assert "Zapisano ulgę składkową" in ulga.text, ulga.text
    ulga_id = wiersze(ustawienia, "SELECT id FROM ulga_skladkowa")[0][0]
    usuniecie = klient.post(f"{URL}/ulga-usun", data={"csrf": csrf_sesji, "token_operacji": TOKEN + "x", "ulga_id": str(ulga_id)})
    assert "Usunięto ulgę" in usuniecie.text, usuniecie.text
    assert _podstawa(klient, csrf_sesji, osoba, token=TOKEN + "p").status_code == 200
    klient.post(
        f"{URL}/mzp",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "m", "ubezpieczony_id": str(osoba), "rok": "2027", "kwota": "4000.00"},
    )
    _osoba(klient, csrf_sesji, token=TOKEN + "o3", imie="Ewa", nazwisko="Druga", pesel="87010112349", rola="pracownik")
    druga = wiersze(ustawienia, "SELECT id FROM ubezpieczony WHERE imie = 'Ewa'")[0][0]
    _okres(klient, csrf_sesji, druga, token=TOKEN + "o4")

    historia = klient.get(f"{URL}/historia?ubezpieczony_id={osoba}").text
    assert historia.count("ubezpieczony_zapisany") == 1
    assert historia.count("okres_ubezpieczenia_zapisany") == 1, historia
    assert historia.count("ulga_skladkowa_zapisana") == 1
    assert historia.count("ulga_skladkowa_usunieta") == 1
    assert historia.count("podstawa_etatu_zapisana") == 1
    assert historia.count("podstawa_mzp_zapisana") == 1


def test_sekcja_usuwania_ulgi_pojawia_sie_dopiero_gdy_ulga_istnieje(klient, konto, csrf_sesji, ustawienia):
    """Bez ulg formularz „Usuń ulgę” nie ma czego wybrać, więc sekcji nie ma w ogóle (wybór z samą pustą
    opcją przy kliknięciu wysyłał formularz bez `ulga_id` i kończył się błędem 422). Po dodaniu ulgi sekcja jest."""
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia))
    okres = _id_okresu(ustawienia)
    strona_bez_ulg = klient.get(URL)
    assert strona_bez_ulg.status_code == 200
    assert "Usuń błędnie zapisaną ulgę" not in strona_bez_ulg.text
    assert 'name="ulga_id"' not in strona_bez_ulg.text
    dodanie = klient.post(
        f"{URL}/ulga",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "u",
            "okres_id": str(okres),
            "rodzaj": "ulga_na_start",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "2026-06-30",
            "podstawa_prawna": "art. 18 ust. 1 ustawy — Prawo przedsiębiorców",
            "byly_pracodawca": "nie",
        },
    )
    assert "Zapisano ulgę składkową" in dodanie.text, dodanie.text
    strona_z_ulga = klient.get(URL).text
    assert "Usuń błędnie zapisaną ulgę" in strona_z_ulga
    assert 'name="ulga_id"' in strona_z_ulga


def test_strona_pokazuje_ulge_i_usuwa_ja_z_bazy(klient, konto, csrf_sesji, ustawienia):
    """Strona z ulgą w tabeli: lista „Usuń ulgę" niesie numer każdej ulgi (`UlgaSkladkowa.id`).
    Bez numeru w widoku GET profili rzuca AttributeError, więc strona się nie wyświetla i ulga
    nie da się usunąć."""
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia))
    okres = _id_okresu(ustawienia)
    dodanie = klient.post(
        f"{URL}/ulga",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "u",
            "okres_id": str(okres),
            "rodzaj": "ulga_na_start",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "2026-06-30",
            "podstawa_prawna": "art. 18 ust. 1 ustawy — Prawo przedsiębiorców",
            "byly_pracodawca": "nie",
        },
    )
    assert "Zapisano ulgę składkową" in dodanie.text, dodanie.text
    ulga = wiersze(ustawienia, "SELECT id FROM ulga_skladkowa")[0][0]

    strona = klient.get(URL)
    assert strona.status_code == 200
    assert f"nr {ulga}: ulga_na_start, od 2026-01-01, do 2026-06-30" in strona.text

    odp = klient.post(
        f"{URL}/ulga-usun",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "ud", "ulga_id": str(ulga)},
    )
    assert "Usunięto ulgę składkową" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT id FROM ulga_skladkowa") == []
    assert liczba_dziennika(ustawienia, "ulga_skladkowa_usunieta") == 1
    assert f"nr {ulga}: ulga_na_start" not in klient.get(URL).text


@pokrywa_mutacje("zamknij_podstawe_etatu")
def test_zamknij_podstawe_etatu_zapisuje_koniec_okna_i_dziennik(klient, konto, csrf_sesji, ustawienia):
    """Okno podstawy z etatu bez końca dostaje ostatni miesiąc 2026-06 z formularza strony: wiersz w bazie i
    wpis w dzienniku. Drugie zamknięcie tego samego okna odmawia, bo nie ma już otwartego okna."""
    _osoba(klient, csrf_sesji)
    osoba = _id_osoby(ustawienia)
    klient.post(
        f"{URL}/podstawa-etatu",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN + "p1", "ubezpieczony_id": str(osoba),
            "miesiac_od": "2026-01", "kwota": "4806,00", "bez_konca": "1",
        },
    )

    odp = klient.post(
        f"{URL}/podstawa-etatu-zamknij",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN + "z1", "ubezpieczony_id": str(osoba),
            "miesiac_do": "2026-06",
        },
    )
    assert "Zamknięto podstawę z etatu" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT miesiac_do FROM podstawa_etatu") == [("2026-06",)]
    assert liczba_dziennika(ustawienia, "podstawa_etatu_zamknieta") == 1

    drugi = klient.post(
        f"{URL}/podstawa-etatu-zamknij",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN + "z2", "ubezpieczony_id": str(osoba),
            "miesiac_do": "2026-07",
        },
    )
    assert "nie ma otwartej podstawy" in drugi.text, drugi.text
    assert liczba_dziennika(ustawienia, "podstawa_etatu_zamknieta") == 1


@pokrywa_mutacje("zamknij_podstawe_etatu")
def test_zamknij_podstawe_etatu_bez_potwierdzenia_odmawia_a_z_potwierdzeniem_zapisuje(
    klient, konto, csrf_sesji, ustawienia
):
    """Okno od 2026-01 i składka za 2026-06, czyli miesiąc po końcu okna zamykanego na 2026-05. Bez zaznaczonego
    potwierdzenia korekty DRA strona odmawia, okno zostaje otwarte, dziennik pusty. Z zaznaczeniem zamknięcie przechodzi,
    komunikat wymienia miesiąc do korekty DRA, a dziennik ma jeden wpis z tym miesiącem."""
    _osoba(klient, csrf_sesji)
    osoba = _id_osoby(ustawienia)
    klient.post(
        f"{URL}/podstawa-etatu",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN + "p2", "ubezpieczony_id": str(osoba),
            "miesiac_od": "2026-01", "bez_konca": "1", "kwota": "4806,00",
        },
    )
    _wplata_skladki(ustawienia, "2026-06")

    odmowa = klient.post(
        f"{URL}/podstawa-etatu-zamknij",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN + "z3", "ubezpieczony_id": str(osoba),
            "miesiac_do": "2026-05",
        },
    )
    assert "potwierdzenia korekty DRA" in odmowa.text, odmowa.text
    assert wiersze(ustawienia, "SELECT miesiac_do FROM podstawa_etatu") == [(None,)]
    assert liczba_dziennika(ustawienia, "podstawa_etatu_zamknieta") == 0

    odp = klient.post(
        f"{URL}/podstawa-etatu-zamknij",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN + "z4", "ubezpieczony_id": str(osoba),
            "miesiac_do": "2026-05", "potwierdzam_korekte_dra": "1",
        },
    )
    assert "Zamknięto podstawę z etatu" in odp.text and "Za miesiące 2026-06 trzeba złożyć korektę DRA" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT miesiac_do FROM podstawa_etatu") == [("2026-05",)]
    assert liczba_dziennika(ustawienia, "podstawa_etatu_zamknieta") == 1


@pokrywa_mutacje("przywroc_osobe_ubezpieczenia")
def test_przywroc_osobe_wraca_do_aktywnych_i_zapisuje_dziennik(klient, konto, csrf_sesji, ustawienia):
    """Osoba dezaktywowana wraca z formularza strony: wiersz `aktywny = 1` i wpis w dzienniku. Przywrócenie osoby,
    która już jest aktywna, odmawia i nie dopisuje wpisu."""
    _osoba(klient, csrf_sesji)
    osoba = _id_osoby(ustawienia)
    klient.post(
        f"{URL}/osoba-dezaktywuj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "d3", "ubezpieczony_id": str(osoba)},
    )
    assert wiersze(ustawienia, "SELECT aktywny FROM ubezpieczony") == [(0,)]

    odp = klient.post(
        f"{URL}/osoba-przywroc",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "pr1", "ubezpieczony_id": str(osoba)},
    )
    assert "Przywrócono osobę" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT aktywny FROM ubezpieczony") == [(1,)]
    assert liczba_dziennika(ustawienia, "ubezpieczony_przywrocony") == 1

    drugi = klient.post(
        f"{URL}/osoba-przywroc",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "pr2", "ubezpieczony_id": str(osoba)},
    )
    assert "jest już aktywna" in drugi.text, drugi.text
    assert liczba_dziennika(ustawienia, "ubezpieczony_przywrocony") == 1


def test_odmowa_bez_imienia_zwalnia_token_i_poprawiony_profil_sie_zapisuje(klient, konto, csrf_sesji, ustawienia):
    token = TOKEN + "zi"
    odmowa = _osoba(klient, csrf_sesji, token=token, imie="")
    assert "Uzupełnij: imię" in odmowa.text, odmowa.text
    assert wiersze(ustawienia, "SELECT id FROM ubezpieczony") == []
    poprawka = _osoba(klient, csrf_sesji, token=token)
    assert "Zapisano profil ubezpieczonego" in poprawka.text, poprawka.text
    assert len(wiersze(ustawienia, "SELECT id FROM ubezpieczony")) == 1


@pytest.mark.parametrize(("imie", "pesel", "rola", "zapisow", "komunikat"), [
    # Druga osoba jako pracownik: drugi właściciel odmawia już przy dodaniu.
    ("Ewa", "87010112349", "pracownik", 2, "Zapisano profil ubezpieczonego"),
    ("Jan", PESEL, "wlasciciel", 1, "nic nie zapisano drugi raz"),
])
def test_skrot_danych_profilu_inne_dane_to_zapis_a_te_same_to_powtorka(
    klient, konto, csrf_sesji, ustawienia, imie, pesel, rola, zapisow, komunikat
):
    _osoba(klient, csrf_sesji, token=TOKEN + "sk")
    drugi = _osoba(klient, csrf_sesji, token=TOKEN + "sk", imie=imie, pesel=pesel, rola=rola)
    assert komunikat in drugi.text, drugi.text
    assert len(wiersze(ustawienia, "SELECT id FROM ubezpieczony")) == zapisow


def test_przywrocenie_aktywnej_osoby_zwalnia_token_i_po_dezaktywacji_sie_wykonuje(
    klient, konto, csrf_sesji, ustawienia
):
    _osoba(klient, csrf_sesji)
    osoba = _id_osoby(ustawienia)
    token = TOKEN + "pz"
    odmowa = klient.post(f"{URL}/osoba-przywroc", data={"csrf": csrf_sesji, "token_operacji": token, "ubezpieczony_id": str(osoba)})
    assert "jest już aktywna" in odmowa.text, odmowa.text
    klient.post(f"{URL}/osoba-dezaktywuj", data={"csrf": csrf_sesji, "token_operacji": TOKEN + "pd", "ubezpieczony_id": str(osoba)})
    odp = klient.post(f"{URL}/osoba-przywroc", data={"csrf": csrf_sesji, "token_operacji": token, "ubezpieczony_id": str(osoba)})
    assert "Przywrócono osobę" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT aktywny FROM ubezpieczony") == [(1,)]


def test_dezaktywacja_z_otwartym_okresem_zwalnia_token_i_po_zamknieciu_sie_wykonuje(
    klient, konto, csrf_sesji, ustawienia
):
    _osoba(klient, csrf_sesji)
    osoba = _id_osoby(ustawienia)
    _okres(klient, csrf_sesji, osoba)
    token = TOKEN + "dz"
    dane = {"csrf": csrf_sesji, "token_operacji": token, "ubezpieczony_id": str(osoba)}
    klient.post(f"{URL}/osoba-dezaktywuj", data=dane)
    assert wiersze(ustawienia, "SELECT aktywny FROM ubezpieczony") == [(1,)]
    klient.post(f"{URL}/okres-zamknij", data={"csrf": csrf_sesji, "token_operacji": TOKEN + "zo", "okres_id": str(_id_okresu(ustawienia)), "obowiazuje_do": "2026-06-30"})
    assert wiersze(ustawienia, "SELECT obowiazuje_do FROM okres_ubezpieczenia") == [("2026-06-30",)]
    odp = klient.post(f"{URL}/osoba-dezaktywuj", data=dane)
    assert "Dezaktywowano osobę" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT aktywny FROM ubezpieczony") == [(0,)]


def test_podstawa_z_etatu_bez_kwoty_zwalnia_token_i_poprawka_zapisuje_okno(klient, konto, csrf_sesji, ustawienia):
    _osoba(klient, csrf_sesji)
    osoba = _id_osoby(ustawienia)
    token = TOKEN + "pk"
    odmowa = _podstawa(klient, csrf_sesji, osoba, token=token, kwota="")
    assert "Uzupełnij: kwota" in odmowa.text, odmowa.text
    odp = _podstawa(klient, csrf_sesji, osoba, token=token)
    assert "Zapisano podstawę z etatu" in odp.text, odp.text
    assert len(wiersze(ustawienia, "SELECT id FROM podstawa_etatu")) == 1


def test_ulga_bez_podstawy_prawnej_zwalnia_token_i_poprawiona_ulga_sie_zapisuje(klient, konto, csrf_sesji, ustawienia):
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia), obowiazuje_do="2026-12-31", bez_konca="")
    token = TOKEN + "uz"
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": token,
        "okres_id": str(_id_okresu(ustawienia)),
        "rodzaj": "maly_zus_plus",
        "obowiazuje_od": "2026-01-01",
        "obowiazuje_do": "2026-12-31",
        "bez_konca": "",
    }
    odmowa = klient.post(f"{URL}/ulga", data={**dane, "podstawa_prawna": ""})
    assert "Uzupełnij: podstawa prawna" in odmowa.text, odmowa.text
    odp = klient.post(f"{URL}/ulga", data={**dane, "podstawa_prawna": "art. 18c ustawy o systemie ubezpieczeń społecznych"})
    assert "Zapisano ulgę składkową" in odp.text, odp.text
    assert len(wiersze(ustawienia, "SELECT id FROM ulga_skladkowa")) == 1


def test_usuniecie_nieistniejacej_ulgi_zwalnia_token_i_poprawka_usuwa_ulge(klient, konto, csrf_sesji, ustawienia):
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia), obowiazuje_do="2026-12-31", bez_konca="")
    klient.post(
        f"{URL}/ulga",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "ua",
            "okres_id": str(_id_okresu(ustawienia)),
            "rodzaj": "maly_zus_plus",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "2026-12-31",
            "bez_konca": "",
            "podstawa_prawna": "art. 18c ustawy o systemie ubezpieczeń społecznych",
        },
    )
    ulga_id = wiersze(ustawienia, "SELECT id FROM ulga_skladkowa")[0][0]
    token = TOKEN + "uu"
    odmowa = klient.post(f"{URL}/ulga-usun", data={"csrf": csrf_sesji, "token_operacji": token, "ulga_id": "99999"})
    assert "Usunięto ulgę" not in odmowa.text
    odp = klient.post(f"{URL}/ulga-usun", data={"csrf": csrf_sesji, "token_operacji": token, "ulga_id": str(ulga_id)})
    assert "Usunięto ulgę" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT id FROM ulga_skladkowa") == []


def test_zamkniecie_podstawy_bez_miesiaca_zwalnia_token_i_poprawka_zamyka_okno(klient, konto, csrf_sesji, ustawienia):
    _osoba(klient, csrf_sesji)
    osoba = _id_osoby(ustawienia)
    _podstawa(klient, csrf_sesji, osoba, token=TOKEN + "pz")
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN + "zp", "ubezpieczony_id": str(osoba)}
    odmowa = klient.post(f"{URL}/podstawa-etatu-zamknij", data={**dane, "miesiac_do": ""})
    assert "Uzupełnij: ostatni miesiąc okna" in odmowa.text, odmowa.text
    odp = klient.post(f"{URL}/podstawa-etatu-zamknij", data={**dane, "miesiac_do": "2026-12"})
    assert "Zamknięto podstawę z etatu" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT miesiac_do FROM podstawa_etatu") == [("2026-12",)]


def test_zamkniecie_okresu_bez_daty_zwalnia_token_i_poprawka_zamyka_okres(klient, konto, csrf_sesji, ustawienia):
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia))
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN + "zk", "okres_id": str(_id_okresu(ustawienia))}
    odmowa = klient.post(f"{URL}/okres-zamknij", data={**dane, "obowiazuje_do": ""})
    assert "Uzupełnij: obowiązuje do" in odmowa.text, odmowa.text
    klient.post(f"{URL}/okres-zamknij", data={**dane, "obowiazuje_do": "2026-12-31"})
    assert wiersze(ustawienia, "SELECT obowiazuje_do FROM okres_ubezpieczenia") == [("2026-12-31",)]


def test_zla_podstawa_okresu_zwalnia_token_i_poprawiona_zapisuje_kwote(klient, konto, csrf_sesji, ustawienia):
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia))
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN + "pp", "okres_id": str(_id_okresu(ustawienia))}
    odmowa = klient.post(f"{URL}/okres-podstawa", data={**dane, "podstawa_deklarowana": "abc"})
    assert "komunikat-blad" in odmowa.text, odmowa.text
    klient.post(f"{URL}/okres-podstawa", data={**dane, "podstawa_deklarowana": "5652.00"})
    zapisane = wiersze(ustawienia, "SELECT podstawa_deklarowana FROM okres_ubezpieczenia")
    assert [Decimal(str(w[0])) for w in zapisane] == [Decimal("5652")]


@pokrywa_mutacje("zapisz_okres_ubezpieczenia")
def test_skrot_danych_pole_wielokrotne_zmienia_klucz_a_csrf_i_token_nie(klient, konto, csrf_sesji, ustawienia):
    """Skrót danych w kluczu operacji: zmiana jednej wartości pola wielokrotnego (`zakres_skladek`) to nowy zapis,
    a ten sam zestaw z innym tokenem CSRF (i tym samym tokenem operacji) to powtórka wyniku. Ręcznie: pierwszy okres
    ma dwa rodzaje składek i kończy się 30.06, drugi (inny zestaw) jeden i zaczyna się 1.07, bo okresy tej osoby
    nie mogą się nakładać (trigger okresów ubezpieczenia). W bazie ma być 2 okresy, a nie 3. Trzecie wysłanie to te
    same dane co drugie z tym samym tokenem: powtórka wyniku drugiego zapisu, nie trzeci wiersz."""
    _osoba(klient, csrf_sesji)
    osoba = _id_osoby(ustawienia)
    pierwsze = _okres(
        klient, csrf_sesji, osoba, token=TOKEN + "sk", obowiazuje_do="2026-06-30", bez_konca=""
    )
    assert "Zapisano okres ubezpieczenia" in pierwsze.text, pierwsze.text

    drugie = _okres(
        klient, csrf_sesji, osoba, token=TOKEN + "sk", obowiazuje_od="2026-07-01", zakres_skladek=["emerytalne"]
    )
    assert "Zapisano okres ubezpieczenia" in drugie.text, drugie.text
    assert len(wiersze(ustawienia, "SELECT id FROM okres_ubezpieczenia")) == 2

    powtorka = _okres(
        klient, csrf_sesji, osoba, token=TOKEN + "sk", obowiazuje_od="2026-07-01", zakres_skladek=["emerytalne"]
    )
    assert powtorka.status_code == 200
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert len(wiersze(ustawienia, "SELECT id FROM okres_ubezpieczenia")) == 2


@pokrywa_mutacje("popraw_osobe_ubezpieczenia")
def test_popraw_osobe_zmienia_imie_i_nazwisko_i_zapisuje_dziennik(klient, konto, csrf_sesji, ustawienia):
    """Literówka w nazwisku: poprawka idzie przez `osoba-popraw`, PESEL zostaje, dziennik ma jeden wpis."""
    _osoba(klient, csrf_sesji)
    osoba = _id_osoby(ustawienia)
    odp = klient.post(
        f"{URL}/osoba-popraw",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "po", "ubezpieczony_id": str(osoba),
              "imie": "Jan", "nazwisko": "Nowak"},
    )
    assert "Poprawiono dane osoby" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT imie, nazwisko, pesel FROM ubezpieczony") == [("Jan", "Nowak", PESEL)]
    assert liczba_dziennika(ustawienia, "ubezpieczony_poprawiony") == 1


@pokrywa_mutacje("popraw_podstawe_etatu")
def test_popraw_podstawe_etatu_bez_rozliczenia_zmienia_kwote_a_za_rozliczony_miesiac_wymaga_potwierdzenia(
    klient, konto, csrf_sesji, ustawienia
):
    """Okno od 2026-07 bez wpłat: poprawka kwoty przechodzi. Po wpłacie za lipiec ta sama poprawka odmawia,
    kwota zostaje, a z zaznaczonym potwierdzeniem zapisuje się i dziennik ma wpis."""
    _osoba(klient, csrf_sesji)
    _podstawa(klient, csrf_sesji, _id_osoby(ustawienia))
    okno = wiersze(ustawienia, "SELECT id FROM podstawa_etatu")[0][0]

    odp = klient.post(
        f"{URL}/podstawa-etatu-popraw",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "pp1", "okno_id": str(okno), "miesiac_od": "2026-07", "bez_konca": "1", "kwota": "5000,00"},
    )
    assert "Poprawiono podstawę z etatu" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT kwota FROM podstawa_etatu") == [("5000.00",)]

    _wplata_skladki(ustawienia, "2026-07")
    odmowa = klient.post(
        f"{URL}/podstawa-etatu-popraw",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "pp2", "okno_id": str(okno), "miesiac_od": "2026-07", "bez_konca": "1", "kwota": "5100,00"},
    )
    assert "Poprawiono podstawę z etatu" not in odmowa.text, odmowa.text
    assert wiersze(ustawienia, "SELECT kwota FROM podstawa_etatu") == [("5000.00",)]

    klient.post(
        f"{URL}/podstawa-etatu-popraw",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "pp3", "okno_id": str(okno), "miesiac_od": "2026-07", "bez_konca": "1",
              "kwota": "5100,00", "potwierdzam_korekte_dra": "1"},
    )
    assert wiersze(ustawienia, "SELECT kwota FROM podstawa_etatu") == [("5100.00",)]
    assert liczba_dziennika(ustawienia, "podstawa_etatu_poprawiona") == 2


@pokrywa_mutacje("usun_podstawe_etatu")
def test_usun_podstawe_etatu_bez_rozliczenia_usuwa_okno(klient, konto, csrf_sesji, ustawienia):
    """Okno od 2026-07 wpisane przez pomyłkę, bez wpłat: usunięcie przechodzi, okna nie ma, dziennik ma wpis."""
    _osoba(klient, csrf_sesji)
    _podstawa(klient, csrf_sesji, _id_osoby(ustawienia))
    okno = wiersze(ustawienia, "SELECT id FROM podstawa_etatu")[0][0]

    odp = klient.post(
        f"{URL}/podstawa-etatu-usun",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "pu", "okno_id": str(okno)},
    )
    assert "Usunięto podstawę z etatu" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT id FROM podstawa_etatu") == []
    assert liczba_dziennika(ustawienia, "podstawa_etatu_usunieta") == 1


@pokrywa_mutacje("usun_okres_ubezpieczenia")
def test_usun_okres_za_rozliczony_miesiac_wymaga_potwierdzenia(klient, konto, csrf_sesji, ustawienia):
    """Okres 05 11 00 od 2026-01-01 z wpłatą za styczeń: bez potwierdzenia okres zostaje, z potwierdzeniem znika."""
    _osoba(klient, csrf_sesji)
    _okres(klient, csrf_sesji, _id_osoby(ustawienia))
    okres = _id_okresu(ustawienia)
    _wplata_skladki(ustawienia, "2026-01")

    odmowa = klient.post(
        f"{URL}/okres-usun",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "ou1", "okres_id": str(okres)},
    )
    assert "Usunięto okres" not in odmowa.text, odmowa.text
    assert wiersze(ustawienia, "SELECT id FROM okres_ubezpieczenia") == [(okres,)]

    odp = klient.post(
        f"{URL}/okres-usun",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "ou2", "okres_id": str(okres),
              "potwierdzam_korekte_dra": "1"},
    )
    assert "Usunięto okres" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT id FROM okres_ubezpieczenia") == []
    assert liczba_dziennika(ustawienia, "okres_ubezpieczenia_usuniety") == 1


def test_formularz_poprawy_osoby_widoczny_przy_samej_aktywnej_osobie(klient, konto, csrf_sesji, ustawienia):
    """Jedna aktywna osoba, bez żadnej nieaktywnej: strona ma formularz poprawy imienia i nazwiska.
    Dotąd był pod warunkiem „są osoby nieaktywne”, więc typowy JDG go nie widział."""
    _osoba(klient, csrf_sesji)
    strona = klient.get(URL).text
    assert 'action="/profile-ubezpieczeniowe/osoba-popraw"' in strona
    assert 'action="/profile-ubezpieczeniowe/osoba-przywroc"' not in strona


def test_popraw_albo_usun_podstawe_etatu_jest_poza_sekcja_zamkniecia(klient, konto, csrf_sesji, ustawienia):
    """Uwaga z recenzji 13: „Popraw albo usuń podstawę z etatu” jest osobną sekcją, nie zagnieżdżoną w „Zamknij
    podstawę z etatu”. Rachunek: sekcja poprawy zamyka się (`</details>`) przed nagłówkiem sekcji zamknięcia,
    więc nie jest jej częścią. Przed zmianą poprawka siedziała w środku zamknięcia."""
    _osoba(klient, csrf_sesji)
    _podstawa(klient, csrf_sesji, _id_osoby(ustawienia))

    strona = klient.get(URL).text

    popraw = strona.index("<summary>Popraw albo usuń podstawę z etatu</summary>")
    zamknij = strona.index("<summary>Zamknij podstawę z etatu</summary>")
    assert popraw < zamknij
    assert "</details>" in strona[popraw:zamknij]
