"""Ekran „Płace — Lista płac" na stronie (`web/trasy/lista_plac.py`).

Czynności idą przez te same adaptery co okno. Test skutku sprawdza wiersz w bazie
(`wiersze`), a nie tylko napis odpowiedzi. Kwoty na stronie są z usługi: netto
4420,43 to wynik przepisu z `test_place_ksiegowanie.py` (pracownik 6000,00,
umowa o pracę, PIT-2, KUP 250, stopa 1,67%).
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from eliczydlo.core import db
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.web.formaty import kwota_do_przelewu
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import zus as uslugi_zus
from tests.conftest import czas_pracy_tak, kontekst_testowy
from tests.test_place_lista import _ewidencja as _ewidencja_uslugi
from tests.test_place_lista import _historia_12
from tests.test_zus_kedu_platnika import _lista_z_pozycjami, _osoba, _stopa_od_2025
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.narzedzia_html import tabele
from tests.web.pomocnicze_ekranow import TOKEN, tekst_widoczny, wiersze
from tests.web.pomocnicze_miesiaca import uruchom_cli

PESEL = "90010100009"
URL = "/lista-plac"
KARTOTEKA = "/kartoteka-placowa"


def _umowa(klient, csrf, token=TOKEN, *, od="2026-01-01", kup="podstawowe") -> None:
    dane = {
        "csrf": csrf,
        "token_operacji": token,
        "imie": "Anna",
        "nazwisko": "Testowa",
        "pesel": PESEL,
        "rodzaj": "umowa_o_prace",
        "wymiar_etatu": "1/1",
        "odplatnosc": "tak",
        "kod_tytulu": "011000",
        "kup": kup,
        "pit2": "tak",
        "pit2_platnikow": "1",
        "wniosek_31c": "nie",
        "ppk": "nie_uczestniczy",
        "obowiazuje_od": od,
        "obowiazuje_do": "",
    }
    odp = klient.post(f"{KARTOTEKA}/umowa", data=dane)
    assert "Zapisano umowę" in odp.text, odp.text


def _stopa(klient, csrf) -> None:
    odp = klient.post(
        f"{KARTOTEKA}/stopa",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN + "s",
            "obowiazuje_od": "2025-01-01",
            "obowiazuje_do": "",
            "stopa": "1,67",
            "podstawa": "art. 28 ust. 1 ustawy wypadkowej",
        },
    )
    assert "Zapisano stopę" in odp.text, odp.text


def _id_umowy(ustawienia) -> int:
    return wiersze(ustawienia, "SELECT id FROM umowa_placowa")[0][0]


def _utworz(klient, csrf, token, ustawienia, nieobecnosci: str = "brak") -> int:
    odp = klient.post(
        f"{URL}/utworz",
        data={
            "csrf": csrf,
            "token_operacji": token,
            "miesiac": "2026-11",
            "data_wyplaty": "2026-12-10",
            "numer": "11/2026",
            "nieobecnosci": nieobecnosci,
        },
    )
    assert "Utworzono listę płac" in odp.text, odp.text
    return wiersze(ustawienia, "SELECT id FROM lista_plac WHERE miesiac_naleznosci = '2026-11'")[0][0]


def _pozycja(klient, csrf, token, lista_id, umowa_id, brutto="6000,00", rachunek="",
             godziny="", dni_przepracowane=""):
    return klient.post(
        f"{URL}/pozycja",
        data={
            "csrf": csrf,
            "token_operacji": token,
            "lista_id": str(lista_id),
            "umowa_id": str(umowa_id),
            "brutto": brutto,
            "data_rachunku": rachunek,
            "godziny": godziny,
            "dni_przepracowane": dni_przepracowane,
        },
    )


def _wiersze_tabeli(html: str, naglowek: str) -> list[dict[str, str]]:
    """Wiersze tabeli z kolumną `naglowek` jako słowniki: nagłówek kolumny -> tekst komórki."""
    for tabela in tabele(html):
        if naglowek in tabela[0]:
            return [dict(zip(tabela[0], wiersz)) for wiersz in tabela[1:]]
    raise AssertionError(f"Brak tabeli z kolumną {naglowek!r}")


def _przygotuj_liste(klient, csrf, ustawienia) -> int:
    """Umowa, stopa, robocza lista z jedną pozycją 6000,00."""
    _umowa(klient, csrf)
    _stopa(klient, csrf)
    lista_id = _utworz(klient, csrf, TOKEN + "u", ustawienia)
    odp = _pozycja(klient, csrf, TOKEN + "p", lista_id, _id_umowy(ustawienia))
    assert "Dodano pozycję" in odp.text, odp.text
    return lista_id


def test_strona_listy_pokazuje_pozycje_z_kwotami_z_uslugi(klient, konto, csrf_sesji, ustawienia):
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)

    odp = klient.get(f"{URL}?lista={lista_id}")

    assert odp.status_code == 200
    assert [w["Status"] for w in _wiersze_tabeli(odp.text, "Status")] == ["robocza"]
    pozycje = _wiersze_tabeli(odp.text, "Koszt pracodawcy")
    assert len(pozycje) == 1
    zaliczka, koszt = wiersze(ustawienia, "SELECT zaliczka, koszt_pracodawcy FROM pozycja_listy_plac")[0]
    assert pozycje[0]["Osoba"] == "Anna Testowa"
    assert pozycje[0]["Brutto"] == "6000,00"
    assert pozycje[0]["Netto"] == "4420,43"
    assert pozycje[0]["Zaliczka"] == kwota_do_przelewu(Decimal(zaliczka))
    assert pozycje[0]["Koszt pracodawcy"] == kwota_do_przelewu(Decimal(koszt))


def test_objasnienie_ekwiwalentu_mowi_o_miesiacu_nabycia_prawa_do_ekwiwalentu(klient, konto, csrf_sesji, ustawienia):
    """§ 15 rozporządzenia urlopowego: stałe składniki bierze się z miesiąca nabycia prawa do ekwiwalentu, czyli
    co do zasady z miesiąca ustania umowy. Stary napis mówił o miesiącu nabycia prawa do urlopu, a to inna data."""
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)

    odp = klient.get(f"{URL}?lista={lista_id}")

    assert odp.status_code == 200
    assert "stałe składniki z miesiąca nabycia prawa do ekwiwalentu (miesiąc ustania umowy)" in odp.text
    assert "stałe składniki z miesiąca nabycia prawa do urlopu" not in odp.text


@pokrywa_mutacje("dodaj_pozycje_listy_plac")
def test_pozycja_zlecenia_bez_kwoty_naleznosci_to_odmowa_z_polem_do_uzupelnienia(
    klient, konto, csrf_sesji, ustawienia
):
    # Zlecenie bez kwoty należności z umowy i bez odpowiedzi „nieokreślona”: pozycja odmawia i wskazuje,
    # gdzie wpisać kwotę (Kartoteka płacowa, umowa), a wiersz nie powstaje. Ręcznie: brak kwoty, więc ryczałt 12 %
    # i skala nie mają podstawy; program nie wybiera stawki.
    odp = klient.post(
        f"{KARTOTEKA}/umowa",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN + "zl", "imie": "Anna", "nazwisko": "Testowa",
            "pesel": PESEL, "rodzaj": "umowa_zlecenia", "odplatnosc": "tak", "kod_tytulu": "041100",
            "kup": "procent20", "pit2": "nie", "ppk": "nie_uczestniczy",
            "pit2_platnikow": "1", "wniosek_31c": "nie",
            "obowiazuje_od": "2026-01-01", "obowiazuje_do": "",
        },
    )
    assert "Zapisano umowę" in odp.text, odp.text
    _stopa(klient, csrf_sesji)
    lista_id = _utworz(klient, csrf_sesji, TOKEN + "u", ustawienia)

    odp = _pozycja(klient, csrf_sesji, TOKEN + "p", lista_id, _id_umowy(ustawienia), brutto="3000,00", godziny="90")

    assert "komunikat-blad" in odp.text, odp.text
    tekst = tekst_widoczny(odp.text)
    assert "nie ma kwoty należności" in tekst
    assert "--naleznosc KWOTA" in tekst and "--naleznosc-nieokreslona" in tekst
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM pozycja_listy_plac") == [(0,)]


@pokrywa_mutacje("utworz_liste_plac")
def test_utworz_liste_zapisuje_robocza_liste(klient, konto, csrf_sesji, ustawienia):
    _utworz(klient, csrf_sesji, TOKEN + "u", ustawienia)

    assert wiersze(ustawienia, "SELECT miesiac_naleznosci, data_wyplaty, numer, status FROM lista_plac") == [
        ("2026-11", "2026-12-10", "11/2026", "roboczy")
    ]


@pokrywa_mutacje("dodaj_nieobecnosc_listy_plac")
def test_nieobecnosc_331_ze_strony_i_z_cli_to_ten_sam_wiersz(
    klient, konto, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, capsys
):
    """Parytet strony i CLI: wynagrodzenie za czas choroby liczy usługa, więc strona i CLI dają ten sam wiersz.
    Anna z formularza strony, Jan z `place lista nieobecnosc`; obie podstawy 6000 z 12 list historii.
    10 dni przy „brak”: 6000 / 30 × 10 × 0,80 = 1600,00."""
    # Historia 12 miesięcy zaczyna się od 2025-11, więc umowa Anny obejmuje ten okres jak umowa Jana.
    _umowa(klient, csrf_sesji, od="2025-01-01")
    _stopa(klient, csrf_sesji)
    kontekst = kontekst_testowy("parytet nieobecności 331")
    jan = _osoba(
        ustawienia.cfg, baza_ksiegowa, kontekst, 1,
        imie="Jan", nazwisko="Chory", obowiazuje_od_tekst="2025-01-01",
    )
    baza_ksiegowa.commit()
    anna = _id_umowy(ustawienia)
    _historia_12(ustawienia.cfg, baza_ksiegowa, kontekst, anna)
    _historia_12(ustawienia.cfg, baza_ksiegowa, kontekst, jan)
    lista_id = _utworz(klient, csrf_sesji, TOKEN + "u", ustawienia, nieobecnosci="wystepuja")
    _ewidencja_uslugi(ustawienia.cfg, baza_ksiegowa, kontekst, lista_id, anna)
    _ewidencja_uslugi(ustawienia.cfg, baza_ksiegowa, kontekst, lista_id, jan)
    baza_ksiegowa.commit()

    odp = klient.post(
        f"{URL}/nieobecnosc",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "n",
            "lista_id": str(lista_id),
            "umowa_id": str(anna),
            "okres_od": "2026-11-01",
            "okres_do": "2026-11-10",
            "przyczyna": "brak",
            "czas_pracy": czas_pracy_tak("2026-11"),
            "dni_u_innych": "0",
        },
    )
    assert "Dopisano nieobecność" in odp.text, odp.text

    kod, wyjscie = uruchom_cli(
        podmiot_web, capsys, "place", "lista", "nieobecnosc", "--lista", str(lista_id), "--umowa", str(jan),
        "--rodzaj", "choroba", "--od", "2026-11-01", "--do", "2026-11-10", "--przyczyna", "brak",
        "--czas-pracy", czas_pracy_tak("2026-11"), "--dni-u-innych", "0",
    )
    assert kod == 0, wyjscie

    assert wiersze(
        ustawienia,
        "SELECT umowa_placowa_id, kod_swiadczenia, okres_od, okres_do, liczba_dni, kwota "
        "FROM nieobecnosc_listy_plac ORDER BY id",
    ) == [
        (anna, "331", "2026-11-01", "2026-11-10", 10, "1600.00"),
        (jan, "331", "2026-11-01", "2026-11-10", 10, "1600.00"),
    ]


@pokrywa_mutacje("dodaj_nieobecnosc_listy_plac")
def test_zwykla_choroba_z_pustym_polem_podstawy_zapisuje_sie_bez_wymagania(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    """„Podstawa przejęta od płatnika” jest potrzebna tylko przy kontynuacji. Zwykła choroba zostawia pole puste:
    przeglądarka go nie wymaga (w znaczniku nie ma `required`), a nieobecność zapisuje się z podstawą z 12 list."""
    _umowa(klient, csrf_sesji, od="2025-01-01")
    _stopa(klient, csrf_sesji)
    kontekst = kontekst_testowy("zwykla choroba bez podstawy przejetej")
    anna = _id_umowy(ustawienia)
    _historia_12(ustawienia.cfg, baza_ksiegowa, kontekst, anna)
    lista_id = _utworz(klient, csrf_sesji, TOKEN + "u", ustawienia, nieobecnosci="wystepuja")
    _ewidencja_uslugi(ustawienia.cfg, baza_ksiegowa, kontekst, lista_id, anna)
    baza_ksiegowa.commit()

    html = klient.get(f"{URL}?lista={lista_id}").text
    znacznik = re.search(r'<input[^>]*name="podstawa_przejeta"[^>]*>', html)
    assert znacznik is not None
    assert "required" not in znacznik.group(0)

    odp = klient.post(
        f"{URL}/nieobecnosc",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "n",
            "lista_id": str(lista_id),
            "umowa_id": str(anna),
            "okres_od": "2026-11-01",
            "okres_do": "2026-11-10",
            "przyczyna": "brak",
            "czas_pracy": czas_pracy_tak("2026-11"),
            "dni_u_innych": "0",
            "podstawa_przejeta": "",
        },
    )
    assert "Dopisano nieobecność" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT kod_swiadczenia, liczba_dni, kwota FROM nieobecnosc_listy_plac") == [
        ("331", 10, "1600.00")
    ]


@pokrywa_mutacje("zapisz_ewidencje_czasu_pracy_listy")
def test_ewidencja_ponowny_zapis_po_innych_godzinach_zostawia_pierwsze(klient, konto, csrf_sesji, ustawienia):
    """A, B, A z jednym tokenem. Ewidencja w bazie zostaje z godzinami A, a wiersz jest jeden.

    Bez `ustawia_stan` trzeci zapis dostaje zapamiętany wynik pierwszego, a w bazie zostaje B."""
    _umowa(klient, csrf_sesji)
    _stopa(klient, csrf_sesji)
    lista_id = _utworz(klient, csrf_sesji, TOKEN + "u", ustawienia, nieobecnosci="wystepuja")
    umowa = _id_umowy(ustawienia)
    for przepracowane in ("152,00", "150,00", "152,00"):
        odp = klient.post(
            f"{URL}/ewidencja",
            data={
                "csrf": csrf_sesji,
                "token_operacji": TOKEN + "e",
                "lista_id": str(lista_id),
                "umowa_id": str(umowa),
                "godziny_przepracowane": przepracowane,
                "godziny_wymiaru": "160,00",
            },
        )
        assert odp.status_code == 200 and "Zapisano ewidencję" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT godziny_przepracowane FROM ewidencja_czasu_pracy_listy") == [("152.00",)]


@pokrywa_mutacje("zapisz_ewidencje_czasu_pracy_listy")
def test_ewidencja_czasu_pracy_ze_strony_i_z_cli_to_ten_sam_wiersz(
    klient, konto, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, capsys
):
    """Parytet strony i CLI dla ewidencji czasu pracy (art. 149 § 1 KP): ten sam wiersz z obu wejść."""
    _umowa(klient, csrf_sesji)
    _stopa(klient, csrf_sesji)
    kontekst = kontekst_testowy("parytet ewidencji czasu pracy")
    jan = _osoba(
        ustawienia.cfg, baza_ksiegowa, kontekst, 1,
        imie="Jan", nazwisko="Ewidencja", obowiazuje_od_tekst="2025-01-01",
    )
    baza_ksiegowa.commit()
    anna = _id_umowy(ustawienia)
    lista_id = _utworz(klient, csrf_sesji, TOKEN + "u", ustawienia, nieobecnosci="wystepuja")

    odp = klient.post(
        f"{URL}/ewidencja",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "e",
            "lista_id": str(lista_id),
            "umowa_id": str(anna),
            "godziny_przepracowane": "152,00",
            "godziny_wymiaru": "160,00",
        },
    )
    assert "Zapisano ewidencję" in odp.text, odp.text

    kod, wyjscie = uruchom_cli(
        podmiot_web, capsys, "place", "lista", "ewidencja", "--lista", str(lista_id), "--umowa", str(jan),
        "--przepracowane", "152,00", "--wymiar", "160,00",
    )
    assert kod == 0, wyjscie

    assert wiersze(
        ustawienia,
        "SELECT umowa_placowa_id, godziny_przepracowane, godziny_wymiaru "
        "FROM ewidencja_czasu_pracy_listy ORDER BY id",
    ) == [(anna, "152.00", "160.00"), (jan, "152.00", "160.00")]


@pokrywa_mutacje("zapisz_ekwiwalent_urlopu_listy")
def test_ekwiwalent_urlopu_ze_strony_i_z_cli_to_ten_sam_wiersz(
    klient, konto, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, capsys
):
    """Parytet strony i CLI dla ekwiwalentu za urlop (art. 171 KP): 40 godzin, podstawa 6000,00 → 1434,03."""
    _umowa(klient, csrf_sesji)
    _stopa(klient, csrf_sesji)
    kontekst = kontekst_testowy("parytet ekwiwalentu")
    jan = _osoba(
        ustawienia.cfg, baza_ksiegowa, kontekst, 1,
        imie="Jan", nazwisko="Urlop", obowiazuje_od_tekst="2025-01-01",
    )
    baza_ksiegowa.commit()
    anna = _id_umowy(ustawienia)
    lista_id = _utworz(klient, csrf_sesji, TOKEN + "u", ustawienia, nieobecnosci="wystepuja")

    odp = klient.post(
        f"{URL}/ekwiwalent",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "k",
            "lista_id": str(lista_id),
            "umowa_id": str(anna),
            "godziny": "40",
            "podstawa_miesieczna": "6000,00",
        },
    )
    assert "Zapisano ekwiwalent" in odp.text, odp.text

    kod, wyjscie = uruchom_cli(
        podmiot_web, capsys, "place", "lista", "ekwiwalent", "--lista", str(lista_id), "--umowa", str(jan),
        "--godziny", "40", "--podstawa-miesieczna", "6000,00",
    )
    assert kod == 0, wyjscie

    assert wiersze(
        ustawienia,
        "SELECT umowa_placowa_id, godziny, kwota FROM ekwiwalent_urlopu_listy ORDER BY id",
    ) == [(anna, 40, "1434.03"), (jan, 40, "1434.03")]


@pokrywa_mutacje("zapisz_ekwiwalent_urlopu_listy")
def test_ekwiwalent_ponowny_zapis_po_innych_dniach_zostawia_pierwsze_dni(klient, konto, csrf_sesji, ustawienia):
    """A, B, A z jednym tokenem. Ekwiwalent w bazie zostaje z dniami A i kwotą A, a wiersz jest jeden."""
    _umowa(klient, csrf_sesji)
    _stopa(klient, csrf_sesji)
    lista_id = _utworz(klient, csrf_sesji, TOKEN + "u", ustawienia, nieobecnosci="wystepuja")
    umowa = _id_umowy(ustawienia)
    for godziny in ("40", "24", "40"):
        odp = klient.post(
            f"{URL}/ekwiwalent",
            data={
                "csrf": csrf_sesji,
                "token_operacji": TOKEN + "k",
                "lista_id": str(lista_id),
                "umowa_id": str(umowa),
                "godziny": godziny,
                "podstawa_miesieczna": "6000,00",
            },
        )
        assert "Zapisano ekwiwalent" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT godziny, kwota FROM ekwiwalent_urlopu_listy") == [(40, "1434.03")]


@pokrywa_mutacje("dodaj_pozycje_listy_plac")
def test_druga_pozycja_tej_samej_umowy_to_odmowa_bez_wiersza(klient, konto, csrf_sesji, ustawienia):
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)

    odp = _pozycja(klient, csrf_sesji, TOKEN + "p2", lista_id, _id_umowy(ustawienia))

    assert "komunikat-blad" in odp.text, odp.text
    assert len(wiersze(ustawienia, "SELECT id FROM pozycja_listy_plac")) == 1


@pokrywa_mutacje("zatwierdz_liste_plac")
def test_zatwierdzenie_zmienia_status_i_druga_proba_odmawia(klient, konto, csrf_sesji, ustawienia):
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)
    dane = {"csrf": csrf_sesji, "lista_id": str(lista_id)}

    odp = klient.post(f"{URL}/zatwierdz", data={**dane, "token_operacji": TOKEN + "z"})
    assert "Zatwierdzono listę płac" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT status FROM lista_plac WHERE id = ?", (lista_id,)) == [
        ("zatwierdzona",)
    ]

    odp = klient.post(f"{URL}/zatwierdz", data={**dane, "token_operacji": TOKEN + "z2"})
    assert "komunikat-blad" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT status FROM lista_plac WHERE id = ?", (lista_id,)) == [
        ("zatwierdzona",)
    ]


@pokrywa_mutacje("zatwierdz_liste_plac")
def test_zatwierdzenie_z_ostrzezeniem_o_pliku_dra_zostaje_na_ekranie(klient, konto, csrf_sesji, ustawienia, monkeypatch):
    # Zatwierdzenie zapisuje się w bazie, a plik DRA za miesiąc listy nie daje zmienić nazwy: ostrzeżenie idzie w
    # odpowiedzi. Strona się nie przeprzeładowuje (`HX-Refresh` zgubiłby ostrzeżenie), zostaje odsyłacz „Odśwież widok”.
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)
    ostrzezenie = "Zmiana jest zapisana w bazie, ale nie udało się zmienić nazwy pliku DRA 2026-11-dra-testowa.xml."
    monkeypatch.setattr(uslugi_zus, "oznacz_pliki_bez_zasilku_platnika", lambda *_: (ostrzezenie,))

    odp = klient.post(f"{URL}/zatwierdz", data={"csrf": csrf_sesji, "lista_id": str(lista_id), "token_operacji": TOKEN + "zo"})

    assert odp.status_code == 200, odp.text
    assert "Zatwierdzono listę płac" in odp.text, odp.text
    assert ostrzezenie in odp.text
    assert "HX-Refresh" not in odp.headers
    assert "Odśwież widok" in odp.text
    assert wiersze(ustawienia, "SELECT status FROM lista_plac WHERE id = ?", (lista_id,)) == [("zatwierdzona",)]


@pokrywa_mutacje("usun_pozycje_listy_plac")
def test_usuniecie_pozycji_roboczej_listy_i_odmowa_dla_zatwierdzonej(klient, konto, csrf_sesji, ustawienia):
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)
    pozycja_id = wiersze(ustawienia, "SELECT id FROM pozycja_listy_plac")[0][0]

    odp = klient.post(
        f"{URL}/pozycja-usun",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "pu1", "pozycja_id": str(pozycja_id)},
    )
    assert "Usunięto pozycję listy płac" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM pozycja_listy_plac") == [(0,)]
    assert wiersze(ustawienia, "SELECT status FROM lista_plac WHERE id = ?", (lista_id,)) == [("roboczy",)]
    assert wiersze(
        ustawienia, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'pozycja_listy_plac_usunieta'"
    ) == [(1,)]

    odp = _pozycja(klient, csrf_sesji, TOKEN + "pu2", lista_id, _id_umowy(ustawienia))
    assert "Dodano pozycję" in odp.text, odp.text
    pozycja_id = wiersze(ustawienia, "SELECT id FROM pozycja_listy_plac")[0][0]
    odp = klient.post(f"{URL}/zatwierdz", data={"csrf": csrf_sesji, "lista_id": str(lista_id), "token_operacji": TOKEN + "pu3"})
    assert "Zatwierdzono listę płac" in odp.text, odp.text

    odp = klient.post(
        f"{URL}/pozycja-usun",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "pu4", "pozycja_id": str(pozycja_id)},
    )
    assert "komunikat-blad" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)) == [(1,)]


@pokrywa_mutacje("ustaw_rodzaj_pozycji_listy_plac")
def test_rodzaj_pozycji_z_strony_odmawia_gdy_rodzaj_jest_zapisany(klient, konto, csrf_sesji, ustawienia):
    """Pozycja ma rodzaj z chwili naliczenia, więc strona go nie nadpisuje: odmowa, a rodzaj w bazie zostaje."""
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)
    # Pozycja z `_przygotuj_liste` jest jedyna: druga pozycja tej samej umowy na tej liście to odmowa (UNIQUE).
    pozycja_id = wiersze(ustawienia, "SELECT id FROM pozycja_listy_plac")[0][0]
    rodzaj_przed = wiersze(ustawienia, "SELECT rodzaj_umowy FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,))

    odp = klient.post(
        f"{URL}/pozycja-rodzaj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "rp2", "pozycja_id": str(pozycja_id), "rodzaj": "umowa_zlecenia"},
    )
    assert "komunikat-blad" in odp.text, odp.text
    assert "ma już rodzaj" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT rodzaj_umowy FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)) == rodzaj_przed


@pokrywa_mutacje("usun_liste_plac")
def test_usuniecie_roboczej_listy_w_bazie_i_odmowa_zatwierdzonej(klient, konto, csrf_sesji, ustawienia):
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)

    odp = klient.post(f"{URL}/usun", data={"csrf": csrf_sesji, "token_operacji": TOKEN + "ul1", "lista_id": str(lista_id)})
    assert "Usunięto roboczą listę płac" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM lista_plac") == [(0,)]
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM pozycja_listy_plac") == [(0,)]
    assert wiersze(
        ustawienia, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'lista_plac_usunieta'"
    ) == [(1,)]

    lista_id = _utworz(klient, csrf_sesji, TOKEN + "ul2", ustawienia)
    odp = _pozycja(klient, csrf_sesji, TOKEN + "ul3", lista_id, _id_umowy(ustawienia))
    assert "Dodano pozycję" in odp.text, odp.text
    odp = klient.post(f"{URL}/zatwierdz", data={"csrf": csrf_sesji, "lista_id": str(lista_id), "token_operacji": TOKEN + "ul4"})
    assert "Zatwierdzono listę płac" in odp.text, odp.text

    odp = klient.post(f"{URL}/usun", data={"csrf": csrf_sesji, "token_operacji": TOKEN + "ul5", "lista_id": str(lista_id)})
    assert "komunikat-blad" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT status FROM lista_plac WHERE id = ?", (lista_id,)) == [("zatwierdzona",)]
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM pozycja_listy_plac") == [(1,)]


@pokrywa_mutacje("ustaw_przekazanie_ppk_listy")
def test_przekazanie_ppk_tylko_dla_zatwierdzonej_listy_zapisuje_date(klient, konto, csrf_sesji, ustawienia):
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)
    dane = {"csrf": csrf_sesji, "lista_id": str(lista_id), "data_przekazania": "2027-01-10"}

    odp = klient.post(f"{URL}/przekazanie-ppk", data={**dane, "token_operacji": TOKEN + "x1"})
    assert "komunikat-blad" in odp.text, odp.text

    odp = klient.post(
        f"{URL}/zatwierdz", data={"csrf": csrf_sesji, "lista_id": str(lista_id), "token_operacji": TOKEN + "x2"}
    )
    assert "Zatwierdzono listę płac" in odp.text, odp.text
    odp = klient.post(f"{URL}/przekazanie-ppk", data={**dane, "token_operacji": TOKEN + "x3"})
    assert "Zapisano przekazanie PPK" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT data_przekazania_ppk FROM lista_plac WHERE id = ?", (lista_id,)) == [
        ("2027-01-10",)
    ]


@pokrywa_mutacje("zaksieguj_liste_plac")
def test_zaksieguj_robocza_lista_to_odmowa_bez_dekretu_i_wpisu(klient, konto, csrf_sesji, ustawienia):
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)

    odp = klient.post(
        f"{URL}/zaksieguj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "k", "lista_id": str(lista_id)},
    )

    assert "komunikat-blad" in odp.text, odp.text
    assert "jest robocza" in odp.text, odp.text
    assert wiersze(
        ustawienia,
        "SELECT dekret_id, kpir_wpis_pracownikow_id, kpir_wpis_zlecenia_id FROM lista_plac WHERE id = ?",
        (lista_id,),
    ) == [(None, None, None)]


@pokrywa_mutacje("zaksieguj_liste_plac")
def test_zaksieguj_zatwierdzona_lista_zapisuje_wpis_kpir_z_brutto(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    """Udane księgowanie ze strony w torze KPiR (`forma_prawna` = jdg). Pracownik 6000,00 z wypłatą 2026-12-10
    mieści się w terminie, więc wpis idzie na miesiąc należności (art. 22 ust. 6ba u.p.d.o.f.), z datą
    2026-11-30. Kol. 14 to brutto pozycji: 6000,00, bez liczenia. Zły argument adaptera nie zapisałby tego wiersza."""
    # Księgowanie listy wymaga remanentu początkowego roku (pozycja 1 księgi). Remanent zerowy jest dopuszczalny.
    kpir_model.zapisz_remanent_poczatkowy(baza_ksiegowa, rok=2026, data_spisu=date(2026, 1, 4), wartosc=Decimal("0"))
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)
    odp = klient.post(
        f"{URL}/zatwierdz", data={"csrf": csrf_sesji, "lista_id": str(lista_id), "token_operacji": TOKEN + "zz"}
    )
    assert "Zatwierdzono listę płac" in odp.text, odp.text

    odp = klient.post(
        f"{URL}/zaksieguj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "zk", "lista_id": str(lista_id)},
    )

    assert "Zaksięgowano listę płac" in odp.text, odp.text
    assert "komunikat-blad" not in odp.text
    wpisy = wiersze(
        ustawienia,
        "SELECT k.data_zdarzenia, k.kol14_wynagrodzenia FROM lista_plac AS l "
        "JOIN kpir_wpis AS k ON k.id = l.kpir_wpis_pracownikow_id WHERE l.id = ?",
        (lista_id,),
    )
    assert [(data, Decimal(kwota)) for data, kwota in wpisy] == [("2026-11-30", Decimal("6000"))]


@pokrywa_mutacje("zaksieguj_liste_plac")
def test_zaksieguj_po_odmowie_poprawiony_identyfikator_z_tym_samym_tokenem_zapisuje_wpis(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Pusty identyfikator listy to odmowa przed księgowaniem, więc ten sam token wykonuje poprawione zaksięgowanie.
    Ponowne wysłanie tych samych danych nie dopisuje drugiego wpisu KPiR."""
    # Księgowanie listy wymaga remanentu początkowego roku (pozycja 1 księgi). Remanent zerowy jest dopuszczalny.
    kpir_model.zapisz_remanent_poczatkowy(baza_ksiegowa, rok=2026, data_spisu=date(2026, 1, 4), wartosc=Decimal("0"))
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)
    odp = klient.post(
        f"{URL}/zatwierdz", data={"csrf": csrf_sesji, "lista_id": str(lista_id), "token_operacji": TOKEN + "zz"}
    )
    assert "Zatwierdzono listę płac" in odp.text, odp.text
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN + "zk-po-odmowie"}

    odmowa = klient.post(f"{URL}/zaksieguj", data={**dane, "lista_id": ""})
    assert "komunikat-blad" in odmowa.text, odmowa.text
    assert wiersze(ustawienia, "SELECT kpir_wpis_pracownikow_id FROM lista_plac WHERE id = ?", (lista_id,)) == [
        (None,)
    ]

    poprawka = klient.post(f"{URL}/zaksieguj", data={**dane, "lista_id": str(lista_id)})
    assert "Zaksięgowano listę płac" in poprawka.text, poprawka.text
    wpisy = wiersze(
        ustawienia,
        "SELECT k.data_zdarzenia, k.kol14_wynagrodzenia FROM lista_plac AS l "
        "JOIN kpir_wpis AS k ON k.id = l.kpir_wpis_pracownikow_id WHERE l.id = ?",
        (lista_id,),
    )
    assert [(data, Decimal(kwota)) for data, kwota in wpisy] == [("2026-11-30", Decimal("6000"))]
    przed = wiersze(ustawienia, "SELECT COUNT(*) FROM kpir_wpis")

    klient.post(f"{URL}/zaksieguj", data={**dane, "lista_id": str(lista_id)})
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM kpir_wpis") == przed


