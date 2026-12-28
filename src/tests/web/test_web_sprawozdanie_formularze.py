"""Strona „Sprawozdanie finansowe": progi, zatrudnienie i podpis przez te same funkcje co CLI.

Skutek sprawdzany w bazie (wiersze tabel), nie tylko w HTML. Wartości oczekiwane są wpisane
wprost; zarząd wieloosobowy ma dwóch pozostałych członków, jeden z odmową.
"""

from __future__ import annotations

import re

import pytest
from lxml import etree

from datetime import date
from decimal import Decimal

from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import zdarzenia_podmiotu
from tests.conftest import kontekst_testowy
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN, liczba_dziennika, tekst_widoczny, zasiej_ksiegi


def _wiersze(conn, zapytanie: str, parametry: tuple = ()) -> list[tuple]:
    return [tuple(w) for w in conn.execute(zapytanie, parametry).fetchall()]


def _okres_id(conn) -> int:
    return int(conn.execute("SELECT id FROM okres_obrotowy ORDER BY id DESC LIMIT 1").fetchone()[0])


@pytest.fixture
def spolka_z_okresem(klient, konto, baza_ksiegowa, ustawienia):
    """Księgi z okresem i zatrudnieniem: bez oświadczenia sprawozdanie odmawia (brak zatrudnienia
    to odmowa, a nie zero), więc strona sprawozdania wymaga go w tym samym stanie co w produkcji."""
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    uslugi_ksiegi.zapisz_zatrudnienie(
        baza_ksiegowa,
        kontekst=kontekst_testowy("zatrudnienie strony"),
        okres_id=_okres_id(baza_ksiegowa),
        zatrudnienie=Decimal("5"),
        oswiadczyl="Testowy Kierownik",
        dzien=date(2027, 1, 20),
    )
    return baza_ksiegowa


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_strona_pokazuje_formularze_i_progi(klient, konto, csrf_sesji, spolka_z_okresem, forma_prawna):
    strona = klient.get("/sprawozdanie", params={"kurs_eur": "4,3100"})
    assert strona.status_code == 200
    tekst = tekst_widoczny(strona.text)
    assert "Kategoria jednostki" in tekst
    assert "Zatrudnienie w etatach" in tekst
    assert re.search(r'action="/sprawozdanie/podpis(?:\?okres=[0-9]{4}-[0-9]{2})"', strona.text)
    assert 'name="czlonkowie_tekst"' in strona.text
    # Dane zasiane w fixturze (rok 2026, bez roku poprzedniego, 5 etatów, przychody 1 000 zł) dają mikro
    # i brak obowiązku badania. Wynik progów musi być na stronie, a nie tylko statyczny nagłówek.
    assert "Kategoria jednostki: <strong>mikro</strong>." in strona.text
    assert "Rok bieżący: aktywa " in strona.text
    assert "Obowiązek badania: nie." in strona.text


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_wybor_okresu_wysyla_formularz_od_razu(klient, konto, csrf_sesji, spolka_z_okresem, forma_prawna):
    # Zmiana okresu na liście ma od razu przeładować stronę z wybranym okresem (ui.js wysyła tylko formularze z
    # data-auto), jak w oknie. Bez tego podpis i wydruk szły z okresem pokazanym wcześniej.
    strona = klient.get("/sprawozdanie")
    assert strona.status_code == 200
    poczatek = re.search(r'action="/sprawozdanie(?:\?[^"]*)?" data-auto>', strona.text).start()
    formularz = strona.text[poczatek : strona.text.index("</form>", poczatek)]
    assert 'name="okres_id"' in formularz


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_nieznany_okres_pokazuje_odmowe_a_nie_blad_strony(klient, konto, csrf_sesji, spolka_z_okresem, forma_prawna):
    # Stary adres albo ręcznie zmieniony numer okresu: odmowa z treścią na stronie, a nie błąd 500.
    strona = klient.get("/sprawozdanie", params={"okres_id": "999"})
    assert strona.status_code == 200
    assert "Nie ma okresu obrotowego nr 999." in strona.text


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_zly_kurs_pokazuje_komunikat_a_nie_blad_strony(klient, konto, csrf_sesji, spolka_z_okresem, forma_prawna):
    strona = klient.get("/sprawozdanie", params={"kurs_eur": "cztery"})
    assert strona.status_code == 200
    assert "nie jest liczbą" in strona.text


