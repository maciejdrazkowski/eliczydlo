"""PIT-11 i danina na stronie: dodanie i usunięcie informacji od płatnika,
wydruk daniny. Każda czynność sprawdzana skutkiem: wiersz w `informacja_pit`,
wpis w `dziennik_zdarzen`, plik na dysku, a nie tylko odpowiedź 200. Jeden
skutek na token: powtórka tego samego żądania nic nie zmienia.

NIP płatnika jest fikcyjny z poprawną sumą kontrolną; nazwa firmy też.
"""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.web.formaty import kwota
from tests.conftest import zasiej_zbieg_tytulow, oznacz_profil_vat
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import zaloguj
from tests.web.pomocnicze_ekranow import liczba_dziennika, wiersze
from tests.web.pomocnicze_miesiaca import zasiej_przychod

URL = "/pit11-danina"
TOKEN = "token-pit11-0123456789abcdef"
NIP_PLATNIKA = "1234563218"
INFORMACJE = "SELECT rok, rodzaj_informacji, platnik_nazwa, platnik_nip, zrodlo FROM informacja_pit ORDER BY id"


def _formularz(**zmiany):
    dane = {
        "rok": "2026",
        "rodzaj_informacji": "PIT-11",
        "platnik_nazwa": "Firma Testowa Sp. z o.o.",
        "platnik_nip": NIP_PLATNIKA,
        "zrodlo": "stosunek_pracy",
        "przychod": "12000,00",
        "koszty": "0,00",
        "dochod": "12000,00",
        "zaliczka": "0,00",
        "skladki": "0,00",
        "uwagi": "",
    }
    return {**dane, **zmiany}


def _dodaj(klient, csrf, token=TOKEN, **zmiany):
    return klient.post(f"{URL}/dodaj", data={"csrf": csrf, "token_operacji": token, **_formularz(**zmiany)})


@pokrywa_mutacje("zapisz_informacje_pit11")
def test_dodaj_informacje_zapisuje_wiersz_i_wpis_dziennika(klient, konto, csrf_sesji, ustawienia):
    odp = _dodaj(klient, csrf_sesji)
    assert odp.status_code == 200 and "Zapisano informację od płatnika" in odp.text
    assert wiersze(ustawienia, INFORMACJE) == [(2026, "PIT-11", "Firma Testowa Sp. z o.o.", NIP_PLATNIKA, "stosunek_pracy")]
    assert liczba_dziennika(ustawienia, "informacja_pit_zapisana") == 1
    strona = klient.get(f"{URL}?rok=2026").text
    assert kwota(Decimal("12000.00")) in strona


def test_powtorka_dodania_z_tym_samym_tokenem_nie_zapisuje_drugi_raz(klient, konto, csrf_sesji, ustawienia):
    _dodaj(klient, csrf_sesji)
    powtorka = _dodaj(klient, csrf_sesji)
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert len(wiersze(ustawienia, INFORMACJE)) == 1
    assert liczba_dziennika(ustawienia, "informacja_pit_zapisana") == 1


def test_pusta_kwota_to_odmowa_bez_wiersza(klient, konto, csrf_sesji, ustawienia):
    odp = _dodaj(klient, csrf_sesji, skladki="")
    assert "Uzupełnij" in odp.text and "składki społeczne" in odp.text
    assert wiersze(ustawienia, INFORMACJE) == []
    assert liczba_dziennika(ustawienia, "informacja_pit_zapisana") == 0


@pokrywa_mutacje("zapisz_informacje_pit11")
def test_dodaj_po_odmowie_poprawione_dane_z_tym_samym_tokenem_zapisuja_wiersz(klient, konto, csrf_sesji, ustawienia):
    """Pusta składka to odmowa przed zapisem, więc ten sam token wykonuje poprawione dodanie. Ponowne wysłanie
    tych samych danych nie zapisuje drugiego wiersza ani drugiego wpisu dziennika."""
    token = "token-pit11-dodaj-po-odmowie-0123"
    odmowa = _dodaj(klient, csrf_sesji, token=token, skladki="")
    assert "Uzupełnij" in odmowa.text and "składki społeczne" in odmowa.text, odmowa.text
    assert wiersze(ustawienia, INFORMACJE) == []

    poprawka = _dodaj(klient, csrf_sesji, token=token, skladki="0,00")
    assert "Zapisano informację od płatnika" in poprawka.text, poprawka.text
    assert wiersze(ustawienia, INFORMACJE) == [
        (2026, "PIT-11", "Firma Testowa Sp. z o.o.", NIP_PLATNIKA, "stosunek_pracy")
    ]

    powtorka = _dodaj(klient, csrf_sesji, token=token, skladki="0,00")
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert len(wiersze(ustawienia, INFORMACJE)) == 1
    assert liczba_dziennika(ustawienia, "informacja_pit_zapisana") == 1