def test_pusty_identyfikator_listy_to_komunikat_bez_zapisu(klient, konto, csrf_sesji, ustawienia):
    odp = klient.post(
        f"{URL}/zatwierdz",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "e", "lista_id": ""},
    )

    assert "komunikat-blad" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT id FROM lista_plac") == []


@pokrywa_mutacje("dodaj_pozycje_listy_plac")
def test_pole_godzin_idzie_do_uslugi_a_formularz_nie_ma_podstawy_z_etatu(klient, konto, csrf_sesji, ustawienia):
    # Umowa w tym teście to umowa o pracę: usługa odmawia godzin (nie są jej), więc odmowa z ich
    # nazwą dowodzi, że pole z formularza dotarło do liczenia. Podstawy z etatu w formularzu nie ma:
    # bierze ją usługa z kartoteki podstaw osoby.
    _umowa(klient, csrf_sesji)
    _stopa(klient, csrf_sesji)
    lista_id = _utworz(klient, csrf_sesji, TOKEN + "u", ustawienia)
    odp = _pozycja(klient, csrf_sesji, TOKEN + "g", lista_id, _id_umowy(ustawienia), godziny="90")
    assert "komunikat-blad" in odp.text, odp.text
    assert "Liczba godzin dotyczy wyłącznie umowy zlecenia" in odp.text

    strona = klient.get(f"{URL}?lista={lista_id}")
    assert 'name="godziny"' in strona.text
    assert "podstawa_etatu" not in strona.text
    assert wiersze(ustawienia, "SELECT id FROM pozycja_listy_plac") == []


