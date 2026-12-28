"""Ekran „Wysyłki” (krok 5) na stronie: stan, blokady z pełnym poleceniem
rozwiązania i rejestr złożeń = te same funkcje adaptera co okno; 
`odnotuj_zlozenie` wymaga pisemnego potwierdzenia i tokenu, a skutek to
wiersz w `zlozenie` i wpis `zlozenie_odnotowane` w dzienniku.

MUTACJA-DOWOD: w `web/trasy/wysylki_miesiaca.py` usunięte
`sprawdz_potwierdzenie` → czerwony
`test_odnotowanie_bez_poprawnej_frazy_albo_pol_to_400_i_nie_zuzywa_tokenu`;
po cofnięciu zielony.
"""

from __future__ import annotations

import dataclasses
import re

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.web.trasy.wysylki_miesiaca import ETYKIETY_ETAPOW, fraza_zmiany_statusu
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_miesiaca import OKRES, TOKEN, kontekst, liczba_dziennika, tekst_strony, wiersze

FRAZA = f"ODNOTUJ ZŁOŻENIE {OKRES}"
POLA = {
    "okres_ekranu": OKRES,
    "kanal": "zus_dra",
    "rodzaj": "ZUS DRA",
    "zlozono": "2026-10-05 11:03",
    "status": "przyjete",
    "okres": OKRES,
    "identyfikator": "DRA-2026-09-001",
    "kwota": "432,54",
    "uwagi": "złożone w PUE ZUS",
}


def _dane(csrf: str, **nadpisania: str) -> dict[str, str]:
    return {"csrf": csrf, "token_operacji": TOKEN, "potwierdzenie": FRAZA, **POLA, **nadpisania}


