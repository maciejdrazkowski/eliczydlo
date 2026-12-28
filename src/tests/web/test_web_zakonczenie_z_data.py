"""Zakończenie działalności na stronie remanentów, gdy config ma już `data_zakonczenia`.

Spis z natury na dzień zakończenia i wykaz składników są dostępne dopiero z datą w configu.
Remanent początkowy roku zakończenia wpisuje test przez `baza_ksiegowa`, bo spis bez początku
roku odmawia. Wartości liczone ręcznie: 1 × 4 000 zł przy VAT 23 % (920 zł) i 2 × 500 zł przy
VAT 8 % (80 zł), razem 5 000 zł wartości i 1 000 zł podatku należnego."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import config as core_config
from eliczydlo.kpir import model as kpir_model
from eliczydlo.web.formaty import kwota
from eliczydlo.web.ustawienia import UstawieniaWeb, ustawienia_kont
from tests.web.dane_testowe import ROK
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import KLUCZ_SESJI, KLUCZ_TOTP, zaloguj

TOKEN = "token-spisu-zakonczenia-0123456789"
FRAZA_ZAPISU = "ZAPISZ ZAKOŃCZENIE"
FRAZA_SPISU = "ZAPISZ SPIS ZAKOŃCZENIA"
KONIEC = "2026-12-31"


@pytest.fixture
def ustawienia(podmiot_web: Path, zegar) -> UstawieniaWeb:
    """Config z datą zakończenia wklejoną tak, jak robi to właściciel po `dzialalnosc zakonczenie`."""
    tekst = podmiot_web.read_text(encoding="utf-8")
    assert "[dzialalnosc]\n" in tekst
    podmiot_web.write_text(
        tekst.replace("[dzialalnosc]\n", f"[dzialalnosc]\ndata_zakonczenia = {KONIEC}\n", 1),
        encoding="utf-8",
    )
    cfg = core_config.wczytaj(sciezka_config=podmiot_web)
    return UstawieniaWeb(
        cfg=cfg,
        konta=ustawienia_kont(cfg),
        klucz_totp=KLUCZ_TOTP,
        klucz_sesji=KLUCZ_SESJI,
        zegar=zegar,
    )


def _zasiej_poczatkowy(baza) -> None:
    kpir_model.zapisz_remanent_poczatkowy(
        baza, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0"), pozycje=[]
    )


def _remanent_koncowy(baza) -> tuple[str, str] | None:
    wiersz = baza.execute("SELECT data, wartosc FROM remanent WHERE typ = 'koncowy'").fetchone()
    return None if wiersz is None else (wiersz[0], wiersz[1])


def test_strona_pokazuje_wykaz_i_formularz_spisu_gdy_data_jest(klient, konto, zegar, ustawienia):
    zaloguj(klient, zegar)

    odp = klient.get("/remanenty")

    assert odp.status_code == 200
    assert f"Działalność kończy się {KONIEC}" in odp.text
    assert "Wykaz składników majątku" in odp.text
    # Formularz spisu najpierw idzie do podglądu; zapis jest dopiero na podglądzie.
    assert re.search(r'action="/remanenty/zakonczenie/spis/podglad(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)


def test_zapis_zakonczenia_gdy_data_juz_jest_w_configu_to_odmowa(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/remanenty/zakonczenie/data",
        data={"csrf": csrf, "token_operacji": TOKEN + "z", "data": "2026-06-30", "potwierdzenie": FRAZA_ZAPISU},
    )

    assert odp.status_code != 200
    assert baza_ksiegowa.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'dzialalnosc_zakonczenie'"
    ).fetchone()[0] == 0


@pokrywa_mutacje("zapisz_spis_zakonczenia")
def test_spis_zakonczenia_liczy_wartosc_i_vat_z_pozycji(klient, konto, zegar, ustawienia, baza_ksiegowa):
    _zasiej_poczatkowy(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/remanenty/zakonczenie/spis",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "pozycje": "Towar A:1:szt:4000:23:oba\nTowar B:2:szt:500:8:oba\n",
            "potwierdzenie": FRAZA_SPISU,
        },
    )

    assert odp.status_code == 200, odp.text
    assert kwota(Decimal("5000")) in odp.text and kwota(Decimal("1000")) in odp.text
    data, wartosc = _remanent_koncowy(baza_ksiegowa)
    assert data == KONIEC
    assert Decimal(wartosc) == Decimal("5000")
    stawki = [
        r[0]
        for r in baza_ksiegowa.execute(
            "SELECT p.stawka_vat FROM pozycja_remanentu p JOIN remanent r ON r.id = p.remanent_id "
            "WHERE r.typ = 'koncowy' ORDER BY p.id"
        )
    ]
    assert stawki == ["23", "8"]


def test_spis_bez_zgody_na_pusty_i_bez_pozycji_nie_zapisuje(klient, konto, zegar, ustawienia, baza_ksiegowa):
    _zasiej_poczatkowy(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/remanenty/zakonczenie/spis",
        data={"csrf": csrf, "token_operacji": TOKEN + "b", "pozycje": "", "potwierdzenie": FRAZA_SPISU},
    )

    assert odp.status_code != 200
    assert _remanent_koncowy(baza_ksiegowa) is None


def test_spis_z_pusta_zgoda_zapisuje_zero(klient, konto, zegar, ustawienia, baza_ksiegowa):
    _zasiej_poczatkowy(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/remanenty/zakonczenie/spis",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN + "p",
            "pozycje": "",
            "spis_pusty": "tak",
            "potwierdzenie": FRAZA_SPISU,
        },
    )

    assert odp.status_code == 200, odp.text
    _, wartosc = _remanent_koncowy(baza_ksiegowa)
    assert Decimal(wartosc) == Decimal("0")


def test_spis_z_pozycja_bez_stawki_vat_nie_zapisuje(klient, konto, zegar, ustawienia, baza_ksiegowa):
    _zasiej_poczatkowy(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/remanenty/zakonczenie/spis",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN + "v",
            "pozycje": "Towar:1:szt:4000",
            "potwierdzenie": FRAZA_SPISU,
        },
    )

    assert odp.status_code != 200
    assert _remanent_koncowy(baza_ksiegowa) is None


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_spolka_cywilna_z_data_pyta_o_kwote_wspolnikom_zanim_pokaze_wykaz(klient, konto, zegar, ustawienia):
    """Spółka cywilna z datą w configu: strona się otwiera, jest formularz spisu i pole kwoty wypłaconej
    wspólnikom (art. 24 ust. 3a ustawy o PIT). Bez kwoty tabeli wykazu nie ma, bo program nie zna wypłaty."""
    zaloguj(klient, zegar)

    odp = klient.get("/remanenty")

    assert odp.status_code == 200, odp.text
    assert f"Działalność kończy się {KONIEC}" in odp.text
    assert re.search(r'action="/remanenty/zakonczenie/spis/podglad(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)
    assert 'name="wyplacone"' in odp.text
    assert "Brak składników majątku na dzień zakończenia." not in odp.text


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_spolka_cywilna_wykaz_z_kwota_wspolnikom_wypisuje_kwote(klient, konto, zegar, ustawienia):
    """Z kwotą 250,50 zł w zapytaniu wykaz się pokazuje, a pod tabelą stoi ta kwota (art. 24 ust. 3a PIT)."""
    zaloguj(klient, zegar)

    odp = klient.get("/remanenty", params={"wyplacone": "250,50"})

    assert odp.status_code == 200, odp.text
    assert "Brak składników majątku na dzień zakończenia." in odp.text
    assert "Wypłacone środki pieniężne należne wspólnikom na dzień zakończenia: 250,50 zł." in odp.text


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_spolka_cywilna_spis_zakonczenia_zapisuje_remanent_przez_strone(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Ręcznie: towar 1 000 zł przy 23 % daje VAT 230 zł; narzędzie 300 zł bez VAT wchodzi do remanentu.
    Remanent 1 000 + 300 = 1 300 zł."""
    _zasiej_poczatkowy(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/remanenty/zakonczenie/spis",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN + "s",
            "pozycje": "Towar:1:szt:1000:23:oba\nNarzedzie:1:szt:300:-:remanent\n",
            "potwierdzenie": FRAZA_SPISU,
        },
    )

    assert odp.status_code == 200, odp.text
    assert kwota(Decimal("230")) in odp.text
    data, wartosc = _remanent_koncowy(baza_ksiegowa)
    assert data == KONIEC
    assert Decimal(wartosc) == Decimal("1300")


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
@pytest.mark.parametrize(
    ("zla_kwota", "odmowa"),
    [
        ("abc", "nie jest poprawną kwotą"),
        ("1.250", "można czytać na dwa sposoby"),
        ("-5", "nie mogą być ujemne"),
    ],
)
def test_spolka_cywilna_zla_kwota_wspolnikom_to_400_z_odmowa_i_wpisana_wartoscia(
    klient, konto, zegar, ustawienia, zla_kwota, odmowa
):
    """Błędna kwota w zapytaniu to 400 z treścią odmowy przy formularzu, a wpisany tekst wraca w polu.
    Wykaz się nie pokazuje, bo bez poprawnej kwoty program go nie policzy."""
    zaloguj(klient, zegar)

    odp = klient.get("/remanenty", params={"wyplacone": zla_kwota})

    assert odp.status_code == 400, odp.text
    assert odmowa in odp.text
    assert f'name="wyplacone" value="{zla_kwota}"' in odp.text
    assert "Brak składników majątku na dzień zakończenia." not in odp.text