def test_pozycja_ze_strony_z_natura_i_samochodem(klient, konto, csrf_sesji, ustawienia):
    """Strona wpisuje natura i samochód tą samą drogą co CLI: wiersz ma kwoty z usługi."""
    _umowa(klient, csrf_sesji)
    _stopa(klient, csrf_sesji)
    lista_id = _utworz(klient, csrf_sesji, TOKEN + "u", ustawienia)
    odp = klient.post(
        f"{URL}/pozycja",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "p",
            "lista_id": str(lista_id),
            "umowa_id": str(_id_umowy(ustawienia)),
            "brutto": "6000,00",
            "data_rachunku": "",
            "natura": "300,00",
            "samochod": "do_60kw",
            "samochod_dni": "10",
            "autorskie": "",
        },
    )
    assert "Dodano pozycję" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT natura FROM pozycja_listy_plac") == [("383.33",)]


@pokrywa_mutacje("dodaj_pozycje_listy_plac")
def test_pozycja_ze_strony_z_udzialem_autorskim_liczy_kup_tworcy(klient, konto, csrf_sesji, ustawienia):
    """Umowa o pracę z KUP „tworca” i 1000,00 z praw autorskich z 6000,00 brutto. Ręcznie: składki E/R/C
    13,71 % (9,76 + 1,5 + 2,45) od 6000 = 822,60; z części autorskiej 822,60 × 1000 / 6000 = 137,10. KUP twórcy
    (1000 − 137,10) × 50 % = 431,45, KUP stały 250 z reszty 5000. KUP razem 681,45. Podstawa PIT
    6000 − 822,60 − 681,45 = 4495,95 → 4496; 12 % = 539,52 → 540; pomniejszenie PIT-2 300 → zaliczka 240.
    Zdrowotna 9 % × (6000 − 822,60) = 465,97, zaliczka z art. 83 nie zmniejsza jej (limit 465,97). Netto
    6000 − 822,60 − 465,97 − 240 = 4471,43. Bez udziału autorskiego w pozycji KUP byłby 250, zaliczka 291
    i netto 4420,43.
    """
    _umowa(klient, csrf_sesji, kup="tworca")
    _stopa(klient, csrf_sesji)
    lista_id = _utworz(klient, csrf_sesji, TOKEN + "u", ustawienia)
    odp = klient.post(
        f"{URL}/pozycja",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "p",
            "lista_id": str(lista_id),
            "umowa_id": str(_id_umowy(ustawienia)),
            "brutto": "6000,00",
            "data_rachunku": "",
            "autorskie": "1000,00",
        },
    )
    assert "Dodano pozycję" in odp.text, odp.text
    wiersz = wiersze(ustawienia, "SELECT kup, zaliczka, netto FROM pozycja_listy_plac")
    assert [(Decimal(kup), Decimal(zal), Decimal(netto)) for kup, zal, netto in wiersz] == [
        (Decimal("681.45"), Decimal("240"), Decimal("4471.43"))
    ]


