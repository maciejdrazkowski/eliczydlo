"""Dziennik na stronie: dekret, storno, bilans otwarcia i stawka amortyzacji bilansowej.

Każdy POST woła te same polecenia co okno i CLI. Test sprawdza skutek w bazie (wiersz `dekret`,
zapisy `zapis` w groszach, wpis w dzienniku zdarzeń) i odmowę bez zapisu: dekret niezbilansowany,
pusta data, storno bez danych, bilans bez okresu. Ten sam formularz z innymi danymi to nowy zapis (skrót danych).

Ekran dziennika jest tylko dla spółki z o.o. (księgi handlowe), stąd `forma_prawna` = `sp_zoo`
w każdym teście: dla JDG strona odpowiada 404, co pokrywa osobny test ekranu.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from eliczydlo.ksiegi import dziennik, osoba
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import kontekst_testowy
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN, wiersze, zasiej_ksiegi

ADRES = "/ksiegi/dziennik"
TOKEN_DRUGI = "token-operacji-0f1e2d3c4b5a6978"
TOKEN_TRZECI = "token-operacji-8899aabbccddeeff"
TOKEN_CZWARTY = "token-operacji-1122334455667788"
TOKEN_PIATY = "token-operacji-99aabbccddeeff00"
TOKEN_WYCOFAJ = "token-operacji-5a4b3c2d1e0f9a8b"
TOKEN_PONOWIONY = "token-operacji-5a4b3c2d1e0f9988"


def _dekrety(ustawienia) -> int:
    return int(wiersze(ustawienia, "SELECT count(*) FROM dekret")[0][0])


def _zapisy_dekretu(ustawienia, dekret_id: int) -> list[tuple]:
    """Zapisy dekretu: konto, strona i kwota w złotych (w bazie w groszach ze znakiem)."""
    return [
        (konto, strona, f"{Decimal(grosze) / 100:.2f}")
        for konto, strona, grosze in wiersze(
            ustawienia,
            "SELECT konto_numer, strona, kwota_grosze FROM zapis WHERE dekret_id = ? ORDER BY lp",
            (dekret_id,),
        )
    ]


def _formularz_dekretu(**zmiany: object) -> dict[str, object]:
    """Poprawny dekret bilansujący się: Wn 130 = Ma 700, w dwóch pozycjach."""
    dane: dict[str, object] = {
        "data_operacji_tekst": "2026-06-01",
        "data_zaksiegowania_tekst": "2026-06-01",
        "opis_dekretu": "Wpłata testowa",
        "dokument_id_tekst": "",
        "typ_dowodu": "",
        "uzasadnienie_dowodu": "",
        "wykaz_dowodow": "",
        "konto": ["130", "700"],
        "strona": ["Wn", "Ma"],
        "kwota": ["100,00", "100,00"],
        "opis": ["", ""],
    }
    dane.update(zmiany)
    return dane


@pokrywa_mutacje("zaksieguj_dekret")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_zaksieguj_dekret_zapisuje_pozycje_i_wpis(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    dekrety_przed = _dekrety(ustawienia)
    zdarzenia_przed = int(wiersze(ustawienia, "SELECT count(*) FROM dziennik_zdarzen")[0][0])

    odp = klient.post(f"{ADRES}/zaksieguj", data={"csrf": csrf_sesji, "token_operacji": TOKEN, **_formularz_dekretu()})

    assert odp.status_code == 200
    assert "zaksięgowany" in odp.text
    assert _dekrety(ustawienia) == dekrety_przed + 1
    nowy_id = int(wiersze(ustawienia, "SELECT max(id) FROM dekret")[0][0])
    assert _zapisy_dekretu(ustawienia, nowy_id) == [("130", "Wn", "100.00"), ("700", "Ma", "100.00")]
    assert int(wiersze(ustawienia, "SELECT count(*) FROM dziennik_zdarzen")[0][0]) > zdarzenia_przed


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_zaksieguj_niezbilansowany_dekret_odmawia_bez_zapisu(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    dekrety_przed = _dekrety(ustawienia)

    odp = klient.post(
        f"{ADRES}/zaksieguj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_DRUGI, **_formularz_dekretu(kwota=["100,00", "90,00"])},
    )

    assert odp.status_code == 200
    assert "niezbilansowany" in odp.text
    assert _dekrety(ustawienia) == dekrety_przed


@pokrywa_mutacje("uzupelnij_dowod_dekretu")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_uzupelnienie_dowodu_zapisuje_pola_bez_zmiany_kwot_i_drugie_odmawia(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    # Ręcznie: dekret 100,00 zł (Wn 130, Ma 700) bez numeru dowodu, w otwartym okresie. Uzupełnienie daje
    # numer FZ/77, typ zewnętrzny obcy i datę dowodu; kwoty zostają 100,00 zł, a drugie uzupełnienie odmawia.
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    start = date.fromisoformat(str(wiersze(ustawienia, "SELECT min(data_od) FROM okres_obrotowy")[0][0]))
    operacja = start + timedelta(days=10)
    dekret_id = dziennik.zaksieguj(
        baza_ksiegowa,
        data_operacji=operacja,
        data_zaksiegowania=operacja,
        opis="zakup bez dowodu",
        pozycje=[
            PozycjaDekretu("130", "Wn", Decimal("100.00")),
            PozycjaDekretu("700", "Ma", Decimal("100.00")),
        ],
    )
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN_DRUGI,
        "dekret": str(dekret_id),
        "numer_dowodu": "FZ/77",
        "data_dowodu_tekst": operacja.isoformat(),
        "typ_dowodu": "zewnetrzny_obcy",
    }

    odp = klient.post(f"{ADRES}/dowod", data=dane)

    assert odp.status_code == 200
    assert "uzupełniony" in odp.text
    assert wiersze(ustawienia, "SELECT numer_dowodu, typ_dowodu FROM dekret_dowod WHERE dekret_id = ?", (dekret_id,)) == [
        ("FZ/77", "zewnetrzny_obcy")
    ]
    assert wiersze(ustawienia, "SELECT numer_dowodu FROM dekret WHERE id = ?", (dekret_id,)) == [(None,)]
    assert _zapisy_dekretu(ustawienia, dekret_id) == [("130", "Wn", "100.00"), ("700", "Ma", "100.00")]

    ponownie = klient.post(f"{ADRES}/dowod", data={**dane, "token_operacji": TOKEN_TRZECI})
    assert ponownie.status_code == 200
    assert "już uzupełnienie" in ponownie.text
    assert wiersze(ustawienia, "SELECT count(*) FROM dekret_uzupelnienie_dowodu")[0][0] == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_zaksieguj_pusta_data_odmawia_bez_zapisu(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    dekrety_przed = _dekrety(ustawienia)

    odp = klient.post(
        f"{ADRES}/zaksieguj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_TRZECI, **_formularz_dekretu(data_operacji_tekst="")},
    )

    assert "Uzupełnij" in odp.text
    assert _dekrety(ustawienia) == dekrety_przed


@pokrywa_mutacje("stornuj_dekret")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_storno_zapisuje_nowy_dekret_i_odmawia_bez_zapisu(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    dekret_do_storna = int(wiersze(ustawienia, "SELECT min(id) FROM dekret WHERE status = 'zatwierdzony'")[0][0])
    dekrety_przed = _dekrety(ustawienia)

    pusty = klient.post(
        f"{ADRES}/storno",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_CZWARTY,
            "dekret": str(dekret_do_storna),
            "data_zaksiegowania_tekst": "",
            "opis_storna": "Storno testowe",
        },
    )
    assert "Uzupełnij" in pusty.text
    assert _dekrety(ustawienia) == dekrety_przed

    odp = klient.post(
        f"{ADRES}/storno",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_PIATY,
            "dekret": str(dekret_do_storna),
            "data_zaksiegowania_tekst": "2026-06-30",
            "opis_storna": "Storno testowe",
        },
    )
    assert odp.status_code == 200
    assert "Storno zapisane" in odp.text
    assert _dekrety(ustawienia) == dekrety_przed + 1


@pokrywa_mutacje("wycofaj_wiersz_vat_zakupu")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_wycofaj_vat_odmawia_dekretu_bez_storna_i_nic_nie_zapisuje(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """G-1. Wycofanie wiersza VAT jest tylko po stornie. Dekret zatwierdzony (nie stornowany) odmawia komunikatem
    błędu w wyniku, z kodem 200 jak każda odmowa `akcje.uruchom` na tym ekranie, bez wpisu `rejestr_vat_zakup_wycofany`
    w dzienniku. Formularz jest na stronie dziennika."""
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    dekret = int(wiersze(ustawienia, "SELECT min(id) FROM dekret WHERE status = 'zatwierdzony'")[0][0])

    strona = klient.get(ADRES)
    assert 'action="/ksiegi/dziennik/wycofaj-vat"' in strona.text

    odp = klient.post(
        f"{ADRES}/wycofaj-vat",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_WYCOFAJ, "dekret": str(dekret)},
    )
    assert odp.status_code == 200, odp.text
    assert "komunikat-blad" in odp.text
    assert "nie jest stornowany" in odp.text
    assert "wycofany" not in odp.text
    assert "HX-Refresh" not in odp.headers
    assert int(
        wiersze(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_zakup_wycofany'")[0][0]
    ) == 0


@pokrywa_mutacje("wprowadz_bilans_otwarcia")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_bilans_otwarcia_bez_okresu_odmawia_bez_zapisu(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    dekrety_przed = _dekrety(ustawienia)
    zapisy_przed = wiersze(ustawienia, "SELECT count(*) FROM zapis")

    odp = klient.post(
        f"{ADRES}/bilans-otwarcia",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "okres": "",
            "opis_bilansu": "",
            "konto": ["130", "800"],
            "strona": ["Wn", "Ma"],
            "kwota": ["5000,00", "5000,00"],
        },
    )
    assert "Uzupełnij" in odp.text
    # Odmowa nie zostawia ani dekretu, ani wpisu w dzienniku zdarzeń.
    assert _dekrety(ustawienia) == dekrety_przed
    assert wiersze(ustawienia, "SELECT count(*) FROM zapis") == zapisy_przed


@pokrywa_mutacje("ustal_stawke_amortyzacji_bilansowej")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_stawka_bilansowa_zapisuje_sie_w_skladniku(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    baza_ksiegowa.execute(
        "INSERT INTO srodek_trwaly (nazwa, kst, data_przyjecia, wartosc_poczatkowa, "
        "stawka_amortyzacji_roczna, rodzaj_skladnika) VALUES ('Komputer', '491', '2026-02-01', '12000.00', '0.20', 'srodek_trwaly')"
    )
    baza_ksiegowa.commit()
    srodek_id = int(wiersze(ustawienia, "SELECT max(id) FROM srodek_trwaly")[0][0])

    odp = klient.post(
        f"{ADRES}/stawka",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN, "srodek": str(srodek_id), "stawka": "0,30",
            "umorzenie_poczatkowe_tekst": "0",
        },
    )

    assert odp.status_code == 200
    assert "zapisana" in odp.text
    assert wiersze(
        ustawienia, "SELECT stawka_amortyzacji_bilansowa FROM srodek_trwaly WHERE id = ?", (srodek_id,)
    ) == [("0.30",)]


def _otworz_okres(baza_ksiegowa, ustawienia, rok: int) -> None:
    """Okres kalendarzowy roku `rok` obok istniejących (test bilansu w drugim okresie i osoby bez okresu)."""
    uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa,
        kontekst=kontekst_testowy(reason="test: okres obrotowy strony", nip=ustawienia.cfg.firma_nip),
        nazwa=str(rok),
        data_od=date(rok, 1, 1),
        data_do=date(rok, 12, 31),
    )
    baza_ksiegowa.commit()


# --- odmowa i poprawka z tym samym tokenem: formularz nie zostaje zablokowany ---


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_zaksieguj_po_odmowie_zapisuje_sie_tym_samym_tokenem(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Pierwsza próba niezbilansowana (100,00 Wn, 90,00 Ma), poprawka na 100,00 z tym samym tokenem.
    Poprawka bilansuje się: Wn 100,00 = Ma 100,00, więc zapisuje się jeden dekret."""
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    dekrety_przed = _dekrety(ustawienia)

    odmowa = klient.post(
        f"{ADRES}/zaksieguj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_PONOWIONY, **_formularz_dekretu(kwota=["100,00", "90,00"])},
    )
    assert "niezbilansowany" in odmowa.text
    assert _dekrety(ustawienia) == dekrety_przed

    poprawka = klient.post(
        f"{ADRES}/zaksieguj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_PONOWIONY, **_formularz_dekretu()},
    )
    assert "zaksięgowany" in poprawka.text
    assert _dekrety(ustawienia) == dekrety_przed + 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_stawka_po_odmowie_zapisuje_sie_tym_samym_tokenem(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Stawka 1,30 jest poza przedziałem (0, 1] i odmawia przed zapisem; poprawka 0,30 z tym samym
    tokenem ma się zapisać. Przed poprawką token nie może zamykać się odmową."""
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    baza_ksiegowa.execute(
        "INSERT INTO srodek_trwaly (nazwa, kst, data_przyjecia, wartosc_poczatkowa, "
        "stawka_amortyzacji_roczna, rodzaj_skladnika) VALUES ('Komputer', '491', '2026-02-01', '12000.00', '0.20', 'srodek_trwaly')"
    )
    baza_ksiegowa.commit()
    srodek_id = int(wiersze(ustawienia, "SELECT max(id) FROM srodek_trwaly")[0][0])
    stawka_przed = wiersze(ustawienia, "SELECT stawka_amortyzacji_bilansowa FROM srodek_trwaly WHERE id = ?", (srodek_id,))

    odmowa = klient.post(
        f"{ADRES}/stawka",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN_PONOWIONY, "srodek": str(srodek_id), "stawka": "1,30",
            "umorzenie_poczatkowe_tekst": "0",
        },
    )
    assert "poza przedziałem" in odmowa.text
    assert wiersze(ustawienia, "SELECT stawka_amortyzacji_bilansowa FROM srodek_trwaly WHERE id = ?", (srodek_id,)) == stawka_przed

    poprawka = klient.post(
        f"{ADRES}/stawka",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN_PONOWIONY, "srodek": str(srodek_id), "stawka": "0,30",
            "umorzenie_poczatkowe_tekst": "0",
        },
    )
    assert "zapisana" in poprawka.text
    assert wiersze(ustawienia, "SELECT stawka_amortyzacji_bilansowa FROM srodek_trwaly WHERE id = ?", (srodek_id,)) == [
        ("0.30",)
    ]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_osoba_po_odmowie_zapisuje_sie_tym_samym_tokenem(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Bez okresu osoba odmawia przed zapisem; po otwarciu okresu 2026 ta sama próba z tym samym
    tokenem zapisuje osobę od 2026-01-01 (początek okresu)."""
    odmowa = klient.post(
        f"{ADRES}/osoba",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_PONOWIONY, "nazwa": "Anna Nowak"},
    )
    assert "Nie ma żadnego okresu obrotowego" in odmowa.text

    _otworz_okres(baza_ksiegowa, ustawienia, 2026)
    poprawka = klient.post(
        f"{ADRES}/osoba",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_PONOWIONY, "nazwa": "Anna Nowak"},
    )
    assert "Anna Nowak" in poprawka.text
    # Zasiew spółki wpisuje już „Anna Testowa” od 1990-01-01 (tests/conftest.py). Nowa osoba od 2026-01-01 dochodzi
    # obok, bo `ustal` przyjmuje jeden wpis na dzień i nie przepisuje poprzedniego.
    assert wiersze(ustawienia, "SELECT nazwa, od FROM osoba_odpowiedzialna_ksiag ORDER BY od") == [
        ("Anna Testowa", "1990-01-01"),
        ("Anna Nowak", "2026-01-01"),
    ]