@pokrywa_mutacje("usun_informacje_pit11")
def test_usun_informacje_usuwa_wiersz_i_zostawia_tresc_w_dzienniku(klient, konto, csrf_sesji, ustawienia):
    _dodaj(klient, csrf_sesji)
    (id_informacji,) = wiersze(ustawienia, "SELECT id FROM informacja_pit")[0]
    odp = klient.post(
        f"{URL}/usun",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "u", "rok": "2026", "id_informacji": str(id_informacji)},
    )
    assert odp.status_code == 200 and f"Informacja nr {id_informacji} usunięta" in odp.text
    assert wiersze(ustawienia, "SELECT count(*) FROM informacja_pit") == [(0,)]
    assert liczba_dziennika(ustawienia, "informacja_pit_usunieta") == 1


@pokrywa_mutacje("zapisz_wydruk_danina_solidarnosciowa")
def test_wydruk_daniny_zapisuje_plik_w_katalogu_deklaracji(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    # Zbieg tytułów wymaga PIT-11 z umowy o pracę: bez niego danina odmawia (nie zgaduje),
    # więc test wpisuje prawdziwy wpis przez formularz i dopiero wtedy drukuje.
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa, rok_kompletny=True)
    zasiej_zbieg_tytulow(baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa)
    assert _dodaj(klient, csrf_sesji, token=TOKEN + "p").status_code == 200
    odp = klient.post(f"{URL}/wydruk", data={"csrf": csrf_sesji, "token_operacji": TOKEN + "w", "rok": "2026"})
    assert odp.status_code == 200 and "2026-danina-solidarnosciowa.md" in odp.text
    plik = ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-danina-solidarnosciowa.md"
    assert plik.is_file() and "Danina solidarnościowa" in plik.read_text(encoding="utf-8")


def test_strona_pokazuje_informacje_i_pusty_rok_z_wyjasnieniem(klient, konto, csrf_sesji, ustawienia):
    pusty = klient.get(f"{URL}?rok=2026").text
    assert "nie ma informacji od płatnika" in pusty
    _dodaj(klient, csrf_sesji)
    pelny = klient.get(f"{URL}?rok=2026").text
    assert "Firma Testowa Sp. z o.o." in pelny and "nie ma informacji od płatnika" not in pelny


def test_domyslny_rok_to_poprzedni_bo_informacje_dotycza_roku_minionego(
    klient, konto, ustawienia, zegar
):
    """Płatnik wystawia informację za rok miniony, więc w lutym 2027 strona otwiera rok 2026 i mówi to przy formularzu
    dodania. Przed poprawką domyślny rok to bieżący (2027), a przy formularzu nie ma zdania o roku."""
    from datetime import UTC, datetime

    # Strona bierze rok z zegara sesji (`web.ustawienia.teraz_utc`, fixtura `zegar`), nie z `core.zegar`.
    # Zegar ustawiony PRZED logowaniem: sesja dostaje wygasa_ts z tego czasu. Przy późniejszym przesunięciu sesja
    # z zegara fixtury (2026-10-01) wygasa i GET dostaje 303 na logowanie.
    zegar.teraz = datetime(2027, 2, 10, 10, 0, tzinfo=UTC)
    zaloguj(klient, zegar)

    odp = klient.get(URL)

    assert odp.status_code == 200, odp.text
    assert 'name="rok" value="2026"' in odp.text
    assert "Informacja za rok 2026" in odp.text