@pokrywa_mutacje("dodaj_pozycje_listy_plac")
def test_odplatnosc_za_samochod_ze_strony_zmniejsza_nature(klient, konto, csrf_sesji, ustawienia):
    """Samochód powyżej 60 kW (400 zł) z odpłatnością pracownika 150,00 zł: natura w pozycji 250,00 zł
    (art. 12 ust. 2c ustawy o PIT). Strona przekazuje pole do tej samej usługi co CLI."""
    _umowa(klient, csrf_sesji)
    _stopa(klient, csrf_sesji)
    lista_id = _utworz(klient, csrf_sesji, TOKEN + "u", ustawienia)
    odp = klient.post(
        f"{URL}/pozycja",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "p",
            "lista_id": str(lista_id),
            "umowa_id": str(_id_umowy(ustawienia)),
            "brutto": "6000,00",
            "data_rachunku": "",
            "natura": "",
            "samochod": "powyzej_60kw",
            "samochod_dni": "",
            "samochod_odplatnosc": "150,00",
            "autorskie": "",
        },
    )
    assert "Dodano pozycję" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT natura FROM pozycja_listy_plac") == [("250.00",)]


def test_pole_dni_przepracowane_idzie_do_uslugi(klient, konto, csrf_sesji, ustawienia):
    """Pracownik od 15 listopada: 16 dni z formularza trafia do pozycji, a 17 dni odmawia usługa
    z nazwą okresu umowy (ta sama odmowa co w CLI)."""
    _umowa(klient, csrf_sesji, TOKEN + "u15", od="2026-11-15")
    _stopa(klient, csrf_sesji)
    lista_id = _utworz(klient, csrf_sesji, TOKEN + "u", ustawienia)
    odp = _pozycja(klient, csrf_sesji, TOKEN + "e", lista_id, _id_umowy(ustawienia),
                   brutto="17000,00", dni_przepracowane="17")
    assert "komunikat-blad" in odp.text, odp.text
    assert "obowiązuje w tym miesiącu 16 dni" in odp.text
    odp = _pozycja(klient, csrf_sesji, TOKEN + "d", lista_id, _id_umowy(ustawienia),
                   brutto="2650,00", dni_przepracowane="16")
    assert "Dodano pozycję" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT dni_przepracowane FROM pozycja_listy_plac") == [(16,)]