@pokrywa_mutacje("zapisz_zatrudnienie")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_zatrudnienie_zapisuje_wiersz_przez_wspolna_usluge(
    klient, konto, csrf_sesji, spolka_z_okresem, forma_prawna
):
    odp = klient.post(
        "/sprawozdanie/zatrudnienie",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "okres_id": str(_okres_id(spolka_z_okresem)),
            "etaty": "12,5",
            "oswiadczyl": "Testowy Kierownik",
            "dzien": "2027-01-20",
        },
    )
    assert odp.status_code == 200
    assert "Zatrudnienie zapisany." in odp.text
    zatrudnienie = _wiersze(
        spolka_z_okresem,
        "SELECT zatrudnienie, oswiadczyl FROM sprawozdanie_zatrudnienie WHERE okres_id = ?",
        (_okres_id(spolka_z_okresem),),
    )
    assert zatrudnienie == [("12.5", "Testowy Kierownik")]


@pokrywa_mutacje("ustaw_status_roku_poprzedniego")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_status_roku_poprzedniego_zapisuje_wiersz_przez_wspolna_usluge(
    klient, konto, csrf_sesji, spolka_z_okresem, forma_prawna
):
    okres_2027 = uslugi_ksiegi.otworz_okres_obrotowy(
        spolka_z_okresem,
        kontekst=kontekst_testowy("okres 2027 do statusu"),
        nazwa="2027",
        data_od=date(2027, 1, 1),
        data_do=date(2027, 12, 31),
    )
    odp = klient.post(
        "/sprawozdanie/status-roku",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "okres_id": str(okres_2027),
            "kategoria": "mikro",
            "osoba": "Testowa Osoba",
            "dzien": "2027-12-31",
        },
    )
    assert odp.status_code == 200
    assert _wiersze(
        spolka_z_okresem,
        "SELECT okres_id, kategoria, osoba, dzien FROM status_poprzedniego_roku",
    ) == [(okres_2027, "mikro", "Testowa Osoba", "2027-12-31")]


