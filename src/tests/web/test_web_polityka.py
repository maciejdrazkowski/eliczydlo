"""Polityka rachunkowości spółki na stronie: odczyt zgodny z adapterem, zapis
z domknięciem poprzedniej polityki i wpisem w dzienniku, odmowa bez skutku,
jeden skutek na token, tor księgowy (KPiR: 404).

Wartości z przepisu: zmiana obowiązuje od 1 stycznia roku obrotowego (UoR art. 8
ust. 2), a amortyzacja bilansowa dla spółki kapitałowej nie może być równa podatkowej
(UoR art. 32 ust. 7 i 8 pkt 2). Próg istotności 500,00 zł to wartość z tej samej
polityki, którą ustawia `zasiej_ksiegi`.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import kontekst_testowy
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN, liczba_dziennika, tekst_widoczny, wiersze, zasiej_ksiegi

ADRES = "/ksiegi/polityka"
ADRES_USTAL = "/ksiegi/polityka/ustal"

#: Nowa polityka od 2027-01-01 (okres 2027 zakłada test), zmienia tylko wariant RZiS.
DANE = {
    "obowiazuje_od": "2027-01-01",
    "uchwala_data": "2026-12-15",
    "uchwala": "Uchwała nr 2/2026 Zgromadzenia Wspólników",
    "zalacznik_sprawozdania": "5",
    "wariant_rzis": "kalkulacyjny",
    "odroczony_podatek": "pominiety",
    "amortyzacja_bilansowa": "wlasna",
    "prog_istotnosci": "500,00",
    "leasing": "podatkowy",
    "rachunek_przeplywow": "pominiety",
    "konto_emerytalne": "",
}

POLITYKI = (
    "SELECT obowiazuje_od, obowiazuje_do, wariant_rzis FROM polityka_rachunkowosci ORDER BY obowiazuje_od"
)


def _post(klient, csrf, token=TOKEN, **zmiany):
    return klient.post(ADRES_USTAL, data={"csrf": csrf, "token_operacji": token, **DANE, **zmiany})


def _zasiej_spolke(ustawienia, baza_ksiegowa) -> None:
    """Rok 2026 z polityką (ten sam scenariusz co w innych testach stron ksiąg) i
    otwarty okres 2027, bez polityki na 2027: nową politykę ustala dopiero test."""
    nip = ustawienia.cfg.firma_nip
    zasiej_ksiegi(baza_ksiegowa, nip)
    uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa,
        kontekst=kontekst_testowy("okres 2027 na stronie", nip=nip),
        nazwa="2027",
        data_od=date(2027, 1, 1),
        data_do=date(2027, 12, 31),
    )


def _kontekst(ustawienia):
    return sesja_bazy.nowy_kontekst(ustawienia.cfg.firma_nip, zrodlo="test", powod="t")


@pytest.mark.parametrize("forma_prawna", ["jdg"])
def test_jdg_nie_ma_polityki_rachunkowosci(klient, konto, csrf_sesji):
    assert klient.get(ADRES).status_code == 404
    assert _post(klient, csrf_sesji).status_code == 404


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_swiezy_podmiot_bez_polityki_mowi_to_zdaniem(klient, konto, csrf_sesji):
    strona = klient.get(ADRES)
    assert strona.status_code == 200
    assert "nie ma ustalonej polityki rachunkowości" in tekst_widoczny(strona.text)


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_widok_zgodny_z_adapterem(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    _zasiej_spolke(ustawienia, baza_ksiegowa)
    strona = klient.get(ADRES)
    assert strona.status_code == 200
    dane = polecenia.pobierz_polityke_rachunkowosci(ustawienia.cfg, baza_ksiegowa, kontekst=_kontekst(ustawienia))
    assert dane.biezaca_id is not None
    assert dane.komunikat_biezaca in strona.text
    assert len(dane.wiersze) == 1
    wersja = dane.wiersze[0]
    assert wersja.uchwala in strona.text and wersja.prog_rmk == "500,00 zł"
    assert wersja.prog_rmk in strona.text
    for zdanie in wersja.uproszczenia:
        assert zdanie in strona.text
    # Każde pole wyboru startuje puste: brak domyślnej wartości w formularzu.
    assert 'name="zalacznik_sprawozdania" required' in strona.text
    assert '<option value="" selected>— wybierz —</option>' in strona.text


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("ustal_polityke_rachunkowosci")
def test_ustal_zapisuje_wiersz_domyka_poprzednia_i_wpisuje_dziennik(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    _zasiej_spolke(ustawienia, baza_ksiegowa)
    przed = liczba_dziennika(ustawienia, "ustalenie_polityki_rachunkowosci")
    odp = _post(klient, csrf_sesji)
    assert odp.status_code == 200 and "Zapisano politykę rachunkowości nr" in odp.text
    assert wiersze(ustawienia, POLITYKI) == [
        ("2026-01-01", "2026-12-31", "porownawczy"),
        ("2027-01-01", None, "kalkulacyjny"),
    ]
    assert liczba_dziennika(ustawienia, "ustalenie_polityki_rachunkowosci") == przed + 1
    # Ten sam token to ten sam wynik, a nie drugi wiersz.
    powtorka = _post(klient, csrf_sesji)
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert len(wiersze(ustawienia, POLITYKI)) == 2


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_ten_sam_token_z_inna_metoda_wyceny_zastepuje_polityke_tej_samej_daty(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    # Skrót danych wiąże wynik z formularzem: inna metoda wyceny pod tym samym tokenem to nowy zapis, a nie powtórka.
    # Ta sama data obowiązywania trafia w istniejący wiersz (UPDATE, nie INSERT), więc wierszy nadal są dwa.
    _zasiej_spolke(ustawienia, baza_ksiegowa)
    _post(klient, csrf_sesji, token=TOKEN + "w")
    assert len(wiersze(ustawienia, POLITYKI)) == 2
    przed = liczba_dziennika(ustawienia, "zastapienie_polityki_rachunkowosci")

    odp = _post(klient, csrf_sesji, token=TOKEN + "w", metoda_wyceny="Ceny nabycia, FIFO")

    assert odp.status_code == 200, odp.text
    assert "Zapisano politykę rachunkowości nr" in odp.text
    assert len(wiersze(ustawienia, POLITYKI)) == 2
    assert wiersze(
        ustawienia, "SELECT metoda_wyceny FROM polityka_rachunkowosci WHERE obowiazuje_od = '2027-01-01'"
    ) == [("Ceny nabycia, FIFO",)]
    assert liczba_dziennika(ustawienia, "zastapienie_polityki_rachunkowosci") == przed + 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_data_poza_poczatkiem_roku_to_odmowa_bez_skutku(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    _zasiej_spolke(ustawienia, baza_ksiegowa)
    odp = _post(klient, csrf_sesji, token=TOKEN + "d", obowiazuje_od="2027-03-01")
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert "pierwszego dnia roku obrotowego" in odp.text
    assert len(wiersze(ustawienia, POLITYKI)) == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_odmowa_daty_zwalnia_token_i_poprawiona_data_zapisuje_polityke(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    # Data poza początkiem roku odmawia przed zapisem, więc token zostaje zwolniony. Poprawiona data pod tym samym
    # tokenem ma zapisać nową politykę jeden raz, a nie oddać zapamiętaną odmowę.
    _zasiej_spolke(ustawienia, baza_ksiegowa)
    odmowa = _post(klient, csrf_sesji, token=TOKEN + "p", obowiazuje_od="2027-03-01")
    assert "pierwszego dnia roku obrotowego" in odmowa.text
    assert len(wiersze(ustawienia, POLITYKI)) == 1

    poprawiona = _post(klient, csrf_sesji, token=TOKEN + "p")

    assert poprawiona.status_code == 200, poprawiona.text
    assert "komunikat-blad" not in poprawiona.text
    assert wiersze(ustawienia, "SELECT count(*) FROM polityka_rachunkowosci WHERE obowiazuje_od = '2027-01-01'")[0][0] == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_amortyzacja_bilansowa_rowna_podatkowej_odmowa_z_komunikatem(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    _zasiej_spolke(ustawienia, baza_ksiegowa)
    odp = _post(klient, csrf_sesji, token=TOKEN + "a", amortyzacja_bilansowa="rowna_podatkowej")
    assert "komunikat-blad" in odp.text
    assert len(wiersze(ustawienia, POLITYKI)) == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pytest.mark.parametrize("pole", ["obowiazuje_od", "uchwala", "zalacznik_sprawozdania", "prog_istotnosci"])
def test_brak_wyboru_albo_pola_to_uzupelnij_bez_zapisu(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, pole
):
    _zasiej_spolke(ustawienia, baza_ksiegowa)
    odp = _post(klient, csrf_sesji, token=TOKEN + "p", **{pole: " "})
    assert "Uzupełnij" in odp.text and "komunikat-blad" in odp.text
    assert len(wiersze(ustawienia, POLITYKI)) == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_metoda_wyceny_z_formularza_jest_widoczna_w_wersji_polityki(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Metoda wyceny z formularza zapisuje się w nowej wersji i wraca na stronie w jej pozycjach.

    Bez pokazania na stronie wersja zapisuje się z metodą, ale użytkownik nie ma jak tego
    zobaczyć, a dokumentacja polityki drukuje „brak metody” bez ostrzeżenia.

    MUTACJA-DOWOD: usuń wiersz „Metody wyceny” z `web/szablony/ksiegi/polityka.html` — tekst
    metody znika ze strony i asercja jest czerwona."""
    _zasiej_spolke(ustawienia, baza_ksiegowa)
    _post(klient, csrf_sesji, token=TOKEN + "m", metoda_wyceny="Ceny nabycia, FIFO")
    assert len(wiersze(ustawienia, POLITYKI)) == 2

    strona = klient.get(ADRES)
    assert "Ceny nabycia, FIFO" in strona.text


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_ponowny_zapis_po_innym_wariancie_zostawia_pierwszy_wariant(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    """A, B, A z jednym tokenem. Trzeci zapis to nowy zapis, a nie powtórka wyniku B, więc w bazie zostaje A.

    Bez `ustawia_stan` trzeci zapis dostaje zapamiętany wynik pierwszego (ten sam klucz), a w bazie zostaje B."""
    _zasiej_spolke(ustawienia, baza_ksiegowa)
    for wariant in ("kalkulacyjny", "porownawczy", "kalkulacyjny"):
        odp = _post(klient, csrf_sesji, token=TOKEN + "z", wariant_rzis=wariant)
        assert odp.status_code == 200 and "Zapisano politykę rachunkowości nr" in odp.text
    assert wiersze(
        ustawienia, "SELECT wariant_rzis FROM polityka_rachunkowosci WHERE obowiazuje_od = '2027-01-01'"
    ) == [("kalkulacyjny",)]
    assert len(wiersze(ustawienia, POLITYKI)) == 2


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_konto_emerytalne_spoza_analityki_405_odmowa(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    _zasiej_spolke(ustawienia, baza_ksiegowa)
    odp = _post(klient, csrf_sesji, token=TOKEN + "k", konto_emerytalne="401.EMER")
    assert "komunikat-blad" in odp.text
    assert len(wiersze(ustawienia, POLITYKI)) == 1