@pokrywa_mutacje("dodaj_pozycje_listy_plac")
def test_pozycja_po_odmowie_wykonuje_sie_tym_samym_tokenem(klient, konto, csrf_sesji, ustawienia):
    """Odmowa usługi przed zapisem zwalnia token: poprawiony formularz z tym samym tokenem dodaje pozycję.
    Bez tego ta sama wysyłka dostaje starą odmowę. Kwota jak w test_strona_listy_pokazuje_pozycje_z_kwotami_z_uslugi:
    6000,00 − 822,60 − 465,97 − 291,00 = 4420,43."""
    _umowa(klient, csrf_sesji)
    _stopa(klient, csrf_sesji)
    lista_id = _utworz(klient, csrf_sesji, TOKEN + "u", ustawienia)
    odmowa = _pozycja(klient, csrf_sesji, TOKEN + "q", lista_id, _id_umowy(ustawienia), godziny="90")
    assert "komunikat-blad" in odmowa.text, odmowa.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM pozycja_listy_plac") == [(0,)]

    poprawka = _pozycja(klient, csrf_sesji, TOKEN + "q", lista_id, _id_umowy(ustawienia))
    assert "Dodano pozycję" in poprawka.text, poprawka.text
    assert wiersze(ustawienia, "SELECT netto FROM pozycja_listy_plac") == [("4420.43",)]