def test_strona_pokazuje_wynik_daniny_i_zastrzezenia_z_jednej_funkcji(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Strona pokazuje zastrzeżenia (dochody spoza programu,
    straty, małżonek, PIT-40A) z tej samej funkcji co wydruk. Przypadek
    „należna”: działalność 1 100 000 zł, PIT-11 12 000 zł, więc nadwyżka
    112 000 zł i danina 112 000 x 4% = 4 480 zł (kwota pełna, bez groszy).
    Lista zastrzeżeń jest na stronie niezależnie od wyniku."""
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa, rok_kompletny=True, kwota="1100000.00")
    zasiej_zbieg_tytulow(baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa)
    assert _dodaj(klient, csrf_sesji, token=TOKEN + "z").status_code == 200
    strona = klient.get(f"{URL}?rok=2026").text
    assert "Danina należna: 4480 zł." in strona
    assert "Czego ta liczba nie obejmuje" in strona
    assert "Dochód z kapitałów pieniężnych" in strona
    assert "małżonkiem" in strona
    assert "PIT-40A" in strona


def test_strona_pokazuje_odmowe_daniny_pod_wynikiem_bez_zera(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    """Zbieg tytułów bez PIT-11 z umowy: danina odmawia (nie podaje zera), a
    strona pokazuje odmowę pod sekcją daniny, bez wyniku i bez zastrzeżeń."""
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa, rok_kompletny=True, kwota="1100000.00")
    zasiej_zbieg_tytulow(baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa)
    strona = klient.get(f"{URL}?rok=2026").text
    assert "Danina nie została policzona." in strona
    assert "Danina należna" not in strona
    assert "Czego ta liczba nie obejmuje" not in strona


def test_przyszly_rok_daje_odmowe_pod_lista_nie_strone_bledu(klient, konto, csrf_sesji, ustawienia):
    """`?rok=` poza programem (rok przyszły odmawia w `pit37.sprawdz_rok`) to
    odmowa odczytu listy, nie strona błędu: komunikat trafia pod listę, tak
    jak odmowa daniny pod wynik. Zakres `rok_z_napisu` (2000–2100) zostaje
    wspólny dla ekranów; przyszły rok go przepuszcza i odmawia głębiej."""
    strona = klient.get(f"{URL}?rok=2100")
    assert strona.status_code == 200
    assert "Informacje od płatnika za 2100" in strona.text
    assert "Informacje od płatnika nie zostały wczytane." in strona.text
    assert "Rok 2100 jest późniejszy niż bieżący" in strona.text
    assert "Danina nie została policzona." in strona.text
    assert "Danina należna" not in strona.text


@pokrywa_mutacje("zapisz_informacje_pit11")
def test_druga_informacja_tego_samego_platnika_bez_potwierdzenia_odmawia_z_obiema_drogami(
    klient, konto, csrf_sesji, ustawienia
):
    """Drugi PIT-11 od tego samego płatnika i rodzaju bez potwierdzenia nie zapisuje się i odmowa
    wymienia obie drogi: korektę (usuń starą informację) albo osobną informację za inny okres."""
    assert _dodaj(klient, csrf_sesji, token=TOKEN + "a").status_code == 200
    odmowa = _dodaj(klient, csrf_sesji, token=TOKEN + "b")
    assert "Jeśli to korekta" in odmowa.text
    assert "osobna informacja za inny okres" in odmowa.text
    assert len(wiersze(ustawienia, INFORMACJE)) == 1
    assert liczba_dziennika(ustawienia, "informacja_pit_zapisana") == 1


@pokrywa_mutacje("zapisz_informacje_pit11")
def test_druga_informacja_tego_samego_platnika_z_potwierdzeniem_zapisuje_sie(
    klient, konto, csrf_sesji, ustawienia
):
    _dodaj(klient, csrf_sesji, token=TOKEN + "a")
    odp = _dodaj(klient, csrf_sesji, token=TOKEN + "b", osobna_za_inny_okres="tak")
    assert odp.status_code == 200 and "Zapisano informację od płatnika" in odp.text
    assert len(wiersze(ustawienia, INFORMACJE)) == 2
    assert liczba_dziennika(ustawienia, "informacja_pit_zapisana") == 2