def test_jdg_kwota_wspolnikom_to_400_z_odmowa(klient, konto, zegar, ustawienia):
    """JDG nie ma wspólników: kwota w zapytaniu to odmowa z treścią, a nie błąd strony."""
    zaloguj(klient, zegar)

    odp = klient.get("/remanenty", params={"wyplacone": "5"})

    assert odp.status_code == 400, odp.text
    assert "dotyczy tylko spółki cywilnej" in odp.text
    assert "Brak składników majątku na dzień zakończenia." not in odp.text


def test_podglad_spisu_pokazuje_wartosc_i_vat_bez_zapisu(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Podgląd spisu przed zapisem: pozycja „Towar:1:szt:4000:23:oba” (1 szt × 4000 zł, VAT 23 %). Wartość
    w remanencie 4000 zł, podatek należny VAT 4000 × 23 % = 920 zł. Strona pokazuje obie kwoty, a remanent
    końcowy nie powstaje, dopóki nie przyjdzie zapis z frazą."""
    _zasiej_poczatkowy(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/remanenty/zakonczenie/spis/podglad",
        data={"csrf": csrf, "pozycje": "Towar:1:szt:4000:23:oba"},
    )

    assert odp.status_code == 200, odp.text
    assert kwota(Decimal("4000")) in odp.text
    assert kwota(Decimal("920")) in odp.text
    assert re.search(r'action="/remanenty/zakonczenie/spis(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)
    assert _remanent_koncowy(baza_ksiegowa) is None


def test_podglad_spisu_z_zla_pozycja_odmawia_bez_zapisu(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Pozycja bez stawki VAT („Towar:1:szt:4000”) to odmowa na podglądzie, a nie formularz do zapisu."""
    _zasiej_poczatkowy(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/remanenty/zakonczenie/spis/podglad",
        data={"csrf": csrf, "pozycje": "Towar:1:szt:4000"},
    )

    assert odp.status_code == 400, odp.text
    assert not re.search(r'action="/remanenty/zakonczenie/spis(?:\?[^"]*)?"', odp.text)
    assert _remanent_koncowy(baza_ksiegowa) is None


@pytest.mark.parametrize(
    "dane",
    [{"pozycje": ""}, {"pozycje": "Towar:1:szt:4000:23:oba", "spis_pusty": "on"}],
    ids=["brak_pozycji_bez_zgody", "pozycje_razem_z_zgoda"],
)
def test_podglad_spisu_bez_zgodnosci_pozycji_i_pustego_spisu_odmawia_400(
    klient, konto, zegar, ustawienia, baza_ksiegowa, dane
):
    """Podgląd ma tę samą regułę co zapis: brak pozycji bez zgody i pozycje razem z zgodą to odmowa (400).
    Formularz zapisu nie wraca, a remanent nie powstaje.
    MUTACJA: usuń sprawdzenie `bool(wiersze) == spis_pusty` z `sumy_spisu` — test czerwienieje."""
    _zasiej_poczatkowy(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)

    odp = klient.post("/remanenty/zakonczenie/spis/podglad", data={"csrf": csrf, **dane})

    assert odp.status_code == 400, odp.text
    assert not re.search(r'action="/remanenty/zakonczenie/spis(?:\?[^"]*)?"', odp.text)
    assert _remanent_koncowy(baza_ksiegowa) is None


def test_spis_zakonczenia_przyjmuje_przecinek_i_po_odmowie_oddaje_wiersze(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Ilość 2,5 kg po 4,50 zł daje 2,5 × 4,50 = 11,25 zł, tak jak w formularzu remanentu. Wiersz `2,5x`
    odmawia, a wpisany tekst wraca do pola spisu zamiast znikać."""
    _zasiej_poczatkowy(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)

    zle = "Towar:2,5x:kg:4,50:23:oba"
    odp = klient.post(
        "/remanenty/zakonczenie/spis",
        data={"csrf": csrf, "token_operacji": TOKEN + "x", "pozycje": zle, "potwierdzenie": FRAZA_SPISU},
    )
    assert odp.status_code == 409
    assert zle in odp.text

    odp = klient.post(
        "/remanenty/zakonczenie/spis",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "pozycje": "Towar:2,5:kg:4,50:23:oba",
            "potwierdzenie": FRAZA_SPISU,
        },
    )
    assert odp.status_code == 200, odp.text
    assert kwota(Decimal("11.25")) in odp.text
    _data, wartosc = _remanent_koncowy(baza_ksiegowa)
    assert Decimal(wartosc) == Decimal("11.25")


def test_formularz_spisu_zakonczenia_ostrzega_o_nieodwracalnosci(klient, konto, zegar, ustawienia):
    zaloguj(klient, zegar)
    odp = klient.get("/remanenty")
    assert 'class="zakonczenie-spis nieodwracalne"' in odp.text
    assert "Zapis spisu jest NIEODWRACALNY." in odp.text
    # Przycisk formularza prowadzi do podglądu, a zapis z frazą jest dopiero na podglądzie.
    assert '<button type="submit">Sprawdź spis z natury na dzień zakończenia</button>' in odp.text