def _dane_statusu(csrf: str, *, id_wpisu: str, status: str = "odrzucone", **nadpisania: str) -> dict[str, str]:
    return {
        "csrf": csrf,
        "token_operacji": TOKEN,
        "okres_ekranu": OKRES,
        "potwierdzenie": fraza_zmiany_statusu(OKRES),
        "id_wpisu": id_wpisu,
        "status": status,
        **nadpisania,
    }


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_widok_wysylek_zgodny_z_adapterem(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    polecenia.odnotuj_zlozenie(
        ustawienia.cfg,
        baza_ksiegowa,
        kontekst=kontekst(),
        kanal="ceidg",
        rodzaj="CEIDG-1 fala3",
        zlozono="2026-09-02",
        status="wyslane",
        okres=None,
        identyfikator=None,
        kwota=None,
        sciezka_potwierdzenia=None,
        uwagi=None,
    )
    stan, dane = polecenia.pobierz_stan_i_wysylki_miesiaca(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst())
    odp = klient.get(f"/wysylki?okres={OKRES}")
    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    for problem in (p for p in stan.problemy if p.blokuje_wysylke):
        assert problem.opis in tekst
        assert problem.rozwiazanie.split("\n")[0].strip() in tekst
    for pozycja in dane.pozycje:
        assert pozycja.nazwa in tekst
        for etap in pozycja.etapy:
            # Na ekranie etykieta po polsku, nie klucz usługi (`zakonczony`, `w_toku`).
            assert f"{etap.nazwa}: {ETYKIETY_ETAPOW[etap.status]}" in tekst
    # Rejestr złożeń z TEGO okresu (`zlozenie` bez okresu nie należy do żadnego miesiąca).
    zlozenia = polecenia.pobierz_zlozenia_miesiaca(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst())
    for z in zlozenia:
        assert z.rodzaj in tekst
    assert FRAZA in tekst


def _rodzaj_banera(html: str, poczatek: str) -> str:
    trafienie = re.search(rf'<p class="komunikat komunikat-(\w+)"[^>]*>\s*{re.escape(poczatek)}', html)
    assert trafienie, f"brak banera zaczynającego się od {poczatek!r}"
    return trafienie.group(1)


@pytest.mark.parametrize("forma_prawna", ["jdg"])
def test_rodzaj_banera_wysylek_idzie_z_trasy_brak_konfiguracji_to_uwaga(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    oryginal = polecenia.pobierz_stan_i_wysylki_miesiaca

    def z_stanem(stan_i_wysylki, **zmiany):
        stan, wysylki = stan_i_wysylki
        return dataclasses.replace(stan, **zmiany), wysylki

    def bez_blokad(*args, **kwargs):
        stan, wysylki = oryginal(*args, **kwargs)
        return z_stanem(
            (stan, wysylki),
            problemy=tuple(p for p in stan.problemy if not p.blokuje_wysylke),
            braki_konfiguracji=(),
        )

    def bez_blokad_z_brakiem(*args, **kwargs):
        return z_stanem(bez_blokad(*args, **kwargs), braki_konfiguracji=("brak [jpk].kod_urzedu",))

    monkeypatch.setattr(polecenia, "pobierz_stan_i_wysylki_miesiaca", bez_blokad)
    ok = klient.get(f"/wysylki?okres={OKRES}").text
    assert _rodzaj_banera(ok, "Brak blokad wysyłki") == "ok"

    monkeypatch.setattr(polecenia, "pobierz_stan_i_wysylki_miesiaca", bez_blokad_z_brakiem)
    braki = klient.get(f"/wysylki?okres={OKRES}").text
    assert _rodzaj_banera(braki, "Brak konfiguracji wymaganej do wysyłki") == "uwaga"


@pokrywa_mutacje("odnotuj_zlozenie")
def test_odnotowanie_zlozenia_zostawia_wiersz_i_wpis_w_dzienniku_i_jest_jednorazowe(klient, csrf_sesji, baza_ksiegowa):
    przed = liczba_dziennika(baza_ksiegowa, "zlozenie_odnotowane")
    pierwszy = klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji))
    drugi = klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji))
    assert pierwszy.status_code == drugi.status_code == 200
    assert "Odnotowano złożenie ZUS DRA" in pierwszy.text
    assert "nic nie zapisano drugi raz" in drugi.text
    rejestr = wiersze(
        baza_ksiegowa,
        "SELECT kanal, rodzaj, okres, status, zrodlo, identyfikator, kwota, zlozono FROM zlozenie",
    )
    # Kwota w bazie z kropką (`_kwota_zapisu`), a na stronie po polsku.
    assert rejestr == [("zus_dra", "ZUS DRA", OKRES, "przyjete", "recznie", "DRA-2026-09-001", "432.54", "2026-10-05 11:03")]
    assert liczba_dziennika(baza_ksiegowa, "zlozenie_odnotowane") == przed + 1
    # Wpis jest widoczny na ekranie w rejestrze miesiąca, a kwota z kropką w bazie jako `432,54 zł`.
    strona = tekst_strony(klient.get(f"/wysylki?okres={OKRES}"))
    assert "DRA-2026-09-001" in strona
    assert "432,54 zł" in strona


def test_stara_nieczytelna_kwota_zlozenia_idzie_na_ekran_jako_tekst(klient, csrf_sesji, baza_ksiegowa):
    # Złożenie zapisane przed poprawką kwot, z kwotą, której nie da się odczytać („około 500 zł”). Ekran się nie przerywa,
    # kwota pokazuje się jako zapisany tekst, a wiersz z resztą danych zostaje na liście.
    baza_ksiegowa.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo, kwota) "
        "VALUES ('zus_dra', 'ZUS DRA', ?, '2026-10-05 11:03', 'przyjete', 'recznie', 'około 500 zł')",
        (OKRES,),
    )
    baza_ksiegowa.commit()

    odp = klient.get(f"/wysylki?okres={OKRES}")

    assert odp.status_code == 200
    assert "około 500 zł" in tekst_strony(odp)


def test_formularz_odnotowania_nie_zaznacza_kanalu_ani_statusu(klient, csrf_sesji, baza_ksiegowa):
    # Złożenie wybiera człowiek: żaden kanał ani status nie jest z góry zaznaczony (C245#7).
    tekst = klient.get(f"/wysylki?okres={OKRES}").text
    assert 'name="kanal" value="zus_dra"' in tekst
    assert not re.search(r'name="kanal" value="[^"]*"[^>]*checked', tekst)
    assert not re.search(r'name="status" value="[^"]*"[^>]*checked', tekst)