@pokrywa_mutacje("zapisz_podpis")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_podpis_wieloosobowego_zarzadu_zapisuje_czlonkow(
    klient, konto, csrf_sesji, spolka_z_okresem, forma_prawna
):
    odp = klient.post(
        "/sprawozdanie/podpis",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "podpisal": "Testowy Prezes",
            "dzien": "2028-03-15",
            "zarzad": "wieloosobowy",
            "okres_id": str(_okres_id(spolka_z_okresem)),
            "czlonkowie_tekst": "Anna Nowak: oswiadczenie\nPiotr Kowal: odmowa",
        },
    )
    assert odp.status_code == 200
    assert "Podpis sprawozdania zapisany." in odp.text
    czlonkowie = _wiersze(
        spolka_z_okresem,
        "SELECT nazwisko, oswiadczenie FROM sprawozdanie_czlonek_zarzadu WHERE okres_id = ? ORDER BY nazwisko",
        (_okres_id(spolka_z_okresem),),
    )
    assert czlonkowie == [("Anna Nowak", "oswiadczenie"), ("Piotr Kowal", "odmowa")]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_zla_odpowiedz_czlonka_odmawia_zapisu_z_komunikatem(
    klient, konto, csrf_sesji, spolka_z_okresem, forma_prawna
):
    odp = klient.post(
        "/sprawozdanie/podpis",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "podpisal": "Testowy Prezes",
            "dzien": "2028-03-15",
            "zarzad": "wieloosobowy",
            "okres_id": str(_okres_id(spolka_z_okresem)),
            "czlonkowie_tekst": "Anna Nowak: tak",
        },
    )
    assert "oczekiwano oswiadczenie albo odmowa" in odp.text
    assert _wiersze(spolka_z_okresem, "SELECT count(*) FROM sprawozdanie_podpis") == [(0,)]

    poprawiony = klient.post(
        "/sprawozdanie/podpis",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "podpisal": "Testowy Prezes",
            "dzien": "2028-03-15",
            "zarzad": "wieloosobowy",
            "okres_id": str(_okres_id(spolka_z_okresem)),
            "czlonkowie_tekst": "Anna Nowak:oswiadczenie",
        },
    )
    assert poprawiony.status_code == 200, poprawiony.text
    assert _wiersze(spolka_z_okresem, "SELECT count(*) FROM sprawozdanie_podpis") == [(1,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_zmiana_etatow_pod_tym_samym_tokenem_nadpisuje_a_powtorka_nie_zapisuje(klient, konto, csrf_sesji, spolka_z_okresem, forma_prawna):
    # Skrót danych wiąże wynik z formularzem: inne etaty pod tym samym tokenem to nowy zapis, który w tym
    # samym okresie nadpisuje zatrudnienie (upsert po okresie). Ten sam formularz ponownie to powtórka bez zmiany.
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "okres_id": str(_okres_id(spolka_z_okresem)),
        "etaty": "3",
        "oswiadczyl": "Testowy Kierownik",
        "dzien": "2027-01-20",
    }
    zapytanie = "SELECT zatrudnienie FROM sprawozdanie_zatrudnienie WHERE okres_id = ?"
    okres_id = _okres_id(spolka_z_okresem)

    pierwszy = klient.post("/sprawozdanie/zatrudnienie", data=dane)
    assert pierwszy.status_code == 200, pierwszy.text
    assert _wiersze(spolka_z_okresem, zapytanie, (okres_id,)) == [("3",)]

    drugi = klient.post("/sprawozdanie/zatrudnienie", data={**dane, "etaty": "7"})
    assert drugi.status_code == 200, drugi.text
    assert _wiersze(spolka_z_okresem, zapytanie, (okres_id,)) == [("7",)]

    powtorka = klient.post("/sprawozdanie/zatrudnienie", data=dane)
    assert powtorka.status_code == 200, powtorka.text
    assert _wiersze(spolka_z_okresem, zapytanie, (okres_id,)) == [("7",)]



@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_strona_pokazuje_teksty_i_plik_xml(klient, konto, csrf_sesji, spolka_z_okresem, forma_prawna):
    strona = klient.get("/sprawozdanie")
    assert strona.status_code == 200
    assert re.search(r'action="/sprawozdanie/teksty(?:\?okres=[0-9]{4}-[0-9]{2})"', strona.text)
    assert re.search(r'action="/sprawozdanie/xml(?:\?[^"]*)?"', strona.text)
    assert 'name="kurs_eur"' in strona.text


@pokrywa_mutacje("zapisz_teksty_sprawozdania")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_teksty_zapisuja_wiersz_roku_przez_wspolna_usluge(
    klient, konto, csrf_sesji, spolka_z_okresem, forma_prawna
):
    odp = klient.post(
        "/sprawozdanie/teksty",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "uproszczenia": "Nie stosowano uproszczeń.",
            "kontynuacja": "tak",
            "zagrozenie": "nie",
            "zagrozenie_opis": "",
            "okres_id": str(_okres_id(spolka_z_okresem)),
            "informacja_dodatkowa": "Brak zdarzeń po dniu bilansowym.",
        },
    )
    assert odp.status_code == 200
    assert "Teksty e-Sprawozdania zapisany." in odp.text
    teksty = _wiersze(
        spolka_z_okresem,
        "SELECT uproszczenia, kontynuacja, zagrozenie, informacja_dodatkowa FROM sprawozdanie_teksty",
    )
    assert teksty == [("Nie stosowano uproszczeń.", "tak", "nie", "Brak zdarzeń po dniu bilansowym.")]


@pokrywa_mutacje("zapisz_teksty_sprawozdania")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_teksty_bez_wskazanego_okresu_odmawiaja_i_nie_zapisuja(
    klient, konto, csrf_sesji, spolka_z_okresem, forma_prawna
):
    """Formularz bez okresu nie wybiera ostatniego okresu: odmowa z komunikatem i zero wierszy tekstów."""
    odp = klient.post(
        "/sprawozdanie/teksty",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "uproszczenia": "Nie stosowano uproszczeń.",
            "kontynuacja": "tak",
            "zagrozenie": "nie",
            "zagrozenie_opis": "",
            "informacja_dodatkowa": "Brak zdarzeń po dniu bilansowym.",
        },
    )
    assert "Wybierz okres obrotowy" in odp.text
    assert _wiersze(spolka_z_okresem, "SELECT count(*) FROM sprawozdanie_teksty") == [(0,)]


@pokrywa_mutacje("eksportuj_sprawozdanie_xml")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_xml_bez_podpisu_odmawia_zamiast_zapisu_pliku(
    klient, konto, csrf_sesji, spolka_z_okresem, ustawienia, forma_prawna, monkeypatch
):
    # Rok 2027 kończy się 31.12.2027: zegar po dniu bilansowym, żeby odmowa dotyczyła podpisu.
    monkeypatch.setattr("eliczydlo.uslugi.ksiegi._dzis", lambda: date(2028, 1, 10))
    # Podpis jest sprawdzany przed tekstami, więc bez podpisu odmowa mówi o podpisie.
    odp = klient.post(
        "/sprawozdanie/xml",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "okres_id": str(_okres_id(spolka_z_okresem)),
            "kurs_eur": "4,3100",
        },
    )
    # Odmowa operacji plikowej to strona z komunikatem i statusem 409, nie załącznik.
    assert odp.status_code == 409
    assert "Brak podpisu sprawozdania" in odp.text
    # Odmowa przed zapisem: nie ma wpisu dziennika zapisu XML.
    assert liczba_dziennika(ustawienia, "sprawozdanie_xml") == 0


