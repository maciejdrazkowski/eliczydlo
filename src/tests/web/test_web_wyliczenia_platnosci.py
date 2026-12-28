"""Ekrany „Wyliczenia” (krok 4) i „Płatności” (krok 6): widok = te same
funkcje adaptera co okno oraz `rozliczenie status` w CLI (liczby nie są
wpisane w teście), oba tory księgowe, tor obcy w menu bez zmian.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi.ksiegi import PozycjaDekretu
from eliczydlo.web.formaty import WALUTA, kwota_do_przelewu, kwota_lub_tekst
from eliczydlo.web.trasy.platnosci_miesiaca import ETYKIETY_STATUSU
from tests.conftest import kontekst_testowy, oznacz_profil_vat, potwierdz_stawke_cit_testowo, zasiej_zbieg_tytulow
from tests.web.pomocnicze_ekranow import zasiej_ksiegi
from tests.web.pomocnicze_miesiaca import OKRES, kontekst, tekst_strony, uruchom_cli, zasiej_przychod


@pytest.fixture(autouse=True)
def _zbieg_tytulow(baza_ksiegowa):
    """Zaliczka i składka liczą się tylko przy zbiegu tytułów (kod 05 10)."""
    zasiej_zbieg_tytulow(baza_ksiegowa)


@pytest.mark.parametrize(("forma_prawna", "status"), [("jdg", "Zakończone"), ("sp_zoo", "Zablokowane")])
def test_wyliczenia_zgodne_z_adapterem_i_cli(
    klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, capsys, forma_prawna, status
):
    if forma_prawna == "jdg":
        # Krok 4 bez profilu VAT stoi, więc JDG dostaje profil przed przychodem.
        oznacz_profil_vat(baza_ksiegowa)
        zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
        # Nieznane P_39 za OKRES to odmowa, nie zero: deklaracja poza programem, wpisana jawnie jako zero.
        uslugi_jpk.ustaw_nadwyzke_otwarcia(
            ustawienia.cfg, baza_ksiegowa, OKRES, "0", kontekst=kontekst_testowy("P_39 zero sceny wyliczen JDG")
        )
    stan = polecenia.pobierz_stan_rozliczenia_miesiaca(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst())
    odp = klient.get(f"/wyliczenia?okres={OKRES}")
    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    krok = stan.kroki[3]
    # Status przypięty do formy, zanim test rozgałęzi się po statusie: bez tego blokada JDG przeszłaby bez
    # porównania kwot. JDG czyta PIT, składkę i VAT z przychodu KPiR z `zasiej_przychod`. Sp. z o.o. bez okresu
    # obrotowego blokuje krok (`uslugi/rozliczenie.py`, tor ksiąg, `okres_obrotowy is None`).
    assert krok.status == status
    _, wyjscie = uruchom_cli(podmiot_web, capsys, "rozliczenie", "status", "--okres", OKRES)
    if status == "Zablokowane":
        assert krok.powod_blokady in tekst
        assert "Wyliczenia (krok 4):" not in wyjscie
        return
    dane = polecenia.pobierz_wyliczenia_miesiaca(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst())
    assert dane.pozycje
    for pozycja in dane.pozycje:
        # Strona pokazuje kwotę sformatowaną z liczby usługi (separator tysięcy); CLI zostaje przy napisie usługi.
        assert pozycja.nazwa in tekst and kwota_lub_tekst(pozycja.kwota, pozycja.kwota_tekst) in tekst
        assert f"{pozycja.nazwa}: {pozycja.kwota_tekst}" in wyjscie
    assert f"Razem do zapłaty: {kwota_lub_tekst(dane.razem, dane.razem_tekst)}" in tekst
    assert f"Razem: {dane.razem_tekst}" in wyjscie
    for zdanie in dane.nie_dotyczy:
        assert zdanie in tekst
    assert dane.wersja_regul in tekst


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_wyliczenia_spolki_z_okresem_i_kartoteka_cit_nie_odmawiaja_kpir(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Spółka z o.o. z okresem obrotowym i kartoteką CIT: Wyliczenia idą bez KPiR.

    Przed poprawką adapter źródeł odmawiał spółce odmową KPiR, a strona kończyła się 503 zamiast kart CIT.
    Krok 4 musi być „Zakończone”, żeby ścieżka z odczytem źródeł w ogóle poszła."""
    cfg = ustawienia.cfg
    zasiej_ksiegi(baza_ksiegowa, cfg.firma_nip)
    okres_id = int(baza_ksiegowa.execute("SELECT id FROM okres_obrotowy ORDER BY id DESC LIMIT 1").fetchone()[0])
    uslugi_cit.ustal_profil(
        baza_ksiegowa,
        kontekst=kontekst_testowy("kartoteka CIT wyliczen"),
        obowiazuje_od=date(2026, 1, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="uchwała wspólników 2026-01-02",
    )
    potwierdz_stawke_cit_testowo(baza_ksiegowa, okres_id)
    uslugi_ksiegi.zaksieguj_dekret(
        baza_ksiegowa,
        kontekst=kontekst_testowy("przychod wrzesniowy"),
        data_operacji=date(2026, 9, 15),
        data_zaksiegowania=date(2026, 9, 15),
        opis="Sprzedaż testowa wrzesień",
        pozycje=[
            PozycjaDekretu(konto_numer="200", strona="Wn", kwota=Decimal("1000.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("1000.00")),
        ],
    )
    stan = polecenia.pobierz_stan_rozliczenia_miesiaca(cfg, baza_ksiegowa, OKRES, kontekst=kontekst())
    assert stan.kroki[3].status == "Zakończone"
    assert polecenia.pobierz_zrodla_wyliczen(cfg, baza_ksiegowa, 2026, kontekst=kontekst()) == ()

    odp = klient.get(f"/wyliczenia?okres={OKRES}")
    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    dane = polecenia.pobierz_wyliczenia_miesiaca(cfg, baza_ksiegowa, OKRES, kontekst=kontekst())
    assert dane.pozycje
    for pozycja in dane.pozycje:
        assert pozycja.nazwa in tekst and kwota_lub_tekst(pozycja.kwota, pozycja.kwota_tekst) in tekst
    # Zaliczka CIT za wrzesień: scena zasiewu ma też marzec (700 Ma 1 000,00 zł) i kwiecień (402 Wn 400,00 zł),
    # więc dochód narastająco to 1 600,00 zł, podatek 9 % = 144,00 zł. Różnica nie przekracza progu 1 000 zł
    # z art. 25 ust. 18 ustawy o CIT (`podatki.cit`, `nalezna_za_miesiac`), więc zaliczka do wpłaty wynosi 0,00 zł.
    cit = [pozycja for pozycja in dane.pozycje if pozycja.nazwa == "Zaliczka CIT"]
    assert [pozycja.kwota_tekst for pozycja in cit] == ["0,00 zł"]
    assert f"Razem do zapłaty: {kwota_lub_tekst(dane.razem, dane.razem_tekst)}" in tekst


def test_wyliczenia_jdg_pokazuja_zrodla_z_ksiegi(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    # Krok 4 bez profilu VAT stoi (program nie zgaduje metody JPK), a zrodla sa tylko przy policzonych wyliczeniach.
    oznacz_profil_vat(baza_ksiegowa)
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
    # Brak deklaracji za 2026-08 w programie: P_39 za OKRES wpisuje człowiek (zero), bez tego krok 4 pokazuje odmowę.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(ustawienia.cfg, baza_ksiegowa, OKRES, "0", kontekst=kontekst())
    tekst = tekst_strony(klient.get(f"/wyliczenia?okres={OKRES}"))
    assert "Usługa testowa" in tekst
    assert "1 234,56" in tekst  # separator tysięcy U+202F (web.formaty.kwota)


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_platnosci_zgodne_z_adapterem(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    if forma_prawna == "jdg":
        zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
    dane = polecenia.pobierz_platnosci_miesiaca(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst())
    odp = klient.get(f"/platnosci?okres={OKRES}")
    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    assert dane.pozycje
    for p in dane.pozycje:
        # Kolumna „Kwota do zapłaty” niesie resztę po wpłatach (jak kod QR), bez separatora tysięcy.
        plain = p.kwota_tekst if p.pozostalo is None else f"{kwota_do_przelewu(p.pozostalo)} {WALUTA}"
        assert p.nazwa in tekst and plain in tekst
        assert ETYKIETY_STATUSU[p.status] in tekst
        if p.rachunek:
            assert p.rachunek in tekst
        assert p.tytul_przelewu in tekst
    assert f"Razem do zapłaty: {kwota_lub_tekst(dane.razem, dane.razem_tekst)}" in tekst
    assert f"Zarejestrowano: {kwota_lub_tekst(dane.zarejestrowano, dane.zarejestrowano_tekst)}" in tekst
    assert f"Pozostało do rozliczenia: {kwota_lub_tekst(dane.pozostalo, dane.pozostalo_tekst)}" in tekst


def test_okres_domyslny_to_poprzedni_miesiac_wedlug_zegara_strony(klient, csrf_sesji):
    # Zegar testów stoi, więc domyślny okres to 2026-09.
    for sciezka in ("/kontrola", "/wyliczenia", "/platnosci", "/wysylki", "/zamkniecie", "/bank"):
        odp = klient.get(sciezka)
        assert odp.status_code == 200, sciezka
        # Wybór miesiąca to zakładki-odsyłacze (bez pola i przycisku „Pokaż”); zaznaczony jest wrzesień.
        assert 'title="wrzesień 2026" aria-label="wrzesień 2026" aria-current="page"' in odp.text, sciezka


# --- C259#13 (r5): tabela źródeł pokazuje zakup towarów (kol. 12) i koszty uboczne (kol. 13), nie tylko kol. 16 ---


def test_zrodla_wyliczen_pokazuja_zakup_towarow_i_koszty_uboczne(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    oznacz_profil_vat(baza_ksiegowa)
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
    # Nieznane P_39 za OKRES to odmowa, nie zero: deklaracja poza programem, wpisana jawnie jako zero.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(
        ustawienia.cfg, baza_ksiegowa, OKRES, "0", kontekst=kontekst_testowy("P_39 zero sceny zrodel wyliczen")
    )
    # Fikcyjny zakup 10 000,00 zł i koszt uboczny 250,00 zł; kol. 16 zostaje zerem.
    baza_ksiegowa.execute(
        "UPDATE kpir_wpis SET kol12_zakup_towarow = '10000.00', kol13_koszty_uboczne_zakupu = '250.00' WHERE miesiac = ?",
        (OKRES,),
    )
    baza_ksiegowa.commit()

    tekst = tekst_strony(klient.get(f"/wyliczenia?okres={OKRES}"))

    assert "Zakup towarów" in tekst
    assert "Koszty uboczne" in tekst
    assert "10 000,00" in tekst
    assert "250,00" in tekst