def test_udana_pozycja_zostaje_na_ekranie_z_odsylaczem(klient, konto, csrf_sesji, ustawienia):
    """Potwierdzenie z numerem listy i kwotami nie przeładowuje widoku: przeładowanie zgubiłoby wynik, więc zostaje
    na ekranie z odsyłaczem „Odśwież widok” do tej samej listy."""
    _umowa(klient, csrf_sesji)
    _stopa(klient, csrf_sesji)
    lista_id = _utworz(klient, csrf_sesji, TOKEN + "u", ustawienia)
    odp = _pozycja(klient, csrf_sesji, TOKEN + "h", lista_id, _id_umowy(ustawienia))
    assert "Dodano pozycję" in odp.text, odp.text
    assert "HX-Refresh" not in odp.headers
    assert f'href="{URL}?lista={lista_id}"' in odp.text


def test_pozycja_na_starszej_liscie_odsyla_do_niej_a_nie_do_najnowszej(klient, konto, csrf_sesji, ustawienia):
    """Lista A jest starsza, B nowsza (inny miesiąc). Po pozycji na A link „Odśwież widok” wskazuje A.
    Bez `?lista=` widok pokazałby B, a „Zatwierdź” zatwierdziłby niepełną B."""
    _umowa(klient, csrf_sesji)
    _stopa(klient, csrf_sesji)
    lista_a = _utworz(klient, csrf_sesji, TOKEN + "a", ustawienia)
    utworz_b = klient.post(
        f"{URL}/utworz",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "b",
            "miesiac": "2026-12",
            "data_wyplaty": "2027-01-10",
            "numer": "12/2026",
            "nieobecnosci": "brak",
        },
    )
    assert "Utworzono listę płac" in utworz_b.text, utworz_b.text
    odp = _pozycja(klient, csrf_sesji, TOKEN + "p", lista_a, _id_umowy(ustawienia))
    assert "Dodano pozycję" in odp.text, odp.text
    assert f'href="{URL}?lista={lista_a}"' in odp.text
    assert wiersze(ustawienia, "SELECT lista_plac_id FROM pozycja_listy_plac") == [(lista_a,)]


def test_przycisk_zatwierdzenia_nazywa_liste_numerem_i_miesiacem(klient, konto, csrf_sesji, ustawienia):
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)

    odp = klient.get(f"{URL}?lista={lista_id}")

    assert "Zatwierdź listę nr 11/2026 za 2026-11" in odp.text


def test_strona_pokazuje_rodzaj_pozycji_a_brak_z_numerem_i_osobne_pole_numeru(klient, konto, csrf_sesji, ustawienia):
    """Kolumna „Rodzaj” pokazuje rodzaj pozycji. Pozycja bez rodzaju (sprzed migracji 0343)
    pokazuje „brak (wpisz), pozycja nr N”. Formularz wpisu rodzaju ma pole numeru z prefiksem `rodzaj-`, a na stronie
    jest jedno pole o id `pozycja_id` (formularz usuwania), nie dwa."""
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)
    pozycja_id = wiersze(ustawienia, "SELECT id FROM pozycja_listy_plac")[0][0]
    polaczenie = db.polacz(ustawienia.cfg.sciezka("baza_danych"))
    try:
        polaczenie.execute("UPDATE pozycja_listy_plac SET rodzaj_umowy = NULL WHERE id = ?", (pozycja_id,))
        polaczenie.commit()
    finally:
        polaczenie.close()

    strona = klient.get(f"{URL}?lista={lista_id}")

    assert f"brak (wpisz), pozycja nr {pozycja_id}" in strona.text
    assert strona.text.count('id="pozycja_id"') == 1, strona.text
    assert 'id="rodzaj-pozycja_id"' in strona.text


def test_przycisk_zaksiegowania_nazywa_zatwierdzona_liste_numerem_i_miesiacem(klient, konto, csrf_sesji, ustawienia):
    """Przycisk „Zaksięguj” ma ten sam wzór nazwy co „Zatwierdź” (numer i miesiąc listy z widoku), więc po zatwierdzeniu pokazuje to samo."""
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)
    odp = klient.post(f"{URL}/zatwierdz", data={"csrf": csrf_sesji, "lista_id": str(lista_id), "token_operacji": TOKEN + "zk"})
    assert "Zatwierdzono listę płac" in odp.text, odp.text

    odp = klient.get(f"{URL}?lista={lista_id}")

    assert "Zaksięguj listę nr 11/2026 za 2026-11" in odp.text


def _udaj_pozycje_sprzed_0343(ustawienia, pozycja_id: int) -> None:
    """Pozycja sprzed migracji 0343 ma `autorskie` = 0, a KUP z praw autorskich zostaje (liczył się przy naliczeniu)."""
    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        conn.execute("UPDATE pozycja_listy_plac SET autorskie = '0' WHERE id = ?", (pozycja_id,))
        conn.commit()
    finally:
        conn.close()


@pokrywa_mutacje("ustaw_autorskie_pozycji_listy_plac")
def test_brutto_z_praw_autorskich_ze_strony_wpisuje_kwote_i_odmawia_ponad_brutto(klient, konto, csrf_sesji, ustawienia):
    """Pozycja 6000,00 z KUP twórcy, brutto z praw autorskich zerowane jak po migracji 0343. Ponad brutto pozycji
    (7000,00) to odmowa bez śladu; 1000,00 zapisuje się w `autorskie` i w dzienniku z dawną wartością zero."""
    _umowa(klient, csrf_sesji, kup="tworca")
    _stopa(klient, csrf_sesji)
    lista_id = _utworz(klient, csrf_sesji, TOKEN + "u", ustawienia)
    odp = klient.post(
        f"{URL}/pozycja",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "p",
            "lista_id": str(lista_id),
            "umowa_id": str(_id_umowy(ustawienia)),
            "brutto": "6000,00",
            "data_rachunku": "",
            "autorskie": "1000,00",
        },
    )
    assert "Dodano pozycję" in odp.text, odp.text
    pozycja_id = wiersze(ustawienia, "SELECT id FROM pozycja_listy_plac")[0][0]
    _udaj_pozycje_sprzed_0343(ustawienia, pozycja_id)

    odp = klient.post(
        f"{URL}/pozycja-autorskie",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "pa1", "pozycja_id": str(pozycja_id), "kwota": "7000,00"},
    )
    assert "komunikat-blad" in odp.text, odp.text
    assert "jest większe od brutto pozycji" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT autorskie FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)) == [("0",)]

    odp = klient.post(
        f"{URL}/pozycja-autorskie",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "pa2", "pozycja_id": str(pozycja_id), "kwota": "1000,00"},
    )
    assert "Wpisano brutto z praw autorskich" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT autorskie FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)) == [("1000.00",)]
    assert wiersze(
        ustawienia,
        "SELECT json_extract(dane_przed, '$.autorskie'), json_extract(dane_po, '$.autorskie') "
        "FROM dziennik_zdarzen WHERE operacja = 'pozycja_listy_plac_autorskie'",
    ) == [("0", "1000.00")]