@pytest.fixture
def spolka_sprzed_okresu(klient, konto, baza_ksiegowa, ustawienia):
    """Spółka wpisana do KRS w 2020 r., z jedynym okresem 2027 i bez roku poprzedniego: bilans odmawia."""
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip, rok=2027)
    zdarzenia_podmiotu.zapisz_zdarzenie(
        baza_ksiegowa,
        rodzaj="wpis_krs",
        data=date(2020, 3, 15),
        kontekst=kontekst_testowy(reason="wpis KRS strony odmowy", nip=ustawienia.cfg.firma_nip),
    )
    return baza_ksiegowa


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_odmowa_bez_roku_poprzedniego_pokazuje_tresc_odmowy(
    klient, konto, csrf_sesji, spolka_sprzed_okresu, forma_prawna
):
    # Strona pokazuje to, co zwróciła usługa, a nie „Nie ma żadnego okresu obrotowego”, i nie pokazuje wydruków,
    # które ta sama odmowa blokuje. Dokumentacja polityki zostaje.
    strona = klient.get("/sprawozdanie")
    assert strona.status_code == 200
    tekst = tekst_widoczny(strona.text)
    assert "Spółka istnieje od 2020-03-15" in tekst
    assert "Nie ma żadnego okresu obrotowego" not in tekst
    assert "Eksportuj sprawozdanie" not in tekst
    assert "Pobierz e-Sprawozdanie XML" not in tekst
    assert "Dokumentacja polityki" in tekst


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_teksty_i_strona_dotycza_wybranego_okresu_po_otwarciu_nastepnego_roku(
    klient, konto, csrf_sesji, spolka_z_okresem, forma_prawna
):
    """Księgi nowego roku otwiera się w styczniu, a sprawozdanie za rok zakończony robi się później:
    teksty wpisane przy wybranym starszym okresie idą pod jego rok, nie pod najnowszy."""
    stary = _okres_id(spolka_z_okresem)
    koniec = date.fromisoformat(
        _wiersze(spolka_z_okresem, "SELECT data_do FROM okres_obrotowy WHERE id = ?", (stary,))[0][0]
    )
    uslugi_ksiegi.otworz_okres_obrotowy(
        spolka_z_okresem,
        kontekst=kontekst_testowy("nowy rok"),
        nazwa=str(koniec.year + 1),
        data_od=date(koniec.year + 1, 1, 1),
        data_do=date(koniec.year + 1, 12, 31),
    )
    strona = klient.get("/sprawozdanie", params={"okres_id": str(stary)})
    assert f'<option value="{stary}" selected>' in strona.text

    odp = klient.post(
        "/sprawozdanie/teksty",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "okres_id": str(stary),
            "uproszczenia": "Nie stosowano uproszczeń.",
            "kontynuacja": "tak",
            "zagrozenie": "nie",
            "zagrozenie_opis": "",
            "informacja_dodatkowa": "Brak zdarzeń po dniu bilansowym.",
        },
    )
    assert "Teksty e-Sprawozdania zapisany." in odp.text
    assert _wiersze(spolka_z_okresem, "SELECT rok FROM sprawozdanie_teksty") == [(koniec.year,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_ten_sam_token_z_innym_tekstem_zapisuje_nowa_wersje_tekstow(klient, konto, csrf_sesji, spolka_z_okresem, forma_prawna):
    # Skrót danych wiąże wynik z formularzem: inny tekst pod tym samym tokenem to nowy zapis, a nie powtórka.
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "okres_id": str(_okres_id(spolka_z_okresem)),
        "uproszczenia": "Nie stosowano uproszczeń.",
        "kontynuacja": "tak",
        "zagrozenie": "nie",
        "zagrozenie_opis": "",
        "informacja_dodatkowa": "Brak zdarzeń po dniu bilansowym.",
    }
    pierwszy = klient.post("/sprawozdanie/teksty", data=dane)
    drugi = klient.post("/sprawozdanie/teksty", data={**dane, "informacja_dodatkowa": "Zdarzenie po dniu bilansowym."})

    assert pierwszy.status_code == drugi.status_code == 200
    assert "Teksty e-Sprawozdania zapisany." in drugi.text
    assert _wiersze(spolka_z_okresem, "SELECT count(*) FROM sprawozdanie_teksty") == [(1,)]
    assert _wiersze(spolka_z_okresem, "SELECT informacja_dodatkowa FROM sprawozdanie_teksty") == [("Zdarzenie po dniu bilansowym.",)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_kazdy_formularz_post_strony_ma_csrf_z_sesji(klient, konto, csrf_sesji, spolka_z_okresem, forma_prawna):
    """Straż CSRF odrzuca POST bez pola `csrf` (403). Zwykły formularz bez `hx-post` nie dostaje nagłówka
    z `hx-headers`, więc pole musi stać w samym formularzu. Test sprawdza wyrenderowany HTML, nie dane
    dopisane ręcznie w teście."""
    strona = klient.get("/sprawozdanie")
    assert strona.status_code == 200
    formularze = re.findall(r'<form method="post"[^>]*>(.*?)</form>', strona.text, flags=re.S)
    # Zatrudnienie, podpis i teksty zawsze; przyciski pobrania (eksport, dokumentacja, XML) dochodzą,
    # gdy sprawozdanie nie odmawia.
    assert len(formularze) >= 3
    for formularz in formularze:
        assert f'<input type="hidden" name="csrf" value="{csrf_sesji}">' in formularz


@pokrywa_mutacje("eksportuj_sprawozdanie_xml")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_xml_starszego_okresu_przy_otwartym_nowym_ma_rok_wybrany(
    klient, konto, csrf_sesji, spolka_z_okresem, ustawienia, forma_prawna, monkeypatch
):
    """Wybrany 2026 i otwarty 2027: plik e-Sprawozdania niesie rok wybrany na stronie, a nie najnowszy okres,
    i zapis zostawia wpis dziennika. Spółka wpisana do KRS 1.01.2026 powstała w pierwszym dniu okresu, więc
    kolumna roku poprzedniego jest zerowa i usługa nie odmawia. Gdyby trasa wzięła najnowszy okres, plik byłby
    za 2027 i odmówiłby (rok niezakończony), więc test wtedy jest czerwony."""
    stary = _okres_id(spolka_z_okresem)
    uslugi_ksiegi.otworz_okres_obrotowy(
        spolka_z_okresem,
        kontekst=kontekst_testowy("nowy rok XML"),
        nazwa="2027",
        data_od=date(2027, 1, 1),
        data_do=date(2027, 12, 31),
    )
    zdarzenia_podmiotu.zapisz_zdarzenie(
        spolka_z_okresem,
        rodzaj="wpis_krs",
        data=date(2026, 1, 1),
        kontekst=kontekst_testowy(reason="wpis KRS strony XML", nip=ustawienia.cfg.firma_nip),
    )
    monkeypatch.setattr("eliczydlo.uslugi.ksiegi._dzis", lambda: date(2027, 1, 10))
    odp = klient.post(
        "/sprawozdanie/podpis",
        data={
            "csrf": csrf_sesji,
            "token_operacji": "token-operacji-xml-podpis-0123456789",
            "podpisal": "Testowy Prezes",
            "dzien": "2027-03-15",
            "zarzad": "wieloosobowy",
            "okres_id": str(stary),
            "czlonkowie_tekst": "Anna Nowak: oswiadczenie\nPiotr Kowal: odmowa",
        },
    )
    assert "Podpis sprawozdania zapisany." in odp.text
    odp = klient.post(
        "/sprawozdanie/teksty",
        data={
            "csrf": csrf_sesji,
            "token_operacji": "token-operacji-xml-teksty-0123456789",
            "okres_id": str(stary),
            "uproszczenia": "Nie stosowano uproszczeń.",
            "kontynuacja": "tak",
            "zagrozenie": "nie",
            "zagrozenie_opis": "",
            "informacja_dodatkowa": "Brak zdarzeń po dniu bilansowym.",
        },
    )
    assert "Teksty e-Sprawozdania zapisany." in odp.text
    odp = klient.post(
        "/sprawozdanie/xml",
        data={
            "csrf": csrf_sesji,
            "token_operacji": "token-operacji-xml-plik-0123456789",
            "okres_id": str(stary),
            "kurs_eur": "4,3100",
        },
    )
    assert odp.status_code == 200
    dokument = etree.fromstring(odp.content)
    assert dokument.xpath("//*[local-name()='OkresOd']/text()") == ["2026-01-01"]
    assert dokument.xpath("//*[local-name()='OkresDo']/text()") == ["2026-12-31"]
    assert liczba_dziennika(ustawienia, "sprawozdanie_xml") == 1