def test_odnotowanie_vat_z_z_okresem_wraca_jako_odmowa_bez_wiersza(klient, csrf_sesji, baza_ksiegowa):
    odp = klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji, kanal="inny", rodzaj="VAT-Z", okres=OKRES))
    assert odp.status_code == 200 and "VAT-Z jest dokumentem bezokresowym" in odp.text
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM zlozenie") == [(0,)]


def test_odmowa_400_przy_odnotowaniu_ma_cel_z_aria_live(klient, csrf_sesji, baza_ksiegowa):
    # C245#8: odmowa 400 wraca jako JSON z `detail`. `ui.js` wstawia ja do celu z `aria-live`, wiec cel
    # musi byc w formularzu. Sam atrybut `data-pokaz-odmowe` juz nie jest mechanizmem.
    odp = klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji, kanal="", rodzaj="VAT-Z", okres=OKRES))
    assert odp.status_code == 400
    assert "Zły kanał" in odp.json()["detail"]
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM zlozenie") == [(0,)]
    tekst = klient.get(f"/wysylki?okres={OKRES}").text
    assert 'id="wynik-odnotowania" aria-live="polite"' in tekst


def test_odnotowanie_bez_poprawnej_frazy_albo_pol_to_400_i_nie_zuzywa_tokenu(klient, csrf_sesji, baza_ksiegowa):
    assert klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji, potwierdzenie="odnotuj")).status_code == 400
    assert klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji, potwierdzenie="")).status_code == 400
    assert klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji, kanal="faks")).status_code == 400
    assert klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji, status="ok")).status_code == 400
    assert klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji, rodzaj=" ")).status_code == 400
    assert klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji, zlozono="")).status_code == 400
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM zlozenie") == [(0,)]
    # Token nie został zużyty odmowami: ten sam token działa z poprawną frazą.
    assert klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji)).status_code == 200
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM zlozenie") == [(1,)]


def test_odmowa_domeny_wraca_jako_komunikat_bez_wiersza(klient, csrf_sesji, baza_ksiegowa):
    odp = klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji, zlozono="wczoraj", okres="nie-okres"))
    assert odp.status_code == 200 and "Data złożenia &#39;wczoraj&#39; musi mieć postać &#39;RRRR-MM-DD&#39;" in odp.text and "NieprawidloweDaneError" not in odp.text
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM zlozenie") == [(0,)]


def test_odnotowanie_pit36l_z_okresem_miesiaca_wraca_jako_odmowa_bez_wiersza(klient, csrf_sesji, baza_ksiegowa):
    odp = klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji, rodzaj="PIT-36L", okres="2027-04"))
    assert odp.status_code == 200 and "PIT-36L wymaga okresu RRRR" in odp.text
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM zlozenie") == [(0,)]


@pokrywa_mutacje("zmien_status_zlozenia")
def test_zmiana_statusu_zostawia_wiersz_zapisuje_dziennik_i_jest_jednorazowa(klient, csrf_sesji, baza_ksiegowa):
    assert klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji)).status_code == 200
    [(zlozenie_id,)] = wiersze(baza_ksiegowa, "SELECT id FROM zlozenie")
    assert f'<option value="{zlozenie_id}">#{zlozenie_id}: ZUS DRA' in klient.get(f"/wysylki?okres={OKRES}").text

    przed = liczba_dziennika(baza_ksiegowa, "zlozenie_status_zmieniony")
    dane = _dane_statusu(csrf_sesji, id_wpisu=str(zlozenie_id))
    pierwszy = klient.post("/wysylki/status", data=dane)
    drugi = klient.post("/wysylki/status", data=dane)
    assert pierwszy.status_code == drugi.status_code == 200
    assert f"Zmieniono status złożenia #{zlozenie_id} na odrzucone" in pierwszy.text
    assert "nic nie zapisano drugi raz" in drugi.text
    # Wiersz zostaje w rejestrze, zmienia się tylko stan; zmiana idzie do dziennika raz.
    assert wiersze(baza_ksiegowa, "SELECT count(*), max(status) FROM zlozenie") == [(1, "odrzucone")]
    assert liczba_dziennika(baza_ksiegowa, "zlozenie_status_zmieniony") == przed + 1