@pokrywa_mutacje("ustaw_autorskie_pozycji_listy_plac")
def test_autorskie_ponowny_zapis_po_innej_kwocie_zostawia_pierwsza(klient, konto, csrf_sesji, ustawienia):
    """A, B, A z jednym tokenem. Trzeci zapis to nowy zapis, a nie powtórka wyniku B, więc w bazie zostaje kwota A.

    Warunek przyjęcia (`uslugi/place.py::ustaw_autorskie_pozycji_listy_plac`): 2 × KUP − kwota ≤ 0,01 zł. KUP przy
    naliczeniu z 1000,00 zł autorskich to 50 % z (1000,00 zł minus składki na tę część), czyli najwyżej 500,00 zł,
    więc 2 × KUP ≤ 1000,00 zł i kwota 1000,00 zł przechodzi. Kwota 700,00 zł odpada: 2 × KUP − 700 = 300 − składki,
    a składki na tę część są poniżej 300 zł (przy stawce pracowniczej 13,71 % z 1000 zł to 137,10 zł), więc odmowa. Dlatego B to
    1200,00 zł: większa od A, więc też przechodzi (warunek jest monotoniczny w kwocie).

    Bez `ustawia_stan` trzeci zapis to powtórka wyniku B bez zapisu, więc w bazie zostaje kwota B (1200,00 zł)."""
    _umowa(klient, csrf_sesji, kup="tworca")
    _stopa(klient, csrf_sesji)
    lista_id = _utworz(klient, csrf_sesji, TOKEN + "u", ustawienia)
    odp = klient.post(
        f"{URL}/pozycja",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "p",
            "lista_id": str(lista_id),
            "umowa_id": str(_id_umowy(ustawienia)),
            "brutto": "6000,00",
            "data_rachunku": "",
            "autorskie": "1000,00",
        },
    )
    assert "Dodano pozycję" in odp.text, odp.text
    pozycja_id = wiersze(ustawienia, "SELECT id FROM pozycja_listy_plac")[0][0]
    _udaj_pozycje_sprzed_0343(ustawienia, pozycja_id)

    for kwota in ("1000,00", "1200,00", "1000,00"):
        odp = klient.post(
            f"{URL}/pozycja-autorskie",
            data={"csrf": csrf_sesji, "token_operacji": TOKEN + "pa", "pozycja_id": str(pozycja_id), "kwota": kwota},
        )
        assert odp.status_code == 200 and "Wpisano brutto z praw autorskich" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT autorskie FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)) == [("1000.00",)]


@pokrywa_mutacje("ustaw_podstawe_chorobowej_pozycji")
def test_podstawa_chorobowa_ze_strony_wpisuje_zgodna_i_odmawia_niezgodnej(klient, konto, csrf_sesji, ustawienia):
    """Zlecenie z dobrowolnym chorobowym i pozycja 20 000 zł ze składką 490,00 zł (20 000 × 2,45 %), podstawa wyzerowana
    jak przed migracją 0476. Podstawa 3000,00 zł daje 3000 × 2,45 % = 73,50 zł, więc strona odmawia i nic nie zapisuje.
    Podstawa 20000,00 zł zgadza się ze składką: zapis w `podstawa_chorobowa` i wpis w dzienniku z wartością przed zapisem."""
    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        kontekst = kontekst_testowy("przygotowanie podstawy chorobowej")
        _stopa_od_2025(ustawienia.cfg, conn, kontekst)
        umowa_id = _osoba(
            ustawienia.cfg,
            conn,
            kontekst,
            1,
            rodzaj="umowa_zlecenia",
            kod_tytulu="041100",
            kup="procent20",
            dobrowolne_chorobowe=True,
            naleznosc_umowy_tekst="30000,00",
            obowiazuje_od_tekst="2026-01-01",
        )
        _lista_z_pozycjami(
            ustawienia.cfg, conn, kontekst, miesiac="2026-08", wyplata="2026-09-10", numer="8/2026-A",
            pozycje=[(umowa_id, "20000")],
        )
        conn.execute("UPDATE pozycja_listy_plac SET podstawa_chorobowa = NULL")
        conn.commit()
    finally:
        conn.close()
    pozycja_id = wiersze(ustawienia, "SELECT id FROM pozycja_listy_plac")[0][0]

    odp = klient.post(
        f"{URL}/pozycja-podstawa-chorobowa",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "pc1", "pozycja_id": str(pozycja_id), "podstawa": "3000,00"},
    )
    assert "komunikat-blad" in odp.text, odp.text
    assert "Podstawa nie pasuje do składki" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT podstawa_chorobowa FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)) == [
        (None,)
    ]

    odp = klient.post(
        f"{URL}/pozycja-podstawa-chorobowa",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "pc2", "pozycja_id": str(pozycja_id), "podstawa": "20000,00"},
    )
    assert "Wpisano podstawę chorobową" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT podstawa_chorobowa FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)) == [
        ("20000.00",)
    ]
    assert wiersze(
        ustawienia,
        "SELECT json_extract(dane_przed, '$.podstawa_chorobowa'), json_extract(dane_po, '$.podstawa_chorobowa') "
        "FROM dziennik_zdarzen WHERE operacja = 'pozycja_listy_plac_podstawa_chorobowa'",
    ) == [(None, "20000.00")]


def _zwolnij_fp(ustawienia) -> None:
    """Zwolnienie z FP i FGŚP od 1.06.2026: plan zmienia FGŚP z 6,00 zł (0,10 % z 6000,00 zł) na 0,00 zł."""
    umowa_id = _id_umowy(ustawienia)
    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        uslugi_place.skoryguj_umowe_placowa(
            ustawienia.cfg,
            conn,
            kontekst=kontekst_testowy("zwolnienie FP przed przeliczeniem strony"),
            umowa_id=umowa_id,
            rodzaj="umowa_o_prace",
            obowiazuje_od_tekst="2026-01-01",
            obowiazuje_do_tekst=None,
            wynagradzany=True,
            kod_tytulu="011000",
            kup="podstawowe",
            pit2=True,
            ppk="nie_uczestniczy",
            dobrowolne_chorobowe=False,
            wymiar_etatu="1/1",
            pit2_platnikow=1,
            wniosek_31c=False,
            zwolnienie_fp="powrot_z_urlopu",
            zwolnienie_fp_data="2026-06-01",
        )
        conn.commit()
    finally:
        conn.close()


@pokrywa_mutacje("przelicz_liste_plac")
def test_podglad_przeliczenia_na_stronie_pokazuje_plan_bez_zapisu(klient, konto, csrf_sesji, ustawienia):
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)
    _zwolnij_fp(ustawienia)

    odp = klient.post(f"{URL}/przelicz", data={"csrf": csrf_sesji, "lista_id": str(lista_id)})

    assert odp.status_code == 200, odp.text
    assert "Podgląd przeliczenia listy płac nr" in odp.text, odp.text
    assert "Anna Testowa, umowa o pracę, od 01.01.2026" in odp.text, odp.text
    assert "FGŚP: 6,00 zł → 0,00 zł" in odp.text, odp.text
    assert 'name="kod" value="' in odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'lista_plac_przeliczona'") == [(0,)]
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM pozycja_listy_plac WHERE lista_plac_id = ?", (lista_id,)) == [(1,)]
    assert "Przelicz listę" in klient.get(f"{URL}?lista={lista_id}").text


@pokrywa_mutacje("zatwierdz_przeliczenie_listy_plac")
def test_zatwierdzenie_przeliczenia_zapisuje_dokladnie_plan_z_podgladu(klient, konto, csrf_sesji, ustawienia):
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)
    _zwolnij_fp(ustawienia)
    podglad = klient.post(f"{URL}/przelicz", data={"csrf": csrf_sesji, "lista_id": str(lista_id)})
    kod = re.search(r'name="kod" value="([^"]+)"', podglad.text).group(1)

    odp = klient.post(
        f"{URL}/przelicz/zatwierdz",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "pz", "lista_id": str(lista_id), "kod": kod},
    )

    assert odp.status_code == 200, odp.text
    assert f"Zapisano przeliczenie listy płac nr {lista_id}. Lista nie jest zatwierdzona." in odp.text, odp.text
    assert "przeliczona: nowa pozycja nr" in odp.text, odp.text
    assert odp.headers.get("HX-Refresh") == "true"
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'lista_plac_przeliczona'") == [(1,)]
    assert wiersze(ustawienia, "SELECT status FROM lista_plac WHERE id = ?", (lista_id,)) == [("roboczy",)]