# --- bilans otwarcia na stronie tylko w pierwszym okresie ---


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_bilans_otwarcia_jest_na_stronie_tylko_w_pierwszym_okresie(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    assert f"{ADRES}/bilans-otwarcia" in klient.get(ADRES).text

    _otworz_okres(baza_ksiegowa, ustawienia, 2027)
    odp = klient.get(ADRES)
    assert f"{ADRES}/bilans-otwarcia" not in odp.text
    assert "tylko do pierwszego okresu spółki" in odp.text


@pokrywa_mutacje("wprowadz_bilans_otwarcia")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_bilans_otwarcia_ze_strony_zapisuje_zapisy_i_wpis(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Udany POST bilansu w pierwszym okresie, który nie ma jeszcze bilansu: 130 Wn i 800 Ma po
    5000,00 zł (500 000 groszy każda strona), jeden dekret i nowy wpis w dzienniku. Okres z id
    trafia do formularza tak jak na stronie. Nie używa `zasiej_ksiegi`, bo ten zakłada bilans."""
    kontekst = kontekst_testowy(reason="strona: okres bez bilansu", nip=ustawienia.cfg.firma_nip)
    start, koniec = date(2026, 1, 1), date(2026, 12, 31)
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa, kontekst=kontekst, nazwa="2026", data_od=start, data_do=koniec
    )
    osoba.ustal(baza_ksiegowa, nazwa="Anna Testowa", od=start)
    uslugi_ksiegi.zasiej_plan_kont(baza_ksiegowa, kontekst=kontekst, obowiazuje_od=start)
    dekrety_przed = _dekrety(ustawienia)
    zdarzenia_przed = int(wiersze(ustawienia, "SELECT count(*) FROM dziennik_zdarzen")[0][0])

    odp = klient.post(
        f"{ADRES}/bilans-otwarcia",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "okres": str(okres_id),
            "opis_bilansu": "Bilans otwarcia testowy",
            "konto": ["130", "800"],
            "strona": ["Wn", "Ma"],
            "kwota": ["5000,00", "5000,00"],
        },
    )

    assert odp.status_code == 200
    assert "Bilans otwarcia zaksięgowany" in odp.text
    assert _dekrety(ustawienia) == dekrety_przed + 1
    nowy_id = int(wiersze(ustawienia, "SELECT max(id) FROM dekret")[0][0])
    assert _zapisy_dekretu(ustawienia, nowy_id) == [("130", "Wn", "5000.00"), ("800", "Ma", "5000.00")]
    assert int(wiersze(ustawienia, "SELECT count(*) FROM dziennik_zdarzen")[0][0]) > zdarzenia_przed