def test_zmiana_statusu_bez_frazy_albo_zlego_pola_to_400_i_nie_zuzywa_tokenu(klient, csrf_sesji, baza_ksiegowa):
    assert klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji)).status_code == 200
    [(zlozenie_id,)] = wiersze(baza_ksiegowa, "SELECT id FROM zlozenie")
    dane = _dane_statusu(csrf_sesji, id_wpisu=str(zlozenie_id))
    assert klient.post("/wysylki/status", data={**dane, "potwierdzenie": "zmien"}).status_code == 400
    assert klient.post("/wysylki/status", data={**dane, "status": "ok"}).status_code == 400
    assert klient.post("/wysylki/status", data={**dane, "id_wpisu": "abc"}).status_code == 400
    assert wiersze(baza_ksiegowa, "SELECT status FROM zlozenie") == [("przyjete",)]
    # Token nie został zużyty odmowami: ten sam token działa z poprawną frazą.
    assert klient.post("/wysylki/status", data=dane).status_code == 200
    assert wiersze(baza_ksiegowa, "SELECT status FROM zlozenie") == [("odrzucone",)]


def test_zmiana_statusu_nieistniejacego_wpisu_wraca_jako_odmowa_bez_zmian(klient, csrf_sesji, baza_ksiegowa):
    odp = klient.post("/wysylki/status", data=_dane_statusu(csrf_sesji, id_wpisu="999"))
    assert odp.status_code == 200 and "Nie ma wpisu złożenia o numerze 999" in odp.text
    assert "NieprawidloweDaneError" not in odp.text
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM zlozenie") == [(0,)]


def _przeladowanie_widoku(odpowiedz) -> bool:
    """Po sukcesie odpowiedź każe przeglądarce przeładować widok (`HX-Refresh`), jak przy `odswiez_widok`."""
    return odpowiedz.headers.get("HX-Refresh") == "true"


def test_dwa_rozne_zlozenia_po_kolei_zapisuja_oba_po_przeladowaniu_widoku(klient, csrf_sesji, baza_ksiegowa):
    """W49 uwaga 6: po udanym odnotowaniu odpowiedź przeładowuje widok, więc następne złożenie z tego samego ekranu
    idzie świeżym tokenem z GET, a nie zużytym tokenem, który wracałby jako powtórka bez zapisu. Ręcznie: dwa
    wiersze w rejestrze, czyli dwa złożenia po kolei."""
    pierwszy = klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji))
    assert "Odnotowano złożenie ZUS DRA" in pierwszy.text
    assert _przeladowanie_widoku(pierwszy)
    nowy = _token_formularza(klient.get(f"/wysylki?okres={OKRES}").text, "/wysylki/odnotuj")
    assert nowy is not None and nowy != TOKEN
    drugi = klient.post(
        "/wysylki/odnotuj",
        data=_dane(
            csrf_sesji,
            token_operacji=nowy,
            identyfikator="DRA-2026-09-002",
            zlozono="2026-10-06 09:00",
        ),
    )
    assert "Odnotowano złożenie ZUS DRA" in drugi.text
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM zlozenie") == [(2,)]


def test_dwie_zmiany_statusu_po_kolei_zapisuja_obie_po_przeladowaniu_widoku(klient, csrf_sesji, baza_ksiegowa):
    """W49 uwaga 6, przy zmianie statusu: po sukcesie widok się przeładowuje, więc kolejna zmiana idzie nowym tokenem.
    Ręcznie: status „odrzucone”, potem „przyjęte”: dwie zmiany w dzienniku, wiersz kończy na „przyjęte”."""
    assert klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji)).status_code == 200
    [(zlozenie_id,)] = wiersze(baza_ksiegowa, "SELECT id FROM zlozenie")
    przed = liczba_dziennika(baza_ksiegowa, "zlozenie_status_zmieniony")
    pierwszy = klient.post(
        "/wysylki/status", data=_dane_statusu(csrf_sesji, id_wpisu=str(zlozenie_id), status="odrzucone")
    )
    assert "Zmieniono status złożenia" in pierwszy.text
    assert _przeladowanie_widoku(pierwszy)
    nowy = _token_formularza(klient.get(f"/wysylki?okres={OKRES}").text, "/wysylki/status")
    assert nowy is not None and nowy != TOKEN
    drugi = klient.post(
        "/wysylki/status",
        data=_dane_statusu(csrf_sesji, id_wpisu=str(zlozenie_id), status="przyjete", token_operacji=nowy),
    )
    assert "Zmieniono status złożenia" in drugi.text
    assert wiersze(baza_ksiegowa, "SELECT status FROM zlozenie") == [("przyjete",)]
    assert liczba_dziennika(baza_ksiegowa, "zlozenie_status_zmieniony") == przed + 2