def test_zatwierdzenie_z_nieaktualnym_kodem_odmawia_i_pokazuje_swiezy_plan(klient, konto, csrf_sesji, ustawienia):
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)
    _zwolnij_fp(ustawienia)
    podglad = klient.post(f"{URL}/przelicz", data={"csrf": csrf_sesji, "lista_id": str(lista_id)})
    kod = re.search(r'name="kod" value="([^"]+)"', podglad.text).group(1)

    odp = klient.post(
        f"{URL}/przelicz/zatwierdz",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "pz", "lista_id": str(lista_id), "kod": "nieaktualny"},
    )

    assert odp.status_code == 409, odp.text
    assert "Stan zmienił się od podglądu, więc nic nie zapisano" in odp.text, odp.text
    assert odp.headers.get("HX-Refresh") is None
    # Odmowa niesie świeży plan: ten sam kod, z którego wolno zatwierdzić ponownie.
    assert f'name="kod" value="{kod}"' in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'lista_plac_przeliczona'") == [(0,)]


def test_powtorka_zatwierdzenia_przeliczenia_nie_zapisuje_drugi_raz(klient, konto, csrf_sesji, ustawienia):
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)
    _zwolnij_fp(ustawienia)
    podglad = klient.post(f"{URL}/przelicz", data={"csrf": csrf_sesji, "lista_id": str(lista_id)})
    kod = re.search(r'name="kod" value="([^"]+)"', podglad.text).group(1)
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN + "pz", "lista_id": str(lista_id), "kod": kod}

    pierwsze = klient.post(f"{URL}/przelicz/zatwierdz", data=dane)
    drugie = klient.post(f"{URL}/przelicz/zatwierdz", data=dane)

    assert pierwsze.status_code == 200, pierwsze.text
    assert drugie.status_code == 200, drugie.text
    assert "nic nie zapisano drugi raz" in drugie.text, drugie.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'lista_plac_przeliczona'") == [(1,)]


def _zapisz_pozycje_bez_skladek_fp(ustawienia, lista_id: int) -> None:
    """Stan pozycji wpisanej bez stawek z ustawy budżetowej: FP, FS i FGŚP zero z flagą, koszt bez tych składek.
    Stawki na 2026 są w rejestrze, więc ścieżki bez stawek tu się nie przechodzi. Tę ścieżkę pokrywa
    `test_place_ksiegowanie.py`, a tutaj ustawia się wprost jej wynik w bazie."""
    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        pozycje = conn.execute(
            "SELECT id, fp_fs, fgsp, koszt_pracodawcy FROM pozycja_listy_plac WHERE lista_plac_id = ?", (lista_id,)
        ).fetchall()
        for pozycja_id, fp, fgsp, koszt in pozycje:
            koszt_bez = (Decimal(koszt) - Decimal(fp) - Decimal(fgsp)).quantize(Decimal("0.01"))
            conn.execute(
                "UPDATE pozycja_listy_plac SET fp_fs = '0.00', fgsp = '0.00', koszt_pracodawcy = ?, "
                "skladki_fp_fgsp_nieznane = 1 WHERE id = ?",
                (str(koszt_bez), pozycja_id),
            )
        conn.commit()
    finally:
        conn.close()


@pokrywa_mutacje("przelicz_fp_fgsp_listy")
def test_przelicz_fp_fgsp_na_stronie_dopisuje_skladki_i_zostawia_netto(klient, konto, csrf_sesji, ustawienia):
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)
    [(fp, fgsp, koszt, netto)] = wiersze(ustawienia, "SELECT fp_fs, fgsp, koszt_pracodawcy, netto FROM pozycja_listy_plac")
    _zapisz_pozycje_bez_skladek_fp(ustawienia, lista_id)
    assert wiersze(ustawienia, "SELECT skladki_fp_fgsp_nieznane FROM pozycja_listy_plac") == [(1,)]

    odp = klient.post(
        f"{URL}/przelicz-fp-fgsp",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "fp", "lista_id": str(lista_id)},
    )

    assert odp.status_code == 200, odp.text
    assert f"Dopisano składki FP, FS i FGŚP 1 pozycjom listy płac nr {lista_id}." in odp.text, odp.text
    [(flaga, fp_po, fgsp_po, koszt_po, netto_po)] = wiersze(
        ustawienia, "SELECT skladki_fp_fgsp_nieznane, fp_fs, fgsp, koszt_pracodawcy, netto FROM pozycja_listy_plac"
    )
    assert flaga == 0
    assert Decimal(fp_po) > 0 and Decimal(fgsp_po) > 0
    # Przy tych samych stawkach przeliczenie odtwarza składki sprzed wyzerowania, a netto zostaje.
    assert (Decimal(fp_po), Decimal(fgsp_po), Decimal(koszt_po), Decimal(netto_po)) == (
        Decimal(fp), Decimal(fgsp), Decimal(koszt), Decimal(netto)
    )
    assert wiersze(
        ustawienia, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'lista_plac_fp_fgsp_przeliczona'"
    ) == [(1,)]


def test_spis_pozycji_w_cli_oznacza_pozycje_bez_skladek(klient, konto, csrf_sesji, ustawienia, podmiot_web, capsys):
    # `place lista pozycje` ma mówić, że FP, FS i FGŚP nie są policzone, i podać polecenie przeliczenia. Pozycja
    # bez składek bez tego zdania wygląda jak kompletna, a koszt pracodawcy jest niższy o te składki.
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)
    _zapisz_pozycje_bez_skladek_fp(ustawienia, lista_id)

    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "place", "lista", "pozycje", "--lista", str(lista_id))

    assert kod == 0, wyjscie
    assert "składki FP, FS i FGŚP nie są policzone" in wyjscie, wyjscie
    assert f"place lista przelicz-fp-fgsp --lista {lista_id}" in wyjscie, wyjscie


def test_strona_pokazuje_zdanie_o_dniach_przed_praca_pod_polem(klient, konto, csrf_sesji, ustawienia):
    # Zdanie stoi jako akapit pod polem dni u innych płatników, a nie tylko w podpowiedzi pola. Przed poprawką
    # ten tekst był wyłącznie w podpowiedzi, którą strona chowa po wpisaniu wartości.
    lista_id = _utworz(klient, csrf_sesji, TOKEN + "zd", ustawienia)
    strona = klient.get(f"{URL}?lista={lista_id}")
    zdanie = '<p class="przytlumiony">Wlicz też dni chorobowego u Ciebie przed rozpoczęciem pracy w programie'
    pole_dni = strona.text.index('name="dni_u_innych"')
    assert pole_dni < strona.text.index(zdanie) < strona.text.index('name="podstawa_przejeta"')


def test_nieobecnosc_ze_strony_mowi_ze_brutto_obejmuje_chorobowe(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Po zapisie nieobecności strona mówi to samo co okno i CLI: brutto pozycji obejmuje wynagrodzenie za czas
    choroby wpisane na tej liście. Przed poprawką komunikat strony tego zdania nie zawierał."""
    _umowa(klient, csrf_sesji, od="2025-01-01")
    _stopa(klient, csrf_sesji)
    kontekst = kontekst_testowy("nieobecnosc ze strony, zdanie o brutto")
    anna = _id_umowy(ustawienia)
    _historia_12(ustawienia.cfg, baza_ksiegowa, kontekst, anna)
    lista_id = _utworz(klient, csrf_sesji, TOKEN + "b", ustawienia, nieobecnosci="wystepuja")
    _ewidencja_uslugi(ustawienia.cfg, baza_ksiegowa, kontekst, lista_id, anna)
    baza_ksiegowa.commit()

    odp = klient.post(
        f"{URL}/nieobecnosc",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "bn",
            "lista_id": str(lista_id),
            "umowa_id": str(anna),
            "okres_od": "2026-11-01",
            "okres_do": "2026-11-10",
            "przyczyna": "brak",
            "czas_pracy": czas_pracy_tak("2026-11"),
            "dni_u_innych": "0",
            "podstawa_przejeta": "",
        },
    )
    assert "Dopisano nieobecność" in odp.text, odp.text
    assert "Brutto obejmuje wynagrodzenie chorobowe wpisane na tej liście." in odp.text