def _token_formularza(html: str, akcja: str) -> str | None:
    """Token z formularza strony, który wysyła na `akcja`."""
    trafienie = re.search(
        rf'<form[^>]*action="{re.escape(akcja)}".*?name="token_operacji" value="([^"]+)"', html, re.DOTALL
    )
    return trafienie.group(1) if trafienie else None


def test_po_odmowie_domeny_odnotowanie_wysyla_sie_tym_samym_tokenem(klient, csrf_sesji, baza_ksiegowa):
    """Odmowa domeny niczego nie zapisała, więc zwalnia token: poprawione wysłanie tym samym tokenem (ta sama
    fraza, poprawna data) odnotowuje złożenie, a nie zwraca blokady ani starej odmowy. Ręcznie: jeden wiersz."""
    odmowa = klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji, zlozono="wczoraj", okres="nie-okres"))
    assert "Data złożenia &#39;wczoraj&#39; musi mieć postać &#39;RRRR-MM-DD&#39;" in odmowa.text
    assert 'name="token_operacji"' not in odmowa.text
    poprawne = klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji))
    assert "Odnotowano złożenie ZUS DRA" in poprawne.text, poprawne.text
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM zlozenie") == [(1,)]


def test_drugie_klikniecie_po_sukcesie_nie_zapisuje_drugiego_wpisu(klient, csrf_sesji, baza_ksiegowa):
    """W49 uwaga 5: po udanym odnotowaniu odpowiedź nie podmienia tokenu. Formularz trzyma zużyty token, więc
    drugie kliknięcie wraca jako powtórka i nie dopisuje drugiego wiersza. Przed poprawką odpowiedź niosła nowy token,
    a drugie kliknięcie tą samą operacją zapisywało drugi wpis. Ręcznie: jeden wiersz w rejestrze."""
    pierwszy = klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji))
    assert "Odnotowano złożenie ZUS DRA" in pierwszy.text
    assert 'name="token_operacji"' not in pierwszy.text
    drugi = klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji))
    assert "nic nie zapisano drugi raz" in drugi.text
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM zlozenie") == [(1,)]


def test_drugie_klikniecie_zmiany_statusu_po_sukcesie_nie_pisze_drugiego_wpisu_w_dzienniku(
    klient, csrf_sesji, baza_ksiegowa
):
    """W49 uwaga 5, ta sama przyczyna przy zmianie statusu: po sukcesie token się nie odnawia, więc drugie kliknięcie
    nie zapisuje drugiej zmiany do dziennika. Ręcznie: jedna zmiana, dziennik +1."""
    assert klient.post("/wysylki/odnotuj", data=_dane(csrf_sesji)).status_code == 200
    [(zlozenie_id,)] = wiersze(baza_ksiegowa, "SELECT id FROM zlozenie")
    przed = liczba_dziennika(baza_ksiegowa, "zlozenie_status_zmieniony")
    dane = _dane_statusu(csrf_sesji, id_wpisu=str(zlozenie_id))
    pierwszy = klient.post("/wysylki/status", data=dane)
    assert "Zmieniono status złożenia" in pierwszy.text
    assert 'name="token_operacji"' not in pierwszy.text
    drugi = klient.post("/wysylki/status", data=dane)
    assert "nic nie zapisano drugi raz" in drugi.text
    assert liczba_dziennika(baza_ksiegowa, "zlozenie_status_zmieniony") == przed + 1
